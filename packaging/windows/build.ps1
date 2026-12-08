<#
.SYNOPSIS
    Build the Windows app: the PyInstaller folder, a portable zip and, when Inno Setup 6 is
    installed, the installer.

.DESCRIPTION
    Runs from any directory on 64-bit Windows with Python 3.9 or later on PATH:

        powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1

    Output in dist\:
        SLAI Panel\                              the app (SLAI Panel.exe, scpanel.exe)
        SLAI-Panel-<version>-windows-x64.zip     portable copy of that folder
        SLAI-Panel-Setup-<version>-x64.exe       installer (needs Inno Setup 6.3 or later)

    Saved as UTF-8 with a byte-order mark so that Windows PowerShell 5.1 reads the Chinese
    messages correctly.
#>
[CmdletBinding()]
param(
    # The Python that runs PyInstaller; its runtime is what the app bundles.
    [string]$Python = 'python',
    # Build only the folder and the zip.
    [switch]$NoInstaller
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# Pinned build tools. packaging/linux/build.sh uses the same PyInstaller version.
$PyInstallerVersion = '6.22.3'
# Simplified Chinese installer messages from the Inno Setup sources (tag is-6_4_3, pinned by
# commit). The expected value is git's blob hash of the file, so it can be compared with the
# repository listing without trusting the download itself.
$IslUrl = 'https://raw.githubusercontent.com/jrsoftware/issrc/9254dce05d45fd804f64bc802d6353cd9d44755c/Files/Languages/Unofficial/ChineseSimplified.isl'
$IslGitBlob = '1ef03921ffaa270394efd5047611e4c3db41e407'

$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Dist = Join-Path $Root 'dist'
$Work = Join-Path $Root 'build\windows'
$AppDir = Join-Path $Dist 'SLAI Panel'

try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

function Invoke-Native {
    # Run a program and stop on a non-zero exit code. Its stderr is not taken as a failure
    # (PyInstaller logs there), which Windows PowerShell 5.1 would otherwise do under 'Stop'.
    param([string]$Exe, [string[]]$Arguments)
    $saved = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments
    } finally {
        $ErrorActionPreference = $saved
    }
    if ($LASTEXITCODE -ne 0) {
        throw "${Exe} 运行失败（退出码 ${LASTEXITCODE}）"
    }
}

function Get-AppVersion {
    $init = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $Root 'scpanel\__init__.py')
    if ($init -match '(?m)^__version__\s*=\s*["'']([^"'']+)["'']') {
        return $Matches[1]
    }
    throw '在 scpanel\__init__.py 里找不到 __version__'
}

function Get-NumericVersion {
    # Windows version resources take four numbers. Only the leading release segment counts, so
    # a pre-release never gets a higher file version than its final release: "0.3.0rc1",
    # "0.3.0.dev2" and "0.3.0+local" all give 0.3.0.0, and "1.2" gives 1.2.0.0. version_tuple
    # in slai-panel.spec must give the same numbers (tests/test_linux_desktop.py compares them).
    param([string]$Version)
    $release = [regex]::Match($Version, '^\d+(\.\d+)*').Value
    $nums = @(($release -split '\.') | Where-Object { $_ -ne '' } |
        Select-Object -First 4 | ForEach-Object { [int]$_ })
    while ($nums.Count -lt 4) { $nums += 0 }
    return ($nums -join '.')
}

function Find-Iscc {
    $cmd = Get-Command 'iscc.exe' -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Path }
    $bases = @(${env:ProgramFiles(x86)}, $env:ProgramFiles)
    if ($env:LOCALAPPDATA) { $bases += (Join-Path $env:LOCALAPPDATA 'Programs') }
    foreach ($base in $bases) {
        if (-not $base) { continue }
        $candidate = Join-Path $base 'Inno Setup 6\ISCC.exe'
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return $null
}

function Get-GitBlobHash {
    param([byte[]]$Bytes)
    $header = [Text.Encoding]::ASCII.GetBytes("blob $($Bytes.Length)`0")
    $sha1 = [Security.Cryptography.SHA1]::Create()
    try {
        [void]$sha1.TransformBlock($header, 0, $header.Length, $null, 0)
        [void]$sha1.TransformFinalBlock($Bytes, 0, $Bytes.Length)
        return (-join ($sha1.Hash | ForEach-Object { $_.ToString('x2') }))
    } finally {
        $sha1.Dispose()
    }
}

