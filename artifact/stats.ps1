$ErrorActionPreference='SilentlyContinue'
$nv = [bool](Get-Command nvidia-smi -ErrorAction SilentlyContinue)
$inv = [Globalization.CultureInfo]::InvariantCulture
function NetBytes {
  $rx=0;$tx=0
  foreach($n in [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()){
    if($n.OperationalStatus -ne 'Up' -or $n.NetworkInterfaceType -eq 'Loopback' -or $n.NetworkInterfaceType -eq 'Tunnel'){continue}
    $s=$n.GetIPStatistics(); $rx+=$s.BytesReceived; $tx+=$s.BytesSent
  }
  ,@($rx,$tx)
}
$prev = NetBytes; $pt=[Diagnostics.Stopwatch]::StartNew()
while($true){
  $o=[ordered]@{}
  $o.cpu=[int](Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'").PercentProcessorTime
  $os=Get-CimInstance Win32_OperatingSystem -Property TotalVisibleMemorySize,FreePhysicalMemory
  $o.memT=[int64]$os.TotalVisibleMemorySize*1024; $o.memF=[int64]$os.FreePhysicalMemory*1024
  $cur=NetBytes; $dt=$pt.Elapsed.TotalSeconds; $pt.Restart()
  if($dt -gt 0){ $o.rx=[int64][math]::Max(0,($cur[0]-$prev[0])/$dt); $o.tx=[int64][math]::Max(0,($cur[1]-$prev[1])/$dt) }
  $prev=$cur
  $o.src='none'
  if($nv){
    $l=(& nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits | Select-Object -First 1)
    if($l){ $p=$l -split ',\s*'; if($p.Count -ge 4){ $o.src='nv'; $o.gn=$p[0].Trim(); $o.gpu=[double]::Parse($p[1],$inv); $o.vu=[double]::Parse($p[2],$inv)*1MB; $o.vt=[double]::Parse($p[3],$inv)*1MB; if($p.Count -ge 5){ $t=0.0; if([double]::TryParse($p[4],[Globalization.NumberStyles]::Float,$inv,[ref]$t)){ $o.temp=$t } } } }
  }
  if($o.src -eq 'none'){
    $e=Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -Property Name,UtilizationPercentage
    if($e){
      $g=$e | Group-Object { ($_.Name -split 'engtype_')[-1] } | ForEach-Object { ($_.Group | Measure-Object UtilizationPercentage -Sum).Sum }
      $o.src='pc'; $o.gpu=[math]::Min(100,[double](($g | Measure-Object -Maximum).Maximum))
      $m=Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory -Property DedicatedUsage
      if($m){ $o.vu=[double](($m | Measure-Object DedicatedUsage -Maximum).Maximum) }
    }
  }
  [Console]::Out.WriteLine(($o | ConvertTo-Json -Compress))
  [Console]::Out.Flush()
  Start-Sleep -Milliseconds 900
}
