param(
    [Parameter(Mandatory)][ValidateSet('Read', 'Write')][string]$Mode,
    [Parameter(Mandatory)][string]$InputPath,
    [Parameter(Mandatory)][string]$OutputPath,
    [Parameter(Mandatory)][string]$LibraryPath,
    [string]$TemplatePath
)

# Use the user's existing LibForge codec; no codec implementation is bundled.
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $OutputPath) { throw 'Output already exists.' }
$assembly = [Reflection.Assembly]::LoadFrom($LibraryPath)
$inputBytes = [IO.File]::ReadAllBytes($InputPath)
$flags = [Reflection.BindingFlags]'Public,NonPublic,Instance'
$stream = $null
$adapter = $null
$buffer = $null
try {
    if ($Mode -eq 'Read') {
        if ($inputBytes.Length -lt 11 -or $inputBytes[0] -ne 0x7a -or
            [BitConverter]::ToInt32($inputBytes, 1) -ne 0) {
            throw 'Input is not a wrapped Harmonix RevisionStream.'
        }
        # The caller checks the outer closing marker at the parsed logical end.
        # Existing game files can contain unused bytes beyond that marker.
        $innerBytes = [byte[]]::new($inputBytes.Length - 5)
        [Buffer]::BlockCopy($inputBytes, 5, $innerBytes, 0, $innerBytes.Length)
        $stream = [IO.MemoryStream]::new($innerBytes, $false)
        $xorByte = if ([BitConverter]::ToInt32($innerBytes, 0) -lt 0) { [byte]255 } else { [byte]0 }
        $readerType = $assembly.GetType('LibForge.Util.EncryptedReadStream', $true)
        $adapter = $readerType.GetConstructors($flags)[0].Invoke([object[]]@($stream, $xorByte))
        $buffer = [IO.MemoryStream]::new()
        $adapter.CopyTo($buffer)
        [IO.File]::WriteAllBytes($OutputPath, $buffer.ToArray())
    } else {
        if (-not $TemplatePath) { throw 'A wrapped PS4 template is required.' }
        $template = [IO.File]::ReadAllBytes($TemplatePath)
        if ($template.Length -lt 11 -or $template[0] -ne 0x7a -or
            [BitConverter]::ToInt32($template, 1) -ne 0) {
            throw 'Template is not a wrapped Harmonix RevisionStream.'
        }
        $seed = [BitConverter]::ToInt32($template, 5)
        $xorByte = if ($seed -lt 0) { [byte]255 } else { [byte]0 }
        $stream = [IO.MemoryStream]::new()
        $writerType = $assembly.GetType('LibForge.Util.EncryptedWriteStream', $true)
        $adapter = $writerType.GetConstructors($flags)[0].Invoke([object[]]@($stream, $seed, $xorByte))
        $adapter.Write($inputBytes, 0, $inputBytes.Length)
        $encoded = $stream.ToArray()
        $output = [byte[]]::new($encoded.Length + 6)
        $output[0] = 0x7a
        [Buffer]::BlockCopy($encoded, 0, $output, 5, $encoded.Length)
        $output[-1] = 0x7b
        [IO.File]::WriteAllBytes($OutputPath, $output)
    }
} finally {
    if ($adapter) { $adapter.Dispose() }
    if ($stream) { $stream.Dispose() }
    if ($buffer) { $buffer.Dispose() }
}
