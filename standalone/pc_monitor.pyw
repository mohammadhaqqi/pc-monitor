"""PC Monitor: a small see-through, always-on-top Windows widget.

Shows CPU, RAM, GPU, temperatures and network speed. Standard library only (ctypes + tkinter);
GPU data comes from nvidia-smi, else Windows GPU performance counters.

Mouse: drag anywhere to move, drag the bottom-right corner or Ctrl+wheel to resize,
right-click (or the ... button on hover) for size, opacity, details, position,
"Start with Windows" and Exit.

Command line: --selftest prints a few samples and exits;
--snap PATH saves a screenshot of the widget after a few seconds and exits;
--tempcheck prints the CPU temperature diagnosis and exits.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import winreg

APP_NAME = "PC Monitor"
FROZEN = bool(getattr(sys, "frozen", False))  # running as the PyInstaller .exe
SCRIPT = sys.executable if FROZEN else os.path.abspath(__file__)
RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
INSTALL_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", APP_NAME)
INSTALLED_EXE = os.path.join(INSTALL_DIR, APP_NAME + ".exe")
CFG_DIR = os.path.join(os.environ.get("APPDATA", os.path.dirname(SCRIPT)), "PCMonitor")
CFG_FILE = os.path.join(CFG_DIR, "settings.json")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "PCMonitorWidget"
NO_WINDOW = 0x08000000
HIST = 40

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
iphlp = ctypes.WinDLL("iphlpapi")

# ----------------------------------------------------------------- CPU / RAM
class FILETIME(ctypes.Structure):
    _fields_ = [("lo", wt.DWORD), ("hi", wt.DWORD)]


def _ft(f):
    return (f.hi << 32) | f.lo


class Cpu:
    def __init__(self):
        self.prev = self._read()

    @staticmethod
    def _read():
        i, k, u = FILETIME(), FILETIME(), FILETIME()
        k32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u))
        return _ft(i), _ft(k), _ft(u)

    def sample(self):
        cur = self._read()
        idle = cur[0] - self.prev[0]
        total = (cur[1] - self.prev[1]) + (cur[2] - self.prev[2])  # kernel time includes idle
        self.prev = cur
        if total <= 0:
            return 0.0
        return max(0.0, min(100.0, (1 - idle / total) * 100))


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def memory():
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    k32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullTotalPhys, m.ullTotalPhys - m.ullAvailPhys

# ------------------------------------------------------------------- network
U64, UL = ctypes.c_ulonglong, ctypes.c_ulong


class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]


class MIB_IF_ROW2(ctypes.Structure):
    _fields_ = [("InterfaceLuid", U64), ("InterfaceIndex", UL), ("InterfaceGuid", GUID),
                ("Alias", ctypes.c_wchar * 257), ("Description", ctypes.c_wchar * 257),
                ("PhysicalAddressLength", UL), ("PhysicalAddress", ctypes.c_ubyte * 32),
                ("PermanentPhysicalAddress", ctypes.c_ubyte * 32), ("Mtu", UL), ("Type", UL),
                ("TunnelType", UL), ("MediaType", UL), ("PhysicalMediumType", UL), ("AccessType", UL),
                ("DirectionType", UL), ("Flags", ctypes.c_ubyte), ("OperStatus", UL), ("AdminStatus", UL),
                ("MediaConnectState", UL), ("NetworkGuid", GUID), ("ConnectionType", UL),
                ("TransmitLinkSpeed", U64), ("ReceiveLinkSpeed", U64),
                ("InOctets", U64), ("InUcastPkts", U64), ("InNUcastPkts", U64), ("InDiscards", U64),
                ("InErrors", U64), ("InUnknownProtos", U64), ("InUcastOctets", U64),
                ("InMulticastOctets", U64), ("InBroadcastOctets", U64),
                ("OutOctets", U64), ("OutUcastPkts", U64), ("OutNUcastPkts", U64), ("OutDiscards", U64),
                ("OutErrors", U64), ("OutUcastOctets", U64), ("OutMulticastOctets", U64),
                ("OutBroadcastOctets", U64), ("OutQLen", U64)]


class MIB_IF_TABLE2(ctypes.Structure):
    _fields_ = [("NumEntries", UL), ("Table", MIB_IF_ROW2 * 1)]


assert ctypes.sizeof(MIB_IF_ROW2) == 1352, ctypes.sizeof(MIB_IF_ROW2)
iphlp.GetIfTable2.argtypes = [ctypes.POINTER(ctypes.POINTER(MIB_IF_TABLE2))]
iphlp.FreeMibTable.argtypes = [ctypes.c_void_p]


def net_totals():
    """Bytes in/out summed over physical adapters that are up (filter/virtual duplicates skipped)."""
    tbl = ctypes.POINTER(MIB_IF_TABLE2)()
    if iphlp.GetIfTable2(ctypes.byref(tbl)) != 0:
        return None
    try:
        n = tbl.contents.NumEntries
        rows = ctypes.cast(ctypes.addressof(tbl.contents.Table), ctypes.POINTER(MIB_IF_ROW2))
        hw_in = hw_out = any_in = any_out = 0
        hw = False
        for i in range(n):
            r = rows[i]
            if r.OperStatus != 1 or r.Type == 24 or (r.Flags & 2):  # up, not loopback, not a filter
                continue
            any_in += r.InOctets
            any_out += r.OutOctets
            if r.Flags & 1:  # HardwareInterface
                hw = True
                hw_in += r.InOctets
                hw_out += r.OutOctets
        return (hw_in, hw_out) if hw else (any_in, any_out)
    finally:
        iphlp.FreeMibTable(tbl)


class Net:
    def __init__(self):
        self.prev = net_totals()
        self.t = time.perf_counter()
        self.total_rx = self.total_tx = 0  # bytes since PC Monitor started

    def sample(self):
        cur, t = net_totals(), time.perf_counter()
        dt, self.t = t - self.t, t
        rx = tx = None
        if cur and self.prev and dt > 0:
            drx, dtx = max(0, cur[0] - self.prev[0]), max(0, cur[1] - self.prev[1])
            self.total_rx += drx
            self.total_tx += dtx
            rx, tx = drx / dt, dtx / dt
        self.prev = cur
        return rx, tx

# ------------------------------------------------------------ RAM per app
class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t)]


psapi = ctypes.WinDLL("psapi")
psapi.EnumProcesses.argtypes = [ctypes.POINTER(wt.DWORD), wt.DWORD, ctypes.POINTER(wt.DWORD)]
psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.OpenProcess.restype = wt.HANDLE
k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
k32.CloseHandle.argtypes = [wt.HANDLE]
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def top_apps(n=10):
    """[(name, bytes in RAM, process count)] for the n apps using the most RAM (working set, grouped by .exe).

    Protected system processes that cannot be opened without admin rights are left out.
    """
    pids = (wt.DWORD * 8192)()
    needed = wt.DWORD()
    if not psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
        return []
    groups = {}
    buf = ctypes.create_unicode_buffer(1024)
    for pid in pids[:needed.value // ctypes.sizeof(wt.DWORD)]:
        if not pid:
            continue
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            pmc = PROCESS_MEMORY_COUNTERS_EX()
            pmc.cb = ctypes.sizeof(pmc)
            if not psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                continue
            size = wt.DWORD(len(buf))
            name = os.path.basename(buf.value) if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
            if not name:
                continue
            g = groups.setdefault(name.lower(), [name[:-4] if name.lower().endswith(".exe") else name, 0, 0])
            g[1] += pmc.WorkingSetSize
            g[2] += 1
        finally:
            k32.CloseHandle(h)
    return sorted((tuple(g) for g in groups.values()), key=lambda g: -g[1])[:n]


# ----------------------------------------------------------------------- GPU
PS_GPU = r"""
$ErrorActionPreference='SilentlyContinue'; $ProgressPreference='SilentlyContinue'
while($true){
  $e=Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -Property Name,UtilizationPercentage
  if($e){
    $g=$e | Group-Object { ($_.Name -split 'engtype_')[-1] } | ForEach-Object { ($_.Group | Measure-Object UtilizationPercentage -Sum).Sum }
    $u=[math]::Min(100,[double](($g | Measure-Object -Maximum).Maximum))
    $m=Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory -Property DedicatedUsage
    $v=0; if($m){ $v=[double](($m | Measure-Object DedicatedUsage -Maximum).Maximum) }
    [Console]::Out.WriteLine("$u $v"); [Console]::Out.Flush()
  } else { [Console]::Out.WriteLine("none"); [Console]::Out.Flush() }
  Start-Sleep -Milliseconds 1500
}
"""


class Gpu:
    """Reads a long-running nvidia-smi (or PowerShell counters) process on a background thread."""

    def __init__(self):
        self.data, self.at, self.src, self.proc = None, 0.0, "starting", None
        self.stopped = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        exe = shutil.which("nvidia-smi")
        misses = 0
        while exe and not self.stopped and misses < 3:
            # One short nvidia-smi call per second (about 0.1 s each); nothing is left running if the app dies.
            try:
                out = subprocess.run(
                    [exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                     "--format=csv,noheader,nounits"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                    timeout=5, creationflags=NO_WINDOW).stdout
            except (OSError, subprocess.SubprocessError):
                out = ""
            p = [x.strip() for x in (out.splitlines() or [""])[0].split(",")]  # first GPU
            try:
                temp = float(p[4]) if len(p) > 4 else None
            except ValueError:
                temp = None
            try:
                self.data = {"name": p[0], "util": float(p[1]), "vu": float(p[2]) * 2**20,
                             "vt": float(p[3]) * 2**20, "temp": temp}
                self.src, self.at = "nv", time.time()
                misses = 0
            except (ValueError, IndexError):
                misses += 1
            time.sleep(1)
        if self.stopped:
            return
        try:
            self.proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", PS_GPU],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                creationflags=NO_WINDOW)
            for line in self.proc.stdout:
                p = line.split()
                if p and p[0] == "none":
                    self.src = "none"
                    continue
                try:
                    self.data = {"name": "GPU", "util": float(p[0]), "vu": float(p[1]) if len(p) > 1 else None,
                                 "vt": None, "temp": None}
                    self.src, self.at = "pc", time.time()
                except (ValueError, IndexError):
                    pass
        except OSError:
            pass
        self.src = "none"

    def current(self):
        if self.data and time.time() - self.at < 6:
            return self.data
        return None

    def stop(self):
        self.stopped = True
        if self.proc:
            try:
                self.proc.kill()
            except OSError:
                pass

# --------------------------------------------------------------- temperatures
# Windows gives ordinary programs no CPU temperature; reading the sensor needs a kernel driver and admin rights.
# Sources, in order:
#   wmi  - LibreHardwareMonitor / OpenHardwareMonitor sensors over WMI (published while it runs as admin)
#   web  - LibreHardwareMonitor's "Remote Web Server" (http://127.0.0.1:8085/data.json), if turned on
#   zone - Windows ACPI thermal zone counter (no admin; not on every PC; close to, not exactly, CPU temp)
# Each output line is "<cpu> <gpu> <source>"; source "lhm" = LibreHardwareMonitor runs but publishes nothing.
PS_TEMP_FUNCS = r"""
$ErrorActionPreference='SilentlyContinue'; $ProgressPreference='SilentlyContinue'
$IC=[Globalization.CultureInfo]::InvariantCulture
function Fmt($v){ if($v -eq $null){ 'nan' } else { [string]::Format($IC,'{0:0.0}',[double]$v) } }
function Pick($s){
  $s=@($s | Where-Object { $_.Value -gt 0 -and $_.Value -lt 150 })
  $c=@($s | Where-Object { $_.Identifier -match 'cpu' })
  $p=$c | Where-Object { $_.Name -match 'Package|Tctl|Tdie' } | Select-Object -First 1
  if(-not $p){ $p=$c | Where-Object { $_.Name -match 'Average' } | Select-Object -First 1 }
  if(-not $p){ $p=$c | Sort-Object Value -Descending | Select-Object -First 1 }
  $g=@($s | Where-Object { $_.Identifier -match 'gpu' }) | Where-Object { $_.Name -match 'Core|GPU' } | Select-Object -First 1
  "$(Fmt $p.Value) $(Fmt $g.Value)"
}
function Walk($n,$hw,$out){
  if($n.ImageURL -match 'images_icon/(\w+)'){ $i=$matches[1]
    if($i -match 'cpu'){ $hw='cpu' } elseif($i -match 'nvidia|ati|amd|radeon|gpu'){ $hw='gpu' } else { $hw=$i } }
  if($n.Value -match '^\s*(-?[\d.,]+)\s*\S*C\s*$' -and ($n.Type -eq $null -or $n.Type -eq 'Temperature')){
    $id=$n.SensorId; if(-not $id){ $id="/$hw/" }
    [void]$out.Add([pscustomobject]@{Identifier=$id;Name=[string]$n.Text;Value=[double]::Parse(($matches[1] -replace ',','.'),$IC)}) }
  foreach($ch in $n.Children){ Walk $ch $hw $out }
}
function Read-Temps($only){
  if(-not $only -or $only -eq 'wmi'){
    foreach($ns in 'root/LibreHardwareMonitor','root/OpenHardwareMonitor'){
      $s=Get-CimInstance -Namespace $ns -ClassName Sensor -Filter "SensorType='Temperature'"
      if($s){ return "$(Pick $s) wmi" } } }
  if(-not $only -or $only -eq 'web'){
    $j=$null; try{ $j=Invoke-RestMethod -UseBasicParsing -TimeoutSec 2 'http://127.0.0.1:8085/data.json' }catch{}
    if($j){ $l=New-Object System.Collections.ArrayList; Walk $j '' $l; if($l.Count){ return "$(Pick $l) web" } } }
  if(-not $only -or $only -eq 'zone'){
    $z=@(Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation | ForEach-Object {
          if($_.HighPrecisionTemperature){ $_.HighPrecisionTemperature/10-273.15 } else { $_.Temperature-273.15 } } |
        Where-Object { $_ -gt 0 -and $_ -lt 150 } | Sort-Object -Descending)
    if($z.Count){ return "$(Fmt $z[0]) nan zone" } }
  if(Get-Process LibreHardwareMonitor,OpenHardwareMonitor -ErrorAction SilentlyContinue){ return 'nan nan lhm' }
  'nan nan none'
}
"""
PS_TEMP_PROBE = PS_TEMP_FUNCS + "\n[Console]::Out.WriteLine((Read-Temps ''))\n"
PS_TEMP_LOOP = PS_TEMP_FUNCS + r"""
$miss=0
while($true){
  $r=Read-Temps '__SRC__'
  if($r -notmatch '__SRC__$'){ $miss++; if($miss -ge 3){ break } } else { $miss=0 }
  [Console]::Out.WriteLine($r); [Console]::Out.Flush()
  Start-Sleep -Milliseconds 2000
}
"""
TEMP_SOURCES = ("wmi", "web", "zone")
APP_VERSION = "1.4.0"
# Right-click > "Check CPU temperature…": a plain-text report of every step, with a verdict first.
PS_TEMP_DIAG = PS_TEMP_FUNCS + r"""
$o=New-Object System.Collections.ArrayList; function L($x){ [void]$o.Add([string]$x) }
$os=Get-CimInstance Win32_OperatingSystem; $cp=Get-CimInstance Win32_Processor | Select-Object -First 1
L "PC Monitor __VER__ | $($os.Caption) $($os.Version) | $($cp.Name.Trim())"
$me=[Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
L "PC Monitor as admin: $($me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator))"
$p=@(Get-Process LibreHardwareMonitor,OpenHardwareMonitor); $hidden=$false
if($p.Count){ foreach($x in $p){ if($x.Path){ L "LHM process: $($x.ProcessName) (pid $($x.Id)) NOT as admin | $($x.Path) | v$($x.FileVersion)" }
                                  else { $hidden=$true; L "LHM process: $($x.ProcessName) (pid $($x.Id)) as admin" } } }
else { L "LHM process: not running" }
$wmiT=@(); $wmiAny=$false
foreach($ns in 'root/LibreHardwareMonitor','root/OpenHardwareMonitor'){
  $all=@(Get-CimInstance -Namespace $ns -ClassName Sensor)
  if($all.Count){ $wmiAny=$true; $t=@($all | Where-Object { $_.SensorType -eq 'Temperature' }); $wmiT+=$t
    L "WMI $ns : $($all.Count) sensors, $($t.Count) temperatures"
    $t | Select-Object -First 15 | ForEach-Object { L "   $($_.Identifier) | $($_.Name) | $($_.Value)" } }
  else { L "WMI $ns : none" } }
$web=$false; try{ $r=Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 'http://127.0.0.1:8085/data.json'; $web=$true; L "LHM web server :8085: on" }catch{ L "LHM web server :8085: off" }
$drv=@(Get-CimInstance Win32_SystemDriver | Where-Object { $_.Name -match 'PawnIO|WinRing0|LibreHardware|OpenHardware' })
if($drv.Count){ $drv | ForEach-Object { L "Driver: $($_.Name) $($_.State)" } } else { L "Driver: none (no PawnIO / WinRing0)" }
$z=@(Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation); L "ACPI thermal zones: $($z.Count)"
$rd=Read-Temps ''; L "PC Monitor reads: $rd"
$cpuOk=($rd.Split(' ')[0] -ne 'nan')
$cpuW=@($wmiT | Where-Object { $_.Identifier -match 'cpu' -and $_.Value -gt 0 })
if($cpuOk){ $v="OK: CPU temperature is read ($($rd.Split(' ')[2]))." }
elseif(-not $p.Count){ $v="LibreHardwareMonitor is not running. Start it (right-click > Run as administrator)." }
elseif(-not $hidden -and -not $wmiAny){ $v="LibreHardwareMonitor runs WITHOUT administrator rights. Close it fully (also from the tray) and start it with right-click > Run as administrator." }
elseif($wmiAny -and -not $cpuW.Count){ $v="LibreHardwareMonitor runs but has no CPU temperature: its driver is missing or blocked. Install the newest LibreHardwareMonitor and accept the PawnIO driver (or run: winget install PawnIO), then restart it as administrator." }
elseif(-not $wmiAny -and -not $web){ $v="LibreHardwareMonitor runs as admin but shares nothing. In it turn on Options > Remote Web Server > Run." }
else { $v="Unclear - please send this report." }
"VERDICT: $v"; ""; $o
"""


class Temps:
    """CPU/GPU temperature (see the sources above).

    A short check runs every 30 s until a source is found; then one PowerShell loop reads that source every 2 s.
    `status` is the last check's result: wmi / web / zone / lhm / none.
    """

    def __init__(self):
        self.cpu = self.gpu = None
        self.at = 0.0
        self.source = None  # source in use, or None
        self.status = "checking"
        self.proc = None
        self.stopped = False
        threading.Thread(target=self._run, daemon=True).start()

    @staticmethod
    def _ps(script):
        import base64
        enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc]

    @staticmethod
    def _num(v):
        try:
            f = float(v)
            return f if 0 < f < 150 else None
        except ValueError:
            return None

    def _take(self, parts):
        self.cpu = self._num(parts[0])
        self.gpu = self._num(parts[1]) if len(parts) > 1 else None
        self.at = time.time()

    def _run(self):
        while not self.stopped:
            try:
                out = subprocess.run(self._ps(PS_TEMP_PROBE), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, timeout=30,
                                     creationflags=NO_WINDOW).stdout.split()
            except (OSError, subprocess.SubprocessError):
                out = []
            src = out[2] if len(out) >= 3 else "none"
            self.status = src
            if src in TEMP_SOURCES and not self.stopped:
                self._take(out)
                self.source = src
                self._loop(src)
                self.source = None
                self.cpu = self.gpu = None
            for _ in range(30):
                if self.stopped:
                    return
                time.sleep(1)

    def _loop(self, src):
        try:
            self.proc = subprocess.Popen(self._ps(PS_TEMP_LOOP.replace("__SRC__", src)), stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                         creationflags=NO_WINDOW)
        except OSError:
            return
        for line in self.proc.stdout:
            if self.stopped:
                break
            p = line.split()
            if len(p) >= 3 and p[2] == src:
                self._take(p)
        try:
            self.proc.kill()
        except OSError:
            pass
        self.proc = None

    def current(self):
        if time.time() - self.at < 8:
            return self.cpu, self.gpu
        return None, None

    def stop(self):
        self.stopped = True
        if self.proc:
            try:
                self.proc.kill()
            except OSError:
                pass


# ------------------------------------------------------------------- helpers
class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG), ("right", wt.LONG), ("bottom", wt.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wt.DWORD)]


u32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
u32.MonitorFromPoint.restype = wt.HMONITOR
u32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFO)]


def work_area(x, y):
    mon = u32.MonitorFromPoint(wt.POINT(int(x), int(y)), 2)  # nearest monitor
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    if mon and u32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        r = mi.rcWork
        return r.left, r.top, r.right, r.bottom
    return None


def fmt_rate(b):
    if b is None:
        return "–"
    if b < 1024:
        return f"{b:.0f} B/s"
    if b < 1024 * 1024:
        return f"{b / 1024:.0f} KB/s"
    return f"{b / 1048576:.1f} MB/s" if b < 10 * 1048576 else f"{b / 1048576:.0f} MB/s"


def fmt_bytes(b):
    for unit, d in (("GB", 2**30), ("MB", 2**20), ("KB", 2**10)):
        if b >= d:
            v = b / d
            return f"{v:.1f} {unit}" if v < 100 else f"{v:.0f} {unit}"
    return f"{b:.0f} B"


def short_rate(b):
    """At most 4 characters, for the tray icon: 0.0K, 5.2K, 350K, 1.2M, 85M, 1.1G (bytes per second)."""
    if b is None:
        return "–"
    k = b / 1024
    if k < 9.95:
        return f"{k:.1f}K"
    if k < 999.5:
        return f"{k:.0f}K"
    m = k / 1024
    if m < 9.95:
        return f"{m:.1f}M"
    if m < 999.5:
        return f"{m:.0f}M"
    return f"{m / 1024:.1f}G"


def mix(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def load_cfg():
    try:
        with open(CFG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_cfg(cfg):
    try:
        os.makedirs(CFG_DIR, exist_ok=True)
        with open(CFG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    except OSError:
        pass


def pythonw():
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return w if os.path.exists(w) else exe


def autostart_get():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def launch_command():
    return f'"{SCRIPT}"' if FROZEN else f'"{pythonw()}" "{SCRIPT}"'


def autostart_set(on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass


# ------------------------------------------------------- install / shortcuts
def _run_ps(script):
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=NO_WINDOW)


def _q(s):
    return s.replace("'", "''")


def shortcut_paths():
    desk = os.path.join(os.path.expanduser("~"), "Desktop")
    try:  # the real Desktop folder (may be redirected to OneDrive)
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0:
            desk = buf.value
    except OSError:
        pass
    start = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")
    return [os.path.join(desk, APP_NAME + ".lnk"), os.path.join(start, APP_NAME + ".lnk")]


def make_shortcuts(target):
    """Desktop and Start-menu shortcuts that open `target` (an .exe)."""
    lines = ["$ws=New-Object -ComObject WScript.Shell"]
    for p in shortcut_paths():
        lines.append(f"$s=$ws.CreateShortcut('{_q(p)}');$s.TargetPath='{_q(target)}';"
                     f"$s.WorkingDirectory='{_q(os.path.dirname(target))}';$s.IconLocation='{_q(target)},0';"
                     f"$s.Description='{APP_NAME}';$s.Save()")
    _run_ps(";".join(lines))


def is_installed_copy():
    return FROZEN and os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(INSTALLED_EXE)


def install_and_restart():
    """Copy the app to %LOCALAPPDATA%\\Programs\\PC Monitor, add shortcuts, start the installed copy.

    The folder build has the .exe next to an _internal folder; both are copied.
    """
    src_dir = os.path.dirname(os.path.abspath(sys.executable))
    internal = os.path.join(src_dir, "_internal")
    if os.path.isdir(internal):
        shutil.rmtree(os.path.join(INSTALL_DIR, "_internal"), ignore_errors=True)
        shutil.copytree(internal, os.path.join(INSTALL_DIR, "_internal"))
    os.makedirs(INSTALL_DIR, exist_ok=True)
    shutil.copy2(sys.executable, INSTALLED_EXE)
    make_shortcuts(INSTALLED_EXE)
    if autostart_get():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, f'"{INSTALLED_EXE}"')
    subprocess.Popen(["cmd.exe", "/c", "timeout", "/t", "2", "/nobreak", ">nul", "&", "start", "", INSTALLED_EXE],
                     stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, close_fds=True)


def uninstall():
    """Remove shortcuts, the autostart entry, settings and (after exit) the installed folder."""
    autostart_set(False)
    for p in shortcut_paths():
        try:
            os.remove(p)
        except OSError:
            pass
    shutil.rmtree(CFG_DIR, ignore_errors=True)
    if is_installed_copy():
        subprocess.Popen(["cmd.exe", "/c", "timeout", "/t", "2", "/nobreak", ">nul", "&",
                          "rmdir", "/s", "/q", INSTALL_DIR],
                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, close_fds=True)

# ---------------------------------------------------------------------- tray
# An icon next to the taskbar clock that shows download (top line) and upload (bottom line) speed.
# It runs its own hidden window and message loop on a thread; clicks are handed to tkinter through a queue.
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_tu = ctypes.WinDLL("user32", use_last_error=True)  # own instance: argtypes here don't touch u32
_tg = ctypes.WinDLL("gdi32", use_last_error=True)
_ts = ctypes.WinDLL("shell32", use_last_error=True)
_tk32 = ctypes.WinDLL("kernel32", use_last_error=True)
_tu.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_tu.DefWindowProcW.restype = LRESULT
_tu.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
_tu.CreateWindowExW.restype = wt.HWND
_tu.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_tu.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
_tu.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
_tu.CreatePopupMenu.restype = wt.HMENU
_tu.DestroyMenu.argtypes = [wt.HMENU]
_tu.DestroyWindow.argtypes = [wt.HWND]
_tu.SetForegroundWindow.argtypes = [wt.HWND]
_tu.CreateIconIndirect.restype = wt.HICON
_tu.DestroyIcon.argtypes = [wt.HICON]
_tu.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
_tu.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
_tu.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
_tg.CreateCompatibleDC.restype = wt.HDC
_tg.CreateCompatibleDC.argtypes = [wt.HDC]
_tg.CreateDIBSection.restype = wt.HBITMAP
_tg.CreateDIBSection.argtypes = [wt.HDC, wt.LPVOID, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
_tg.CreateBitmap.restype = wt.HBITMAP
_tg.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wt.UINT, wt.UINT, wt.LPVOID]
_tg.SelectObject.restype = wt.HGDIOBJ
_tg.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
_tg.DeleteObject.argtypes = [wt.HGDIOBJ]
_tg.DeleteDC.argtypes = [wt.HDC]
_tg.CreateFontW.restype = wt.HFONT
_tg.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
_tg.TextOutW.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, wt.LPCWSTR, ctypes.c_int]
_tg.GetTextExtentPoint32W.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.SIZE)]
_tg.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
_tg.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
_tg.SetTextAlign.argtypes = [wt.HDC, wt.UINT]
_tk32.GetModuleHandleW.restype = wt.HMODULE


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", wt.HICON)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wt.BOOL), ("xHotspot", wt.DWORD), ("yHotspot", wt.DWORD),
                ("hbmMask", wt.HBITMAP), ("hbmColor", wt.HBITMAP)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


def light_taskbar():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "SystemUsesLightTheme")[0] == 1
    except OSError:
        return False


def tray_bits(size, top, bottom, colors):
    """Draw two short lines of text; return size*size BGRA pixels (premultiplied alpha, top-down)."""
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
    hdc = _tg.CreateCompatibleDC(None)
    bits = ctypes.c_void_p()
    hbm = _tg.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old = _tg.SelectObject(hdc, hbm)
    _tg.SetBkMode(hdc, 1)  # transparent
    _tg.SetTextColor(hdc, 0xFFFFFF)
    _tg.SetTextAlign(hdc, 6)  # TA_CENTER | TA_TOP
    line = size // 2
    font = None
    for wfrac in (0, 0.30, 0.27, 0.24, 0.21):  # narrow the font until both lines fit
        if font:
            _tg.SelectObject(hdc, old_font)
            _tg.DeleteObject(font)
        font = _tg.CreateFontW(-(line + 1), int(size * wfrac), 0, 0, 700, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
        old_font = _tg.SelectObject(hdc, font)
        ext = wt.SIZE()
        widest = 0
        for t in (top, bottom):
            _tg.GetTextExtentPoint32W(hdc, t, len(t), ctypes.byref(ext))
            widest = max(widest, ext.cx)
        if widest <= size:
            break
    _tg.TextOutW(hdc, size // 2, -1, top, len(top))
    _tg.TextOutW(hdc, size // 2, line - 1, bottom, len(bottom))
    _tg.GdiFlush()
    n = size * size * 4
    buf = bytearray(ctypes.string_at(bits.value, n))
    for i in range(0, n, 4):
        a = max(buf[i], buf[i + 1], buf[i + 2])
        r, g, b = colors[0] if (i // 4) // size < line else colors[1]
        buf[i], buf[i + 1], buf[i + 2], buf[i + 3] = b * a // 255, g * a // 255, r * a // 255, a
    _tg.SelectObject(hdc, old_font)
    _tg.DeleteObject(font)
    _tg.SelectObject(hdc, old)
    _tg.DeleteObject(hbm)
    _tg.DeleteDC(hdc)
    return bytes(buf)


def tray_icon(size, top, bottom, colors):
    px = tray_bits(size, top, bottom, colors)
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    hbm = _tg.CreateDIBSection(None, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    ctypes.memmove(bits.value, px, len(px))
    mask = _tg.CreateBitmap(size, size, 1, 1, None)
    info = ICONINFO(True, 0, 0, mask, hbm)
    hicon = _tu.CreateIconIndirect(ctypes.byref(info))
    _tg.DeleteObject(mask)
    _tg.DeleteObject(hbm)
    return hicon


def _hex_rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


class Tray:
    """The notification-area icon. Commands from clicks go to `self.events` ("toggle", "show", "hide", "exit")."""
    WM_TRAY = 0x8000 + 1   # WM_APP + 1: mouse events on the icon
    WM_REDRAW = 0x8000 + 2  # WM_APP + 2: new numbers to draw

    def __init__(self):
        import queue
        self.events = queue.Queue()
        self.hwnd = None
        self.hicon = None
        self.text = ("–", "–")
        self.tip = APP_NAME
        self.widget_shown = True
        self.ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(3)

    def update(self, rx, tx, tip):
        self.text = (short_rate(rx), short_rate(tx))
        self.tip = tip[:127]
        if self.hwnd:
            _tu.PostMessageW(self.hwnd, self.WM_REDRAW, 0, 0)

    def close(self):
        """Remove the icon (waits up to 1 s so no ghost icon stays by the clock)."""
        if self.hwnd:
            _tu.PostMessageW(self.hwnd, 0x0010, 0, 0)  # WM_CLOSE
            for _ in range(20):
                if not self.hwnd:
                    break
                time.sleep(0.05)

    # ---- tray thread
    def _nid(self, flags):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd, nid.uID, nid.uFlags = self.hwnd, 1, flags
        nid.uCallbackMessage = self.WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = self.tip
        return nid

    def _redraw(self, msg):
        size = _tu.GetSystemMetrics(49) or 16  # SM_CXSMICON, already DPI-scaled
        colors = ((_hex_rgb("#1f5fd1"), _hex_rgb("#7a3fd0")) if light_taskbar()
                  else (_hex_rgb("#7fb2ff"), _hex_rgb("#cfb0ff")))
        new = tray_icon(size, self.text[0], self.text[1], colors)
        old, self.hicon = self.hicon, new
        _ts.Shell_NotifyIconW(msg, ctypes.byref(self._nid(1 | 2 | 4)))  # MESSAGE | ICON | TIP
        if old:
            _tu.DestroyIcon(old)

    def _menu(self):
        m = _tu.CreatePopupMenu()
        _tu.AppendMenuW(m, 0, 1, "Minimize to tray" if self.widget_shown else "Show widget")
        _tu.AppendMenuW(m, 0x800, 0, None)  # separator
        _tu.AppendMenuW(m, 0, 2, "Exit")
        pt = wt.POINT()
        _tu.GetCursorPos(ctypes.byref(pt))
        _tu.SetForegroundWindow(self.hwnd)
        cmd = _tu.TrackPopupMenu(m, 0x100 | 0x80 | 0x2, pt.x, pt.y, 0, self.hwnd, None)  # RETURNCMD|NONOTIFY|RBUTTON
        _tu.PostMessageW(self.hwnd, 0, 0, 0)
        _tu.DestroyMenu(m)
        if cmd == 1:
            self.events.put("hide" if self.widget_shown else "show")
        elif cmd == 2:
            self.events.put("exit")

    def _wndproc(self, hwnd, msg, wp, lp):
        if msg == self.WM_TRAY:
            if lp == 0x0202:  # WM_LBUTTONUP
                self.events.put("toggle")
            elif lp == 0x0205:  # WM_RBUTTONUP
                self._menu()
            return 0
        if msg == self.WM_REDRAW:
            self._redraw(1)  # NIM_MODIFY
            return 0
        if msg == self.taskbar_created:  # Explorer restarted: add the icon again
            self._redraw(0)
            return 0
        if msg == 0x0010:  # WM_CLOSE
            _ts.Shell_NotifyIconW(2, ctypes.byref(self._nid(0)))  # NIM_DELETE
            if self.hicon:
                _tu.DestroyIcon(self.hicon)
                self.hicon = None
            _tu.DestroyWindow(hwnd)
            return 0
        if msg == 0x0002:  # WM_DESTROY
            _tu.PostQuitMessage(0)
            return 0
        return _tu.DefWindowProcW(hwnd, msg, wp, lp)

    def _run(self):
        try:
            self._proc = WNDPROC(self._wndproc)  # keep a reference
            hinst = _tk32.GetModuleHandleW(None)
            wc = WNDCLASSW(0, self._proc, 0, 0, hinst, None, None, None, None, "PCMonitorTray")
            _tu.RegisterClassW(ctypes.byref(wc))
            self.taskbar_created = _tu.RegisterWindowMessageW("TaskbarCreated")
            self.hwnd = _tu.CreateWindowExW(0, "PCMonitorTray", APP_NAME, 0, 0, 0, 0, 0, None, None, hinst, None)
            self._redraw(0)  # NIM_ADD
        finally:
            self.ready.set()
        msg = wt.MSG()
        while _tu.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _tu.TranslateMessage(ctypes.byref(msg))
            _tu.DispatchMessageW(ctypes.byref(msg))
        self.hwnd = None


# ------------------------------------------------------------------------ UI
BG, LINE, FG, MUTED, TRACK = "#0e121a", "#2a3242", "#f1f4f9", "#9aa6b8", "#232a36"
ACCENT, UP, WARN, CRIT, OK = "#6aa2ff", "#c09bff", "#ffc04a", "#ff7070", "#3ddc84"
KEY = "#010203"  # transparent color for the rounded corners
BASE_W = 172


def level_color(p):
    return CRIT if p >= 90 else WARN if p >= 75 else ACCENT


def round_rect(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


def png_from_window(tkwin, w, h, path):
    """Render a Tk window itself (PrintWindow) to a PNG; used only for testing."""
    import struct
    import zlib
    gdi = ctypes.windll.gdi32
    hwnd = u32.GetAncestor(tkwin.winfo_id(), 2)
    hdc_win = u32.GetDC(hwnd)
    hdc = gdi.CreateCompatibleDC(hdc_win)
    bmp = gdi.CreateCompatibleBitmap(hdc_win, w, h)
    gdi.SelectObject(hdc, bmp)
    u32.PrintWindow(hwnd, hdc, 2)

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                    ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("x", wt.LONG), ("y", wt.LONG), ("c1", wt.DWORD), ("c2", wt.DWORD)]
    bih = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi.GetDIBits(hdc, bmp, 0, h, buf, ctypes.byref(bih), 0)
    gdi.DeleteObject(bmp)
    gdi.DeleteDC(hdc)
    u32.ReleaseDC(hwnd, hdc_win)
    raw = bytearray()
    for yy in range(h):
        raw.append(0)
        row = buf.raw[yy * w * 4:(yy + 1) * w * 4]
        for xx in range(w):
            b, g, r = row[xx * 4], row[xx * 4 + 1], row[xx * 4 + 2]
            if (r, g, b) == (1, 2, 3):
                r, g, b = 200, 200, 200  # transparent corners shown as light grey
            raw += bytes((r, g, b))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(data)


class RamPopup:
    """Small window listing the apps using the most RAM; opened by clicking the RAM row."""
    BASE_W, ROWS = 236, 10

    def __init__(self, widget):
        self.w = widget
        self.apps, self.job, self.drag = [], None, None
        self.top = tk.Toplevel(widget.root)
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.attributes("-transparentcolor", KEY)
        self.top.attributes("-alpha", max(widget.alpha, 0.94))
        self.top.configure(bg=KEY)
        self.cv = tk.Canvas(self.top, bg=KEY, highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_motion)
        self.cv.bind("<ButtonRelease-1>", lambda e: setattr(self, "drag", None))
        self.cv.bind("<Motion>", self.on_hover)
        self.top.bind("<Escape>", lambda e: self.close())
        self.refresh()
        self.place()

    def size(self):
        P = self.w.px
        return P(self.BASE_W), P(30 + self.ROWS * 19 + 50)

    def place(self):
        W, H = self.size()
        root = self.w.root
        wx, wy, ww = root.winfo_x(), root.winfo_y(), self.w.W
        wa = work_area(wx + ww // 2, wy + 10) or (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
        gap = self.w.px(6)
        x = wx - W - gap if wx - W - gap >= wa[0] else min(wx + ww + gap, wa[2] - W)
        y = max(wa[1], min(wy, wa[3] - H))
        self.top.geometry(f"{W}x{H}+{x}+{y}")

    def refresh(self):
        try:
            self.apps = top_apps(self.ROWS)
        except OSError:
            self.apps = []
        self.draw()
        self.job = self.top.after(2000, self.refresh)

    def draw(self):
        c, P = self.cv, self.w.px
        W, H = self.size()
        c.configure(width=W, height=H)
        c.delete("all")
        round_rect(c, 1, 1, W - 2, H - 2, P(9), fill=BG, outline=LINE)
        pad = P(10)
        f_t = ("Segoe UI Semibold", -max(8, P(11)))
        f_n = ("Segoe UI", -max(8, P(10.5)))
        f_v = ("Consolas", -max(8, P(10.5)), "bold")
        f_s = ("Segoe UI", -max(7, P(9.5)))
        y = P(15)
        c.create_text(pad, y, text="Top RAM apps", fill=FG, font=f_t, anchor="w")
        c.create_text(W - pad, y, text="✕", fill=MUTED, font=("Segoe UI", -max(8, P(11))), anchor="e", tags=("close",))
        y = P(30)
        mt, mu = memory()
        top = max([a[1] for a in self.apps] + [1])
        name_w, val_w = P(104), P(52)
        bx0, bx1 = pad + name_w, W - pad - val_w - P(6)
        for name, b, n in self.apps:
            cy = y + P(19) / 2
            label = name if len(name) <= 16 else name[:15] + "…"
            if n > 1:
                label += f" ×{n}"
            c.create_text(pad, cy, text=label, fill=FG, font=f_n, anchor="w")
            share = b / mt * 100 if mt else 0
            col = CRIT if share >= 20 else WARN if share >= 10 else ACCENT
            c.create_line(bx0, cy, bx1, cy, fill=TRACK, width=max(2, P(4)), capstyle="round")
            c.create_line(bx0, cy, bx0 + (bx1 - bx0) * b / top, cy, fill=col, width=max(2, P(4)), capstyle="round")
            val = f"{b / 2**30:.2f} GB" if b >= 2**30 else f"{b / 2**20:.0f} MB"
            c.create_text(W - pad, cy, text=val, fill=FG, font=f_v, anchor="e")
            y += P(19)
        if not self.apps:
            c.create_text(W / 2, y + P(40), text="Couldn't read the app list", fill=MUTED, font=f_n)
        y = H - P(42)
        c.create_line(pad, y, W - pad, y, fill=LINE)
        c.create_text(pad, y + P(11), fill=MUTED, font=f_s, anchor="w",
                      text=f"Used {mu / 2**30:.1f} of {mt / 2**30:.1f} GB · free {(mt - mu) / 2**30:.1f} GB")
        by = y + P(29)
        self.button(pad, by, "Startup apps", "startup")
        self.button(pad + P(92), by, "Task Manager", "taskmgr")

    def button(self, x, cy, text, tag):
        c, P = self.cv, self.w.px
        f = ("Segoe UI Semibold", -max(8, P(10)))
        tid = c.create_text(x + P(8), cy, text=text, fill=ACCENT, font=f, anchor="w", tags=(tag,))
        x0, y0, x1, y1 = c.bbox(tid)
        rid = round_rect(c, x0 - P(8), cy - P(9), x1 + P(8), cy + P(9), P(5), fill=TRACK, outline="", tags=(tag,))
        c.tag_raise(tid, rid)

    def tag_at(self, e):
        for item in self.cv.find_overlapping(e.x - 1, e.y - 1, e.x + 1, e.y + 1):
            for t in self.cv.gettags(item):
                if t in ("close", "startup", "taskmgr"):
                    return t
        return None

    def on_hover(self, e):
        self.cv.configure(cursor="hand2" if self.tag_at(e) else "")

    def on_press(self, e):
        t = self.tag_at(e)
        if t == "close":
            self.close()
        elif t == "startup":
            try:
                os.startfile("ms-settings:startupapps")
            except OSError:
                pass
        elif t == "taskmgr":
            try:
                os.startfile("taskmgr.exe")
            except OSError:
                pass
        else:
            self.drag = (e.x_root - self.top.winfo_x(), e.y_root - self.top.winfo_y())

    def on_motion(self, e):
        if self.drag:
            self.top.geometry(f"+{e.x_root - self.drag[0]}+{e.y_root - self.drag[1]}")

    def close(self):
        if self.job:
            self.top.after_cancel(self.job)
        self.top.destroy()
        self.w.popup_win = None


class Widget:
    def __init__(self, snap=None):
        self.cfg = load_cfg()
        self.scale = min(1.8, max(0.5, float(self.cfg.get("scale", 1.0))))
        self.alpha = min(1.0, max(0.3, float(self.cfg.get("alpha", 0.82))))
        self.details = bool(self.cfg.get("details", False))
        self.hist = {"cpu": [], "gpu": [], "rx": [], "tx": []}
        self.s = {}
        self.hover = False
        self.mode = None
        self.cpu, self.net, self.gpu = Cpu(), Net(), Gpu()
        self.temps = Temps()

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-transparentcolor", KEY)
        self.root.attributes("-alpha", self.alpha)
        self.root.configure(bg=KEY)
        try:
            self.root.iconbitmap(default=os.path.join(RES_DIR, "pc_monitor.ico"))
        except tk.TclError:
            pass
        self.no_save = False
        self.popup_win = None
        self.ram_band = (0, 0)
        self.press = None
        self.dpi = self.root.winfo_fpixels("1i") / 96.0
        self.cv = tk.Canvas(self.root, bg=KEY, highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)

        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_motion)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Button-3>", lambda e: self.popup(e.x_root, e.y_root))
        self.cv.bind("<Control-MouseWheel>", lambda e: self.set_scale(self.scale + (0.1 if e.delta > 0 else -0.1)))
        self.cv.bind("<Motion>", self.on_hover_move)
        self.cv.bind("<Enter>", lambda e: self.set_hover(True))
        self.cv.bind("<Leave>", lambda e: self.set_hover(False))
        self.root.bind("<Control-plus>", lambda e: self.set_scale(self.scale + 0.1))
        self.root.bind("<Control-equal>", lambda e: self.set_scale(self.scale + 0.1))
        self.root.bind("<Control-minus>", lambda e: self.set_scale(self.scale - 0.1))
        self.root.bind("<Control-0>", lambda e: self.set_scale(1.0))
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

        self.layout()
        self.place_initial()
        self.tray = None if snap else Tray()
        self.in_tray = False
        if self.tray and self.cfg.get("in_tray"):
            self.minimize()
        self.tick()
        if self.tray:
            self.poll_tray()
        if snap:
            self.root.after(4500, lambda: self.snapshot(snap))
        elif FROZEN and not is_installed_copy() and not self.cfg.get("asked_install"):
            self.root.after(1500, self.offer_install)

    def offer_install(self):
        from tkinter import messagebox
        self.cfg["asked_install"] = True
        self.save()
        if messagebox.askyesno(
                APP_NAME,
                "Install PC Monitor on this PC?\n\n"
                "It copies the app to your user Programs folder and adds Desktop and Start menu shortcuts. "
                "No administrator rights are needed.\n\n"
                "Choose No to just run it from here. You can install later from the right-click menu.",
                parent=self.root):
            self.do_install()

    def do_install(self):
        from tkinter import messagebox
        try:
            install_and_restart()
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Couldn't install: {e}", parent=self.root)
            return
        self.quit()

    def do_uninstall(self):
        from tkinter import messagebox
        if not messagebox.askyesno(
                APP_NAME,
                "Uninstall PC Monitor?\n\nThis removes its shortcuts, the Start with Windows entry, its settings"
                + (" and the installed app folder." if is_installed_copy() else "."),
                icon="warning", parent=self.root):
            return
        uninstall()
        self.no_save = True
        self.quit()

    # ---- geometry
    def px(self, v):
        return round(v * self.scale * self.dpi)

    def layout(self):
        rows = 5 + (2 if self.details else 0)
        h = 3 + 15 + 3 + 6 * 15 + 5 * 3 + (4 * (11 + 1) if self.details else 0) + 6
        self.W, self.H = self.px(BASE_W), self.px(h)
        self.cv.configure(width=self.W, height=self.H)
        x, y = self.root.winfo_x(), self.root.winfo_y()
        self.root.geometry(f"{self.W}x{self.H}+{x}+{y}")
        _ = rows

    def place_initial(self):
        self.root.update_idletasks()
        x, y = self.cfg.get("x"), self.cfg.get("y")
        if isinstance(x, int) and isinstance(y, int) and work_area(x + 5, y + 5):
            wa = work_area(x + 5, y + 5)
            if wa[0] - 40 <= x <= wa[2] - 30 and wa[1] - 10 <= y <= wa[3] - 30:
                self.root.geometry(f"+{x}+{y}")
                return
        self.move_to("right")

    def move_to(self, where):
        cx = self.root.winfo_x() + self.W // 2
        cy = self.root.winfo_y() + self.H // 2
        wa = work_area(cx, cy) or (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        y = wa[1] + (wa[3] - wa[1] - self.H) // 2
        x = wa[0] + (wa[2] - wa[0] - self.W) // 2 if where == "center" else wa[2] - self.W - self.px(12)
        self.root.geometry(f"+{x}+{y}")
        self.save()

    def save(self):
        self.cfg.update(x=self.root.winfo_x(), y=self.root.winfo_y(), scale=self.scale,
                        alpha=self.alpha, details=self.details)
        save_cfg(self.cfg)

    def set_scale(self, s):
        self.scale = round(min(1.8, max(0.5, s)), 2)
        self.layout()
        self.draw()
        self.save()

    def set_alpha(self, a):
        self.alpha = a
        self.root.attributes("-alpha", a)
        self.save()

    def toggle_details(self):
        self.details = not self.details
        self.layout()
        self.draw()
        self.save()

    # ---- tray
    def minimize(self):
        """Hide the widget; the tray icon by the clock keeps showing download/upload speed."""
        if not self.tray:
            return
        if self.popup_win:
            self.popup_win.close()
        self.root.withdraw()
        self.in_tray = self.cfg["in_tray"] = True
        self.tray.widget_shown = False
        save_cfg(self.cfg)

    def restore(self):
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.lift()
        self.in_tray = self.cfg["in_tray"] = False
        if self.tray:
            self.tray.widget_shown = True
        self.hover = False
        self.draw()
        save_cfg(self.cfg)

    def poll_tray(self):
        import queue
        try:
            while True:
                ev = self.tray.events.get_nowait()
                if ev == "exit":
                    self.quit()
                    return
                if ev == "show" or (ev == "toggle" and self.in_tray):
                    self.restore()
                elif ev in ("hide", "toggle"):
                    self.minimize()
        except queue.Empty:
            pass
        self.root.after(150, self.poll_tray)

    def set_hover(self, on):
        if self.mode is None:
            self.hover = on
            self.draw()

    # ---- data
    def tick(self):
        s = self.s
        s["cpu"] = self.cpu.sample()
        s["memT"], s["memU"] = memory()
        s["rx"], s["tx"] = self.net.sample()
        s["gpu"] = self.gpu.current()
        s["tcpu"], tg = self.temps.current()
        s["tgpu"] = s["gpu"]["temp"] if s["gpu"] and s["gpu"].get("temp") is not None else tg
        self.push("cpu", s["cpu"])
        if s["gpu"]:
            self.push("gpu", s["gpu"]["util"])
        if s["rx"] is not None:
            self.push("rx", s["rx"])
            self.push("tx", s["tx"])
        if self.tray:
            self.tray.update(s["rx"], s["tx"],
                             f"{APP_NAME}\n↓ Download {fmt_rate(s['rx'])}\n↑ Upload {fmt_rate(s['tx'])}\n"
                             f"Since start: ↓ {fmt_bytes(self.net.total_rx)}  ↑ {fmt_bytes(self.net.total_tx)}")
        if not self.in_tray:
            self.draw()
        self.root.after(1000, self.tick)

    def push(self, k, v):
        h = self.hist[k]
        h.append(v)
        del h[:-HIST]

    # ---- drawing
    def draw(self):
        c, P, W, H = self.cv, self.px, self.W, self.H
        c.delete("all")
        r = P(9)
        self.round_rect(1, 1, W - 2, H - 2, r, fill=BG, outline=LINE)
        pad = P(7)
        f_lbl = ("Segoe UI Semibold", -max(7, P(9.5)))
        f_val = ("Consolas", -max(8, P(11)), "bold")
        f_det = ("Consolas", -max(7, P(9)))

        # header strip
        y = P(3) + P(15) / 2
        stale = self.s.get("cpu") is None
        c.create_oval(pad, y - P(2.5), pad + P(5), y + P(2.5), fill=MUTED if stale else OK, outline="")
        c.create_text(pad + P(10), y, text="PC MONITOR", fill=MUTED, font=f_lbl, anchor="w")
        if self.hover:
            bx = W - pad
            c.create_text(bx, y, text="✕", fill=MUTED, font=("Segoe UI", -max(8, P(10))), anchor="e", tags=("btn_close",))
            c.create_text(bx - P(18), y, text="•••", fill=MUTED, font=("Segoe UI", -max(7, P(8))), anchor="e", tags=("btn_menu",))
            if self.tray:
                c.create_text(bx - P(40), y, text="—", fill=MUTED, font=("Segoe UI", -max(8, P(10))), anchor="e",
                              tags=("btn_min",))
        y = P(3) + P(15) + P(3)

        label_w, val_w, gap = P(30), P(52), P(6)
        tx0, tx1 = pad + label_w + gap, W - pad - val_w - gap
        rowh = P(15)

        def row(label, value, color=FG):
            cy = y + rowh / 2
            c.create_text(pad, cy, text=label, fill=MUTED, font=f_lbl, anchor="w")
            c.create_text(W - pad, cy, text=value, fill=color, font=f_val, anchor="e")
            return cy

        s = self.s
        # CPU
        cpu = s.get("cpu", 0.0)
        row("CPU", f"{cpu:.0f}%", level_color(cpu) if cpu >= 75 else FG)
        self.spark(self.hist["cpu"], tx0, y + P(2), tx1, y + rowh - P(2), 100, level_color(cpu))
        y += rowh + P(3)
        # RAM
        mt, mu = s.get("memT", 0), s.get("memU", 0)
        rp = mu / mt * 100 if mt else 0
        ram_top = y
        if self.popup_win or (self.hover and self.over_ram):
            round_rect(c, pad - P(3), y, W - pad + P(3), y + rowh, P(4), fill=TRACK, outline="")
        cy = row("RAM ›", f"{rp:.0f}%", level_color(rp) if rp >= 75 else FG)
        bw = max(2, P(4))
        c.create_line(tx0, cy, tx1, cy, fill=TRACK, width=bw, capstyle="round")
        if rp > 0:
            c.create_line(tx0, cy, tx0 + (tx1 - tx0) * rp / 100, cy, fill=level_color(rp), width=bw, capstyle="round")
        y += rowh
        if self.details:
            c.create_text(tx0, y + P(5), text=f"{mu / 2**30:.1f} / {mt / 2**30:.1f} GB", fill=MUTED, font=f_det, anchor="w")
            y += P(12)
        self.ram_band = (ram_top, y)
        y += P(3)
        # GPU
        g = s.get("gpu")
        if g:
            row("GPU", f"{g['util']:.0f}%", level_color(g["util"]) if g["util"] >= 75 else FG)
            self.spark(self.hist["gpu"], tx0, y + P(2), tx1, y + rowh - P(2), 100, level_color(g["util"]))
        else:
            waiting = self.gpu.src == "starting"
            row("GPU", "…" if waiting else "N/A", MUTED)
            if not waiting:
                c.create_text((tx0 + tx1) / 2, y + rowh / 2, text="not available", fill=MUTED, font=f_det)
        y += rowh
        if self.details:
            if g:
                parts = []
                if g.get("vu") is not None:
                    parts.append(("VRAM " + f"{g['vu'] / 2**30:.1f}/{g['vt'] / 2**30:.1f} GB") if g.get("vt")
                                 else f"VRAM {g['vu'] / 2**30:.1f} GB")
                det = " · ".join(parts) or g["name"]
            else:
                det = "no GPU data"
            c.create_text(tx0, y + P(5), text=det, fill=MUTED, font=f_det, anchor="w")
            y += P(12)
        y += P(3)
        # temperatures
        cy = y + rowh / 2
        c.create_text(pad, cy, text="TEMP", fill=MUTED, font=f_lbl, anchor="w")
        half = (W - pad - tx0) / 2
        for i, (name, t) in enumerate((("CPU", s.get("tcpu")), ("GPU", s.get("tgpu")))):
            x = tx0 + i * half
            c.create_text(x, cy, text=name, fill=MUTED, font=f_lbl, anchor="w")
            vx = x + P(22)
            if t is None:
                c.create_text(vx, cy, text="–", fill=MUTED, font=f_val, anchor="w")
            else:
                col = CRIT if t >= 90 else WARN if t >= 80 else FG
                c.create_text(vx, cy, text=f"{t:.0f}°C", fill=col, font=f_val, anchor="w")
        y += rowh
        if self.details:
            st = self.temps.source or self.temps.status
            if s.get("tcpu") is not None:
                det = {"wmi": "CPU temp via LibreHardwareMonitor", "web": "CPU temp via LHM web server",
                       "zone": "CPU temp: ACPI zone (approx.)"}.get(st, "")
            else:
                det = {"wmi": "LHM: no CPU sensor (see menu)", "lhm": "LHM: run as admin (see menu)",
                       "checking": "CPU temp: checking…"}.get(st, "CPU temp: needs LHM (see menu)")
            c.create_text(tx0, y + P(5), text=det, fill=MUTED, font=f_det, anchor="w")
            y += P(12)
        y += P(3)
        # network
        net_max = max([64 * 1024] + self.hist["rx"] + self.hist["tx"]) * 1.1
        row("↓ IN", fmt_rate(s.get("rx")))
        self.spark(self.hist["rx"], tx0, y + P(2), tx1, y + rowh - P(2), net_max, ACCENT)
        y += rowh + P(3)
        row("↑ OUT", fmt_rate(s.get("tx")))
        self.spark(self.hist["tx"], tx0, y + P(2), tx1, y + rowh - P(2), net_max, UP)
        if self.details:
            y += rowh
            c.create_text(tx0, y + P(5), text=f"Total ↓ {fmt_bytes(self.net.total_rx)}  ↑ {fmt_bytes(self.net.total_tx)}",
                          fill=MUTED, font=f_det, anchor="w")

        if self.hover or self.mode == "resize":
            gx, gy, g = W - P(4), H - P(4), P(7)
            col = ACCENT if self.mode == "resize" else MUTED
            c.create_line(gx - g, gy, gx, gy - g, fill=col, width=max(1, P(1.3)), tags=("grip",))
            c.create_line(gx - g / 2, gy, gx, gy - g / 2, fill=col, width=max(1, P(1.3)), tags=("grip",))
            c.create_rectangle(gx - g - P(2), gy - g - P(2), gx + P(2), gy + P(2), outline="", fill="", tags=("grip",))

    def spark(self, data, x0, y0, x1, y1, vmax, color):
        c = self.cv
        c.create_line(x0, y1, x1, y1, fill=TRACK)
        if len(data) < 2:
            return
        step = (x1 - x0) / (HIST - 1)
        off = HIST - len(data)
        pts = []
        for i, v in enumerate(data):
            pts += [x0 + (off + i) * step, y1 - min(1.0, v / vmax) * (y1 - y0)]
        c.create_polygon([x0 + off * step, y1] + pts + [x1, y1], fill=mix(BG, color, 0.30), outline="")
        c.create_line(pts, fill=color, width=max(1, self.px(1.2)))

    def round_rect(self, x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
               x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        self.cv.create_polygon(pts, smooth=True, **kw)

    # ---- mouse
    def tag_at(self, e):
        for item in self.cv.find_overlapping(e.x - 2, e.y - 2, e.x + 2, e.y + 2):
            for t in self.cv.gettags(item):
                if t in ("btn_close", "btn_menu", "btn_min", "grip"):
                    return t
        return None

    def on_press(self, e):
        t = self.tag_at(e)
        if t == "btn_close":
            self.quit()
        elif t == "btn_menu":
            self.popup(e.x_root, e.y_root)
        elif t == "btn_min":
            self.minimize()
        elif t == "grip":
            self.mode, self.start = "resize", (e.x_root, e.y_root, self.scale)
        else:
            self.mode, self.start = "drag", (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())
            self.press = (e.x_root, e.y_root, e.y)

    def on_motion(self, e):
        if self.mode == "drag":
            self.root.geometry(f"+{e.x_root - self.start[0]}+{e.y_root - self.start[1]}")
        elif self.mode == "resize":
            sx, sy, s0 = self.start
            d = ((e.x_root - sx) + (e.y_root - sy)) / 2
            s = round(min(1.8, max(0.5, s0 + d / (BASE_W * self.dpi))), 2)
            if s != self.scale:
                self.scale = s
                self.layout()
                self.draw()

    def on_release(self, e):
        was_click = (self.mode == "drag" and self.press is not None
                     and abs(e.x_root - self.press[0]) + abs(e.y_root - self.press[1]) < 4
                     and self.ram_band[0] <= self.press[2] <= self.ram_band[1])
        self.press = None
        if self.mode:
            self.mode = None
            self.save()
            self.draw()
        if was_click:
            self.toggle_ram_popup()
        elif self.popup_win:
            self.popup_win.place()  # keep the list next to the widget after a move

    @property
    def over_ram(self):
        try:
            y = self.cv.winfo_pointery() - self.cv.winfo_rooty()
        except tk.TclError:
            return False
        return self.ram_band[0] <= y <= self.ram_band[1]

    def on_hover_move(self, e):
        over = self.ram_band[0] <= e.y <= self.ram_band[1]
        self.cv.configure(cursor="hand2" if over else "")
        if over != getattr(self, "_was_over", False):
            self._was_over = over
            self.draw()

    def toggle_ram_popup(self):
        if self.popup_win:
            self.popup_win.close()
        else:
            self.popup_win = RamPopup(self)
        self.draw()

    # ---- menu
    def popup(self, x, y):
        m = tk.Menu(self.root, tearoff=0)
        if self.tray:
            m.add_command(label="Minimize to tray (by the clock)", command=self.minimize)
        m.add_command(label="Close top RAM apps" if self.popup_win else "Show top RAM apps",
                      command=self.toggle_ram_popup)
        m.add_separator()
        m.add_command(label="Larger", command=lambda: self.set_scale(self.scale + 0.1))
        m.add_command(label="Smaller", command=lambda: self.set_scale(self.scale - 0.1))
        m.add_command(label=f"Reset size (now {self.scale * 100:.0f}%)", command=lambda: self.set_scale(1.0))
        op = tk.Menu(m, tearoff=0)
        self._alpha_var = tk.DoubleVar(value=self.alpha)
        for a in (0.4, 0.55, 0.7, 0.85, 1.0):
            op.add_radiobutton(label=f"{a * 100:.0f}%", value=a, variable=self._alpha_var,
                               command=lambda a=a: self.set_alpha(a))
        m.add_cascade(label="Opacity", menu=op)
        self._det_var = tk.BooleanVar(value=self.details)
        m.add_checkbutton(label="Show details (RAM GB, VRAM)", variable=self._det_var, command=self.toggle_details)
        m.add_command(label="About CPU temperature…", command=self.temp_help)
        m.add_command(label="Check CPU temperature…", command=self.temp_check)
        m.add_separator()
        m.add_command(label="Move to right edge", command=lambda: self.move_to("right"))
        m.add_command(label="Move to center", command=lambda: self.move_to("center"))
        m.add_separator()
        self._auto_var = tk.BooleanVar(value=autostart_get())
        m.add_checkbutton(label="Start with Windows", variable=self._auto_var,
                          command=lambda: autostart_set(self._auto_var.get()))
        if FROZEN and not is_installed_copy():
            m.add_command(label="Install on this PC…", command=self.do_install)
        if FROZEN:
            m.add_command(label="Uninstall…", command=self.do_uninstall)
        m.add_separator()
        m.add_command(label="Exit", command=self.quit)
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def snapshot(self, path):
        """Test helper: save the widget (and, with --ram, the RAM list) as PNGs, then exit."""
        self.hover = "--hover" in sys.argv
        if "--ram" in sys.argv and not self.popup_win:
            self.popup_win = RamPopup(self)
            self.root.after(800, lambda: self.snapshot(path))
            return
        self.draw()
        self.root.update()
        png_from_window(self.root, self.W, self.H, path)
        if self.popup_win:
            pw, ph = self.popup_win.size()
            png_from_window(self.popup_win.top, pw, ph, path.replace(".png", "_ram.png"))
            print(f"popup {pw}x{ph} at {self.popup_win.top.winfo_x()},{self.popup_win.top.winfo_y()}", flush=True)
        print(f"window {self.W}x{self.H} at {self.root.winfo_x()},{self.root.winfo_y()}; dpi scale {self.dpi:.2f}",
              flush=True)
        self.quit()

    def temp_help(self):
        from tkinter import messagebox
        st = self.temps.source or self.temps.status
        has_cpu = self.temps.current()[0] is not None
        if st in ("wmi", "web") and has_cpu:
            msg = ("CPU temperature is read from LibreHardwareMonitor, which is running now.\n\n"
                   "Keep it running (it can start minimized with Windows) to keep the CPU temperature in PC Monitor.")
        elif st == "zone" and has_cpu:
            msg = ("CPU temperature comes from the Windows ACPI thermal zone. It is close to the CPU temperature "
                   "but not exact.\n\nFor the exact CPU package temperature, run LibreHardwareMonitor.")
        elif st in ("wmi", "web"):
            msg = ("LibreHardwareMonitor is running, but it gives no CPU temperature.\n\n"
                   "Open LibreHardwareMonitor and look at the CPU section:\n"
                   "- If it shows no temperatures there either, its hardware driver is missing or blocked. "
                   "Use the newest LibreHardwareMonitor and accept when it offers to install the PawnIO driver. "
                   "If Windows Security blocked a driver called WinRing0, use the newest version rather than "
                   "allowing the old driver.\n"
                   "- Run it as administrator (right-click > Run as administrator).")
        elif st == "lhm":
            msg = ("LibreHardwareMonitor is running, but PC Monitor can't read it.\n\n"
                   "1. Close it and start it again with right-click > Run as administrator "
                   "(it shares its sensors with other apps only when it runs as administrator).\n"
                   "2. Or, in LibreHardwareMonitor: Options > Remote Web Server > Run (port 8085).\n\n"
                   "PC Monitor checks again every 30 seconds.")
        else:
            msg = ("Windows doesn't let ordinary apps read the CPU temperature sensor. It needs a hardware driver "
                   "that runs with administrator rights.\n\n"
                   "To show CPU temperature:\n"
                   "1. Install LibreHardwareMonitor (free, open source) from its official GitHub page.\n"
                   "2. Run it (it asks for administrator rights). In its Options menu you can turn on "
                   "\"Start Minimized\", \"Minimize To Tray\" and \"Run On Windows Startup\".\n"
                   "3. PC Monitor picks up the CPU temperature within about 30 seconds.\n\n"
                   "GPU temperature already works on NVIDIA cards without it.")
        messagebox.showinfo("CPU temperature", msg, parent=self.root)

    def temp_check(self):
        """Run the temperature diagnosis in the background, then show it and copy it to the clipboard."""
        def work():
            rep = temp_report()
            self.root.after(0, lambda: show(rep))

        def show(rep):
            from tkinter import messagebox
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(rep)
            except tk.TclError:
                pass
            messagebox.showinfo("CPU temperature check",
                                rep + "\n\n(This report is copied to the clipboard - paste it to send it.)",
                                parent=self.root)
        threading.Thread(target=work, daemon=True).start()

    def quit(self):
        if self.tray:
            self.tray.close()
        self.temps.stop()
        if self.popup_win:
            self.popup_win.close()
        if not self.no_save:
            self.save()
        self.gpu.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def temp_report():
    try:
        r = subprocess.run(Temps._ps(PS_TEMP_DIAG.replace("__VER__", APP_VERSION)), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=60,
                           creationflags=NO_WINDOW)
        return r.stdout.strip() or "The check printed nothing."
    except (OSError, subprocess.SubprocessError) as e:
        return f"The check failed: {e}"


def selftest():
    cpu, net, gpu, temps = Cpu(), Net(), Gpu(), Temps()
    for _ in range(4):
        time.sleep(1.2)
        mt, mu = memory()
        rx, tx = net.sample()
        g = gpu.current()
        print(f"cpu {cpu.sample():5.1f}%  ram {mu / 2**30:.1f}/{mt / 2**30:.1f} GB  "
              f"in {fmt_rate(rx)}  out {fmt_rate(tx)}  gpu[{gpu.src}] {g}  "
              f"temps[{temps.source}/{temps.status}] {temps.current()}", flush=True)
    gpu.stop()
    temps.stop()


def log_error(text):
    try:
        os.makedirs(CFG_DIR, exist_ok=True)
        with open(os.path.join(CFG_DIR, "error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


def _excepthook(kind, value, tb):
    import traceback
    log_error("".join(traceback.format_exception(kind, value, tb)))


sys.excepthook = _excepthook
threading.excepthook = lambda a: _excepthook(a.exc_type, a.exc_value, a.exc_traceback)
tk.Tk.report_callback_exception = lambda self, k, v, tb: _excepthook(k, v, tb)


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    if "--tempcheck" in sys.argv:
        print(temp_report())
        return
    if "--selftest" in sys.argv:
        selftest()
        return
    snap = sys.argv[sys.argv.index("--snap") + 1] if "--snap" in sys.argv else None
    if not snap:  # one copy at a time (test snapshots excepted)
        k32.CreateMutexW(None, False, "Local\\PCMonitorWidget")
        if ctypes.get_last_error() == 183:
            return
    Widget(snap).run()


if __name__ == "__main__":
    main()
