#requires -Version 5.1
param(
    [string] $PythonZip,
    [string] $NsisZip,
    [string] $MakeNsisPath,
    [string] $CscPath = (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'),
    [switch] $Installer,
    [string] $Version = '1.0.0',
    [string] $Repository = $env:GITHUB_REPOSITORY
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Get-VerifiedZip {
    param([string] $LocalPath, [string] $Url, [string] $Sha256)

    if ($LocalPath) {
        $path = (Resolve-Path -LiteralPath $LocalPath).ProviderPath
    } else {
        $path = Join-Path $temp ([IO.Path]::GetFileName(([uri] $Url).AbsolutePath))
        # SourceForge can return an HTML landing page to Windows PowerShell's web client.
        & curl.exe --fail --silent --show-error --location --proto '=https' --max-time 60 --output $path $Url
        if ($LASTEXITCODE -ne 0) { throw "下载失败：$Url（curl 退出码 $LASTEXITCODE）" }
    }
    $actual = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
    if ($actual -ne $Sha256) {
        throw "${path} 的 SHA-256 校验失败：预期 $Sha256，实际 $actual。"
    }
    return $path
}

if ($NsisZip -and $MakeNsisPath) {
    throw '-NsisZip 和 -MakeNsisPath 只能指定一个。'
}
if (-not $Installer -and ($NsisZip -or $MakeNsisPath)) {
    throw '使用 -NsisZip 或 -MakeNsisPath 时须同时指定 -Installer。'
}
if ($Version -notmatch '\A(0|[1-9][0-9]{0,4})(\.(0|[1-9][0-9]{0,4})){2}\z') {
    throw '-Version 应为不含 v 前缀的三段版本号，例如 1.0.0。'
}
foreach ($part in $Version.Split('.')) {
    if ([int] $part -gt 65534) { throw '版本号每段不能超过 65534。' }
}
if ($Repository -and $Repository -cnotmatch '\A(?![A-Za-z0-9-]*--)[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/(?!\.{1,2}\z)[A-Za-z0-9_.-]{1,100}\z') {
    throw '-Repository 应为 GitHub 的 owner/repo，或留空。'
}

$repo = Split-Path -Parent $PSScriptRoot
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$csc = (Resolve-Path -LiteralPath $CscPath).ProviderPath
$sources = @((Join-Path $repo 'desktop\MainForm.cs'), (Join-Path $repo 'desktop\MainWindow.cs'))
$xaml = Join-Path $repo 'desktop\MainWindow.xaml'
$icon = Join-Path $repo 'desktop\App.ico'
$license = Join-Path $repo 'LICENSE'
$manifest = Join-Path $repo 'desktop\OCS-AI-Answerer.manifest'
$script = Join-Path $PSScriptRoot 'OCSAI.nsi'
$appFiles = @('desktop_service.py', 'server.py', 'ocs-answerer.example.json', 'prompts\default-system-prompt.md')
$inputs = $sources + @($xaml, $icon, $license, $manifest) + @($appFiles | ForEach-Object { Join-Path $repo $_ })
if ($Installer) {
    $inputs += $script
}
foreach ($file in $inputs) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "缺少构建文件：$file"
    }
    if ((Get-Item -LiteralPath $file -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "构建文件不能是符号链接：$file"
    }
}
# The desktop generates a private copy of this public wrapper by adding a token header.
$template = Get-Content -LiteralPath (Join-Path $repo 'ocs-answerer.example.json') -Raw -Encoding UTF8
if ($template -match '"(headers?|X-OCS-Token|token|api[_-]?key|protected_key|authorization)"\s*:') {
    throw 'ocs-answerer.example.json 包含请求头或凭据字段，请恢复公开示例。'
}

$temp = Join-Path ([IO.Path]::GetTempPath()) ('ocs-answerer-build-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -Path $temp -ItemType Directory
try {
    $python = Get-VerifiedZip $PythonZip `
        'https://www.python.org/ftp/python/3.14.9/python-3.14.9-embed-amd64.zip' `
        '3c01d7cfc666f746a6f064f60fb2156ab0ec464d3d738ab796371a46a9bb24a2'
    $stage = Join-Path $temp 'stage'
    $runtime = Join-Path $stage 'runtime'
    # Derive the runtime allowlist from the hash-pinned distribution, not the working tree.
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($python)
    try {
        $pythonFiles = @($archive.Entries | Where-Object Name | ForEach-Object { $_.FullName.Replace('/', '\') })
        [IO.Compression.ZipFileExtensions]::ExtractToDirectory($archive, $runtime)
    } finally {
        $archive.Dispose()
    }
    Copy-Item -LiteralPath $license -Destination (Join-Path $stage 'LICENSE')
    $null = New-Item -Path (Join-Path $runtime 'prompts') -ItemType Directory
    foreach ($file in $appFiles) {
        Copy-Item -LiteralPath (Join-Path $repo $file) -Destination (Join-Path $runtime $file)
    }

    $assemblyInfo = Join-Path $temp 'AssemblyInfo.cs'
    $metadata = @"
using System.Reflection;
[assembly: AssemblyTitle("OCS AI Answerer")]
[assembly: AssemblyProduct("OCS AI Answerer")]
[assembly: AssemblyDescription("OCS AI 答题器")]
[assembly: AssemblyVersion("$Version.0")]
[assembly: AssemblyFileVersion("$Version.0")]
[assembly: AssemblyInformationalVersion("$Version")]
[assembly: AssemblyMetadata("Repository", "$Repository")]
"@
    [IO.File]::WriteAllText($assemblyInfo, $metadata)
    $nativeManifest = Join-Path $temp 'app.manifest'
    $xml = [xml]::new()
    $xml.Load($manifest)
    $xml.assembly.assemblyIdentity.version = "$Version.0"
    $xml.Save($nativeManifest)

    $exe = 'OCS-AI-Answerer.exe'
    $gui = Join-Path $stage $exe
    $references = @(
        'System', 'System.Core', 'System.Windows.Forms', 'System.Drawing', 'System.Web.Extensions', 'System.Security',
        'System.Net.Http', 'System.Xml', 'System.Xaml', 'WPF\WindowsBase', 'WPF\PresentationCore', 'WPF\PresentationFramework'
    )
    $cscOptions = @(
        '/nologo', '/noconfig', '/target:winexe', '/platform:x64', '/langversion:5', '/codepage:65001', '/optimize+',
        "/out:$gui", "/win32manifest:$nativeManifest", "/win32icon:$icon", "/resource:$xaml,MainWindow.xaml"
    )
    $cscOptions += @($references | ForEach-Object { '/reference:' + (Join-Path $framework ($_ + '.dll')) })
    & $csc @cscOptions @sources $assemblyInfo
    if ($LASTEXITCODE -ne 0) {
        throw "csc.exe 编译失败，退出码：$LASTEXITCODE。"
    }

    [string[]] $stagedFiles = @($exe, 'LICENSE') + @(($pythonFiles + $appFiles) | ForEach-Object { "runtime\$_" })
    $actualFiles = @(Get-ChildItem -LiteralPath $stage -Recurse -File -Force | ForEach-Object {
        $_.FullName.Substring($stage.Length + 1)
    })
    if (Compare-Object $stagedFiles $actualFiles -CaseSensitive) {
        throw '暂存目录与允许发布的文件清单不符，已停止打包。'
    }
    [Array]::Sort($stagedFiles, [StringComparer]::Ordinal)

    $portable = 'OCS-AI-Answerer-Portable-x64.zip'
    $archive = [IO.Compression.ZipFile]::Open((Join-Path $temp $portable), [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in $stagedFiles) {
            $entryName = $file.Replace('\', '/')
            $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $archive, (Join-Path $stage $file), $entryName, [IO.Compression.CompressionLevel]::Optimal)
        }
    } finally {
        $archive.Dispose()
    }
    $artifacts = @($portable)
    if ($Installer) {
        if ($MakeNsisPath) {
            $makensis = (Resolve-Path -LiteralPath $MakeNsisPath).ProviderPath
        } else {
            $nsis = Get-VerifiedZip $NsisZip `
                'https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/nsis-3.13.zip' `
                'ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8'
            Expand-Archive -LiteralPath $nsis -DestinationPath $temp
            $makensis = Join-Path $temp 'nsis-3.13\makensis.exe'
        }

        # Both directions use the ZIP's exact file list; neither sweeps the directory.
        $installPayload = Join-Path $temp 'install-payload.nsh'
        $removePayload = Join-Path $temp 'remove-payload.nsh'
        $lastDir = $null
        [string[]] $installCommands = foreach ($file in $stagedFiles) {
            $dir = [IO.Path]::GetDirectoryName($file)
            if ($dir -ne $lastDir) {
                if ($dir) { 'SetOutPath "$INSTDIR\{0}"' -f $dir } else { 'SetOutPath "$INSTDIR"' }
                $lastDir = $dir
            }
            'File "${STAGE}\' + $file + '"'
        }
        [IO.File]::WriteAllLines($installPayload, $installCommands, [Text.UTF8Encoding]::new($true))
        [string[]] $deleteCommands = @($stagedFiles | ForEach-Object { 'Delete "$INSTDIR\{0}"' -f $_ })
        [IO.File]::WriteAllLines($removePayload, $deleteCommands, [Text.UTF8Encoding]::new($true))

        $artifact = 'OCS-AI-Answerer-Setup-x64.exe'
        $output = Join-Path $temp $artifact
        $oldNsisDir = $env:NSISDIR
        try {
            # Use the resources shipped alongside this compiler, not another NSIS installation.
            $env:NSISDIR = Split-Path -Parent $makensis
            & $makensis /NOCONFIG /WX /V2 /INPUTCHARSET UTF8 "/DAPP_VERSION=$Version" "/DAPP_ICON=$icon" "/DSTAGE=$stage" `
                "/DINSTALL_PAYLOAD=$installPayload" "/DREMOVE_PAYLOAD=$removePayload" "/DOUTPUT=$output" $script
            if ($LASTEXITCODE -ne 0) {
                throw "makensis.exe 编译失败，退出码：$LASTEXITCODE。"
            }
        } finally {
            $env:NSISDIR = $oldNsisDir
        }
        $artifacts += $artifact
    }

    $dist = Join-Path $repo 'dist'
    $null = New-Item -Path $dist -ItemType Directory -Force
    foreach ($artifact in $artifacts) {
        $destination = Join-Path $dist $artifact
        Move-Item -LiteralPath (Join-Path $temp $artifact) -Destination $destination -Force
        Write-Output $destination
    }
} finally {
    Remove-Item -LiteralPath $temp -Recurse -Force
}
