PC Monitor 1.4.0
================
A small always-on-top widget that shows CPU, RAM, GPU, temperatures and network usage.
No internet, account or Python needed.

HOW TO RUN
1. Extract the whole ZIP first (right-click the ZIP > Extract All).
   Running it from inside the ZIP will not work.
2. Open the extracted "PC Monitor" folder and double-click "PC Monitor.exe".
   Keep the "_internal" folder next to it.
3. On first run it asks to install. Yes = copies it to your user Programs folder and
   adds Desktop and Start menu shortcuts (no admin rights). No = runs from where it is.

IF WINDOWS BLOCKS IT
- "Windows protected your PC": click "More info", then "Run anyway".
- Antivirus removed it: Windows Security > Virus & threat protection > Protection history >
  choose the PC Monitor item > Actions > Allow on device / Restore.
- If the ZIP came from the internet or a chat app: before extracting, right-click the ZIP >
  Properties > tick "Unblock" > OK.

TEMPERATURES
- GPU temperature works on NVIDIA cards out of the box.
- CPU temperature: Windows only lets apps with a hardware driver and administrator rights
  read it, so PC Monitor reads it from LibreHardwareMonitor (free, open source):
  1. Install the newest LibreHardwareMonitor from its official GitHub page.
     If it offers to install the PawnIO driver, accept (without it there are no CPU temperatures).
  2. Run it as administrator (right-click > Run as administrator).
     Check that LibreHardwareMonitor itself shows temperatures under the CPU.
  3. In its Options menu turn on "Start Minimized", "Minimize To Tray" and "Run On Windows Startup".
  PC Monitor shows the CPU temperature within about 30 seconds.
  If it still doesn't: in LibreHardwareMonitor turn on Options > Remote Web Server > Run.
- Right-click > "Check CPU temperature..." finds the cause, says what to do, and copies a
  report to the clipboard that you can send for help.
- On some PCs PC Monitor can also show an approximate CPU temperature from the Windows
  ACPI thermal zone without LibreHardwareMonitor.

USING IT
- Download and upload speed also show on PC Monitor's icon next to the clock
  (top line = download, bottom line = upload). Hover it for totals since start.
- Minimize to the clock: the "-" button at the top of the widget, or right-click >
  "Minimize to tray". Click the icon by the clock to show the widget again;
  right-click it for Show widget / Exit.
  If the icon is hidden under the "^" arrow, drag it next to the clock.
- Drag anywhere on the widget to move it.
- Drag the bottom-right corner, or Ctrl + mouse wheel, to resize.
- Click the RAM row to see the apps using the most RAM.
- Right-click for opacity, details, position, Start with Windows, Uninstall and Exit.

Problems are written to %APPDATA%\PCMonitor\error.log
