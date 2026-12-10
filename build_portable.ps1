param([switch]$SkipDependencyInstall, [string]$DistDirectory = 'dist')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$ProjectRoot = [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\')
function Resolve-WorkspacePath([string]$Target) {
    $Resolved = [IO.Path]::GetFullPath($(if ([IO.Path]::IsPathRooted($Target)) { $Target } else { Join-Path $ProjectRoot $Target }))
    if (!$Resolved.StartsWith($ProjectRoot + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "Build target is outside the project: $Resolved" }
    return $Resolved
}
function Remove-BuildPath([string]$Target) {
    $Resolved = Resolve-WorkspacePath $Target
    if (Test-Path -LiteralPath $Resolved) { Remove-Item -LiteralPath $Resolved -Recurse -Force }
}
$Python = Resolve-WorkspacePath '.venv\Scripts\python.exe'
$PortableDir = Resolve-WorkspacePath (Join-Path $DistDirectory 'PerfumeStudio')
$OldUserData = Resolve-WorkspacePath (Join-Path $DistDirectory 'PerfumeStudio\user_data')
$Backup = Resolve-WorkspacePath ('.build_user_data_backup_' + [guid]::NewGuid().ToString('N'))
$StageRoot = Resolve-WorkspacePath '.portable_zip_stage'
$StageApp = Resolve-WorkspacePath '.portable_zip_stage\PerfumeStudio'
$ReleaseDir = Resolve-WorkspacePath 'release'
$ZipPath = Resolve-WorkspacePath 'release\PerfumeStudio_Portable.zip'
$Succeeded = $false
if (Test-Path -LiteralPath $OldUserData) { Copy-Item -LiteralPath $OldUserData -Destination $Backup -Recurse -Force }
try {
    if (!(Test-Path -LiteralPath $Python)) {
        & py -3 -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
    }
    if (!$SkipDependencyInstall) {
        & $Python -m pip install -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    }
    foreach ($Target in @('build',$DistDirectory,'PerfumeStudio.spec','.portable_zip_stage')) { Remove-BuildPath $Target }
    $Arguments = @('--noconfirm','--clean','--distpath',$DistDirectory,'--windowed','--onedir','--name','PerfumeStudio',
        '--add-data','data\ingredient_catalogue.sqlite;data',
        '--add-data','data\ingredient_catalogue_report.json;data',
        '--add-data','perfume_studio\ui\assets;perfume_studio/ui/assets','app.py')
    Write-Host 'Building the Windows application...'
    & $Python -m PyInstaller @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
    $ExePath = Join-Path $PortableDir 'PerfumeStudio.exe'
    if (!(Test-Path -LiteralPath $ExePath)) { throw 'The executable was not created.' }
    $TesseractSources = @((Join-Path $ProjectRoot 'Tesseract-OCR'),(Join-Path $ProjectRoot 'Tesseract'),(Join-Path $ProjectRoot 'tesseract'))
    if ($env:ProgramFiles) { $TesseractSources += Join-Path $env:ProgramFiles 'Tesseract-OCR' }
    if (${env:ProgramFiles(x86)}) { $TesseractSources += Join-Path ${env:ProgramFiles(x86)} 'Tesseract-OCR' }
    $Tesseract = $TesseractSources | Where-Object { Test-Path -LiteralPath (Join-Path $_ 'tesseract.exe') } | Select-Object -First 1
    if ($Tesseract) { Copy-Item -LiteralPath $Tesseract -Destination (Join-Path $PortableDir 'Tesseract-OCR') -Recurse -Force }
    else { Write-Host 'No local Tesseract binary found; OCR requires Tesseract on the target PC.' }
    if (Test-Path -LiteralPath $Backup) { Copy-Item -LiteralPath $Backup -Destination $OldUserData -Recurse -Force }
    else { New-Item -ItemType Directory -Path $OldUserData -Force | Out-Null }
    New-Item -ItemType Directory -Path $StageApp -Force | Out-Null
    Get-ChildItem -LiteralPath $PortableDir -Force | Where-Object Name -ne 'user_data' | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $StageApp -Recurse -Force
    }
    New-Item -ItemType Directory -Path (Join-Path $StageApp 'user_data') -Force | Out-Null
    New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null
    Remove-BuildPath $ZipPath
    Write-Host 'Creating the portable ZIP...'
    Compress-Archive -LiteralPath $StageApp -DestinationPath $ZipPath -CompressionLevel Optimal
    $Succeeded = $true
    Write-Host "Executable: $ExePath"
    Write-Host "Portable ZIP: $ZipPath"
}
finally {
    if ((Test-Path -LiteralPath $Backup) -and !(Test-Path -LiteralPath $OldUserData)) {
        New-Item -ItemType Directory -Path $PortableDir -Force | Out-Null
        Copy-Item -LiteralPath $Backup -Destination $OldUserData -Recurse -Force
        Write-Host "Restored local user_data. Recovery copy: $Backup"
    }
    if ($Succeeded) { Remove-BuildPath $Backup }
    Remove-BuildPath $StageRoot
}
