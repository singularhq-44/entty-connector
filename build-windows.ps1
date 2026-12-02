param(
  [Parameter(Mandatory=$true)][string]$MakeNsis,
  [Parameter(Mandatory=$true)][string]$PythonBuildTools
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$compiler = (Resolve-Path -LiteralPath $MakeNsis).Path
$env:PYTHONPATH = (Resolve-Path -LiteralPath $PythonBuildTools).Path
$packageRoot = Join-Path $repo '.test-tools/connector-release'
$downloads = Join-Path $repo 'public/downloads'
New-Item -ItemType Directory -Path $packageRoot,$downloads -Force | Out-Null
$bundle = Join-Path $packageRoot 'app'

python -m PyInstaller --noconfirm --windowed --name 'ENTTY Connector' --contents-directory 'entty-runtime' --paths $repo --distpath $bundle --workpath (Join-Path $packageRoot 'build') --specpath $packageRoot (Join-Path $PSScriptRoot 'app.py')
if ($LASTEXITCODE) { throw 'Could not bundle the ENTTY Connector.' }

$app = Join-Path $bundle 'ENTTY Connector'
$installer = Join-Path $downloads 'entty-connector-setup.exe'
& $compiler "/DPACKAGE=$app" "/DINSTALLER=$installer" (Join-Path $PSScriptRoot 'windows-installer.nsi')
if ($LASTEXITCODE -or !(Test-Path -LiteralPath $installer)) { throw 'Could not build the Windows installer.' }
Get-Item -LiteralPath $installer | Select-Object FullName,Length
