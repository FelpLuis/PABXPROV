@echo off
rem Instala/atualiza o UPDOWN Webphone ja apontado para o servidor: o usuario so faz o login.
rem Gerado por install/build-apps.sh (servidor e certificado deste PABX).
title Instalando UPDOWN Webphone
set "BATFILE=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=[IO.File]::ReadAllText($env:BATFILE); iex $s.Substring($s.IndexOf('#PS'+'START'))"
if errorlevel 1 (echo. & echo Falhou. Veja a mensagem acima. & pause & exit /b 1)
echo Pronto: o UPDOWN Webphone foi aberto. Faca o login com seu e-mail e senha.
timeout /t 8 >nul
exit /b 0
#PSSTART
$ErrorActionPreference = 'Stop'
$server = '__SERVER__'
$fp = '__FP__'
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  # certificado proprio do PABX: aceita so o desta instalacao (o mesmo que o app fixa)
  [Net.ServicePointManager]::ServerCertificateValidationCallback = {
    param($a, $cert, $c, $errors)
    if ($errors -eq 'None') { return $true }
    $h = [Convert]::ToBase64String([Security.Cryptography.SHA256]::Create().ComputeHash($cert.GetRawCertData()))
    return ('sha256/' + $h) -eq $fp
  }
  $exe = Join-Path $env:TEMP 'UPDOWN-Webphone-Setup.exe'
  Write-Host "Baixando o webphone de $server ..."
  (New-Object Net.WebClient).DownloadFile("$server/downloads/UPDOWN-Webphone-Setup.exe", $exe)

  # servidor ja configurado: o app abre direto na tela de login
  $dir = Join-Path $env:APPDATA 'UPDOWN Webphone'
  $file = Join-Path $dir 'config.json'
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $cfg = @{}
  if (Test-Path $file) { (Get-Content $file -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $cfg[$_.Name] = $_.Value } }
  $cfg.server = $server
  if ($fp) { $cfg.fingerprint = $fp } else { $cfg.Remove('fingerprint') }
  $cfg.Remove('local')
  [IO.File]::WriteAllText($file, ($cfg | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding $false))

  Write-Host 'Instalando...'
  # so espera o instalador (Start-Process -Wait esperaria tambem o app que ele abre)
  (Start-Process -FilePath $exe -ArgumentList '/S' -PassThru).WaitForExit()
  Remove-Item $exe -ErrorAction SilentlyContinue
} catch {
  Write-Host ("ERRO: " + $_.Exception.Message) -ForegroundColor Red
  if ($_.Exception.InnerException) { Write-Host $_.Exception.InnerException.Message -ForegroundColor Red }
  exit 1
}
exit 0