function Get-ChineseIsl {
    # Returns the path of the downloaded translation, or $null to build without it (the
    # .iss also uses a ChineseSimplified.isl that ships with the compiler, if there is one).
    param([string]$Iscc)
    $bundled = Join-Path (Split-Path -Parent $Iscc) 'Languages\ChineseSimplified.isl'
    if (Test-Path -LiteralPath $bundled) { return $null }
    $dest = Join-Path $Work 'ChineseSimplified.isl'
    try {
        [Net.ServicePointManager]::SecurityProtocol =
            [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $IslUrl -OutFile $dest -UseBasicParsing -TimeoutSec 60
        $hash = Get-GitBlobHash ([IO.File]::ReadAllBytes($dest))
        if ($hash -ne $IslGitBlob) { throw "文件校验不符（${hash}）" }
        return $dest
    } catch {
        Write-Warning "简体中文安装界面下载失败，安装包只带英文界面：$($_.Exception.Message)"
        Remove-Item -LiteralPath $dest -Force -ErrorAction SilentlyContinue
        return $null
    }
}

Push-Location $Root
try {
    $Version = Get-AppVersion
    $NumericVersion = Get-NumericVersion $Version
    Write-Host "SLAI 算力面板 ${Version}：开始构建 Windows 版"
    New-Item -ItemType Directory -Force -Path $Work | Out-Null

    Invoke-Native $Python @('--version')
    Invoke-Native $Python @('-m', 'pip', 'install', '--disable-pip-version-check',
        "pyinstaller==$PyInstallerVersion")

    if (Test-Path -LiteralPath $AppDir) { Remove-Item -LiteralPath $AppDir -Recurse -Force }
    Invoke-Native $Python @('-m', 'PyInstaller', '--noconfirm', '--clean',
        '--distpath', $Dist, '--workpath', (Join-Path $Work 'pyinstaller'),
        (Join-Path $PSScriptRoot 'slai-panel.spec'))
    foreach ($exe in @('SLAI Panel.exe', 'scpanel.exe')) {
        if (-not (Test-Path -LiteralPath (Join-Path $AppDir $exe))) {
            throw "PyInstaller 没有生成 ${exe}"
        }
    }
    Invoke-Native (Join-Path $AppDir 'scpanel.exe') @('version')

    $Zip = Join-Path $Dist "SLAI-Panel-$Version-windows-x64.zip"
    if (Test-Path -LiteralPath $Zip) { Remove-Item -LiteralPath $Zip -Force }
    foreach ($asm in @('System.IO.Compression', 'System.IO.Compression.FileSystem',
            'System.IO.Compression.ZipFile')) {
        try { Add-Type -AssemblyName $asm } catch { }
    }
    # The archive keeps the top-level "SLAI Panel" folder, so it unpacks into one directory.
    [IO.Compression.ZipFile]::CreateFromDirectory($AppDir, $Zip,
        [IO.Compression.CompressionLevel]::Optimal, $true)

    $Setup = $null
    $Iscc = $null
    if (-not $NoInstaller) { $Iscc = Find-Iscc }
    if ($Iscc) {
        $isl = Get-ChineseIsl $Iscc
        $isccArgs = @("/DAppVersion=$Version", "/DAppNumericVersion=$NumericVersion",
            "/DBuildDir=$AppDir", "/DOutputDir=$Dist")
        if ($isl) { $isccArgs += "/DChineseIsl=$isl" }
        $isccArgs += (Join-Path $PSScriptRoot 'slai-panel.iss')
        Invoke-Native $Iscc $isccArgs
        $Setup = Join-Path $Dist "SLAI-Panel-Setup-$Version-x64.exe"
        if (-not (Test-Path -LiteralPath $Setup)) { throw "Inno Setup 没有生成 ${Setup}" }
    } elseif (-not $NoInstaller) {
        Write-Warning '没有找到 Inno Setup 6（iscc.exe），只生成便携 zip。装好 Inno Setup 6.3 或更高版本后重新运行即可生成安装包。'
    }

    Write-Host ''
    Write-Host '构建完成：'
    Write-Host "  应用目录  $AppDir"
    Write-Host "  便携 zip  $Zip"
    if ($Setup) { Write-Host "  安装包    $Setup" }
} finally {
    Pop-Location
}
