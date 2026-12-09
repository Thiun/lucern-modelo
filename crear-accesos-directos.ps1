# Crea en el Escritorio los accesos "Encender Lucern", "Apagar Lucern" y "Reiniciar demo".
$esc = [Environment]::GetFolderPath("Desktop")
$sh = New-Object -ComObject WScript.Shell
foreach ($n in "Encender Lucern", "Apagar Lucern", "Reiniciar demo") {
  $a = $sh.CreateShortcut((Join-Path $esc "$n.lnk"))
  $a.TargetPath = Join-Path $PSScriptRoot "$n.cmd"
  $a.WorkingDirectory = $PSScriptRoot
  $a.Save()
}
Write-Host "Accesos directos creados en $esc"
