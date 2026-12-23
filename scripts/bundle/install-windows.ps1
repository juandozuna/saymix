# X32 MCP installer for Windows. Right-click this file > Run with PowerShell.
# If that is blocked:  powershell -ExecutionPolicy Bypass -File install-windows.ps1
# Installs uv (only if missing and you agree), installs x32-mcp from this folder, then connects your AI apps.
# Extra options are passed on to "x32-mcp setup", for example:  -File install-windows.ps1 --host 192.168.1.50
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$spanish = ((Get-Culture).TwoLetterISOLanguageName -eq 'es')
if ($env:X32_LANG) { $spanish = ($env:X32_LANG -eq 'es') }
if ($spanish) { $langCode = 'es' } else { $langCode = 'en' }
function Say($en, $es) { if ($spanish) { Write-Host $es } else { Write-Host $en } }
function Pause-Close { if (-not $env:X32_NO_PAUSE) { Read-Host (@('Press Enter to close', 'Pulsa Enter para cerrar')[[int]$spanish]) | Out-Null } }
function Find-Uv {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in @("$env:USERPROFILE\.local\bin\uv.exe", "$env:USERPROFILE\.cargo\bin\uv.exe")) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

try {
    Say '== X32 MCP installer ==' '== Instalador de X32 MCP =='
    $uv = Find-Uv
    if (-not $uv) {
        Write-Host ''
        Say "This needs 'uv' (a small free tool from astral.sh that installs Python programs). It is not on this PC." "Esto necesita 'uv' (una herramienta pequena y gratuita de astral.sh que instala programas de Python). No esta en este PC."
        Say "It will be downloaded with uv's official installer into your user folder. Your PATH setting is not changed." "Se descargara con el instalador oficial de uv en tu carpeta de usuario. No se cambia tu PATH."
        if ($env:X32_YES -eq '1') { $answer = 'y' }
        elseif ($spanish) { $answer = Read-Host 'Instalar uv ahora? [s/N]' }
        else { $answer = Read-Host 'Install uv now? [y/N]' }
        if ($answer -notmatch '^(y|yes|s|si)$') { throw (@('uv was not installed, so nothing was done.', 'uv no se instalo, asi que no se hizo nada.')[[int]$spanish]) }
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $env:UV_NO_MODIFY_PATH = '1'
        try { Invoke-Expression (Invoke-RestMethod 'https://astral.sh/uv/install.ps1') }
        catch { throw (@('Could not download uv. Check your internet connection and run this again.', 'No se pudo descargar uv. Revisa tu conexion a internet y ejecuta esto de nuevo.')[[int]$spanish]) }
        $uv = Find-Uv
        if (-not $uv) { throw (@('uv was installed but cannot be found.', 'uv se instalo pero no se encuentra.')[[int]$spanish]) }
    }

    $wheel = Get-ChildItem -Path $here -Filter 'x32_mcp-*.whl' | Select-Object -First 1
    if (-not $wheel) { throw (@('The x32_mcp .whl file is not next to this script. Unzip the whole download first.', 'No encuentro el archivo .whl junto a este script. Descomprime primero toda la descarga.')[[int]$spanish]) }
    Write-Host ''
    Say 'Installing x32-mcp...' 'Instalando x32-mcp...'
    # uv reads a space in a path as the end of a package name, so go into the folder and use plain relative names.
    Push-Location $here
    & $uv tool install --force --constraints constraints.txt ('.\' + $wheel.Name)
    $installCode = $LASTEXITCODE
    Pop-Location
    if ($installCode -ne 0) { throw (@('The install failed. If you are offline, connect to the internet (it downloads Python and libraries once) and run this again.', 'La instalacion fallo. Si no tienes internet, conectate (descarga Python y bibliotecas una vez) y ejecuta esto de nuevo.')[[int]$spanish]) }

    $bin = (& $uv tool dir --bin).Trim()
    $exe = Join-Path $bin 'x32-mcp.exe'
    if (-not (Test-Path $exe)) { throw "x32-mcp.exe not found in $bin" }
    Write-Host ''
    & $exe setup --lang $langCode @args
    $code = $LASTEXITCODE
    Pause-Close
    exit $code
}
catch {
    Write-Host ''
    Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red
    Pause-Close
    exit 1
}
