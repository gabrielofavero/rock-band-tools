param(
    [ValidateSet('Install', 'Uninstall')]
    [string]$Action = 'Install',
    [string]$BuildDirectory = (Join-Path $PSScriptRoot '..\.explorer-build')
)

$ErrorActionPreference = 'Stop'
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not [Environment]::Is64BitProcess -or
    -not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script in an elevated 64-bit PowerShell session.'
}

if (-not ('RockBandTools.ConPropertySystem' -as [type])) {
    Add-Type -Namespace RockBandTools -Name ConPropertySystem -MemberDefinition @'
    [System.Runtime.InteropServices.DllImport("propsys.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    public static extern int PSRegisterPropertySchema(string path);
    [System.Runtime.InteropServices.DllImport("propsys.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    public static extern int PSUnregisterPropertySchema(string path);
    [System.Runtime.InteropServices.DllImport("shell32.dll")]
    public static extern void SHChangeNotify(int eventId, uint flags, System.IntPtr item1, System.IntPtr item2);
'@
}

$handlerId = '{2309B460-755F-4FFE-BAEF-A8407C3CFAF2}'
$classKey = "HKLM:\SOFTWARE\Classes\CLSID\$handlerId"
$serverKey = "$classKey\InProcServer32"
$handlerRoot = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\PropertySystem\PropertyHandlers'
$extensions = '.rb3con', '.con'
$destination = Join-Path $env:ProgramFiles 'Rock Band Tools\CON Metadata'
$schema = Join-Path $destination 'RockBandCON.propdesc'
$dll = Join-Path $destination 'ConMetadataExplorer.dll'

function Get-DefaultValue([string]$Path) {
    if (Test-Path -LiteralPath $Path) {
        (Get-Item -LiteralPath $Path).GetValue('')
    }
}

if ($Action -eq 'Install') {
    $builtSchema = Join-Path $BuildDirectory 'RockBandCON.propdesc'
    $builtDll = Join-Path $BuildDirectory 'Release\ConMetadataExplorer.dll'
    foreach ($file in @($builtSchema, $builtDll)) {
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
            throw "Build the Release configuration first. Missing $file"
        }
    }
    $server = Get-DefaultValue $serverKey
    if ($server -and $server -ne $dll) {
        throw "The CON Metadata class already points to $server."
    }
    foreach ($extension in $extensions) {
        $existing = Get-DefaultValue "$handlerRoot\$extension"
        if ($existing -and $existing -ne $handlerId) {
            throw "Windows already has a property handler for $extension. Its registration was preserved."
        }
    }
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    foreach ($pair in @(@($builtDll, $dll), @($builtSchema, $schema))) {
        $source, $target = $pair
        if (-not (Test-Path -LiteralPath $target) -or
            (Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath $target).Hash) {
            Copy-Item -LiteralPath $source -Destination $target -Force
        }
    }
    [Runtime.InteropServices.Marshal]::ThrowExceptionForHR(
        [RockBandTools.ConPropertySystem]::PSRegisterPropertySchema($schema)
    )
    if (-not (Test-Path -LiteralPath $classKey)) {
        New-Item -Path $classKey | Out-Null
    }
    New-ItemProperty -LiteralPath $classKey -Name DisableProcessIsolation -Value 1 -PropertyType DWord -Force | Out-Null
    if (-not (Test-Path -LiteralPath $serverKey)) {
        New-Item -Path $serverKey | Out-Null
    }
    Set-Item -LiteralPath $serverKey -Value $dll
    New-ItemProperty -LiteralPath $serverKey -Name ThreadingModel -Value Apartment -PropertyType String -Force | Out-Null
    foreach ($extension in $extensions) {
        $key = "$handlerRoot\$extension"
        if (-not (Test-Path -LiteralPath $key)) {
            New-Item -Path $key | Out-Null
        }
        Set-Item -LiteralPath $key -Value $handlerId
    }
    Write-Output 'CON metadata columns registered for .con and .rb3con.'
} else {
    foreach ($extension in $extensions) {
        $key = "$handlerRoot\$extension"
        if ((Get-DefaultValue $key) -eq $handlerId) {
            Remove-ItemProperty -LiteralPath $key -Name '(default)'
        }
    }
    if ((Get-DefaultValue $serverKey) -eq $dll) {
        Remove-Item -LiteralPath $serverKey
        Remove-Item -LiteralPath $classKey
    }
    if (Test-Path -LiteralPath $schema) {
        [Runtime.InteropServices.Marshal]::ThrowExceptionForHR(
            [RockBandTools.ConPropertySystem]::PSUnregisterPropertySchema($schema)
        )
        Remove-Item -LiteralPath $schema
    }
    if (Test-Path -LiteralPath $dll) {
        try {
            Remove-Item -LiteralPath $dll
        } catch {
            Write-Warning 'The handler DLL is still in use. Sign out and back in, then rerun Uninstall to remove it.'
        }
    }
    Write-Output 'CON metadata columns unregistered.'
}
[RockBandTools.ConPropertySystem]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero)
