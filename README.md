# PC Monitor

A small, semi-transparent, always-on-top desktop widget for Windows that shows live
**CPU**, **RAM**, **GPU** (with VRAM), **CPU/GPU temperatures** and **network** speed.

![PC Monitor](standalone/pc_monitor.png)

- No installer, no admin rights, no internet and no account needed.
- One small window (about 170 px wide) you can drag anywhere, resize and fade.
- Download and upload speed also show live on its icon next to the taskbar clock, and it can
  minimize to that icon.
- Click the RAM row to see which apps use the most memory.
- Written in plain Python (standard library only: `ctypes` + `tkinter`), packaged as a Windows `.exe`.

## Download

Get **PC Monitor.zip** (recommended) or **PC Monitor.exe** from the
[Releases](../../releases) page.

1. Right-click the ZIP > **Properties** > tick **Unblock** > OK (files from the internet are blocked by default).
2. Right-click > **Extract All**, open the folder and run **PC Monitor.exe**. Keep the `_internal` folder next to it.
3. On first run it offers to install itself for your user (Desktop and Start menu shortcuts, no admin rights).

If Windows SmartScreen says "Windows protected your PC", click **More info** > **Run anyway**.
The app is not code-signed, so some antivirus tools may warn about it.

## Using it

| Action | How |
| --- | --- |
| Move | Drag anywhere on the widget |
| Resize | Drag the bottom-right corner, or Ctrl + mouse wheel, or Ctrl + / Ctrl − / Ctrl 0 |
| Top RAM apps | Click the RAM row |
| Minimize to the clock | The `—` button on hover, or right-click > *Minimize to tray*. Click the tray icon to bring the widget back |
| Tray icon | Top line = download, bottom line = upload speed; hover for totals since start; right-click for Show widget / Exit |
| Menu | Right-click: opacity, size, details, position, Start with Windows, Install / Uninstall, Exit |

Settings are saved in `%APPDATA%\PCMonitor\settings.json`; errors are logged to `%APPDATA%\PCMonitor\error.log`.

## Where the numbers come from

| Metric | Source |
| --- | --- |
| CPU % | `GetSystemTimes` |
| RAM | `GlobalMemoryStatusEx` |
| Network (speed and totals) | `GetIfTable2` (physical adapters) |
| GPU %, VRAM, GPU temperature | `nvidia-smi` on NVIDIA cards, otherwise Windows GPU engine performance counters |
| CPU temperature | [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) (WMI or its web server), otherwise the Windows ACPI thermal zone where available |

### CPU temperature

Windows does not let ordinary apps read the CPU temperature sensor: that needs a kernel driver
running with administrator rights. PC Monitor therefore reads it from LibreHardwareMonitor:

1. Install the newest LibreHardwareMonitor and accept the **PawnIO** driver when it offers it
   (or run `winget install PawnIO`).
2. Run it **as administrator** and check that it shows temperatures under the CPU.
3. In its **Options** turn on *Start Minimized*, *Minimize To Tray* and *Run On Windows Startup*.

Right-click PC Monitor > **Check CPU temperature…** to find out why the CPU temperature is missing.
It also copies a report to the clipboard.

## Run from source

Requires Python 3.10+ on Windows.

```powershell
pythonw standalone\pc_monitor.pyw          # run the widget
python standalone\pc_monitor.pyw --selftest  # print a few samples
python standalone\pc_monitor.pyw --tempcheck # CPU temperature diagnosis
```

## Build the .exe

```powershell
pip install pyinstaller
.\build.ps1
```

`build.ps1` makes `release\PC Monitor.zip` (folder build) and `release\PC Monitor.exe` (single file).
`standalone\make_icon.py` redraws the icon.

## Claude desktop artifact version

`artifact/` holds the first version of the widget, which runs as a Claude artifact desktop app
(`pc-monitor.html` with the PowerShell stats script embedded; `stats.ps1` is the same script on its own).
The standalone app above does not need Claude.
