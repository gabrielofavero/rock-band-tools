param(
    [Parameter(Mandatory = $true)][string]$ForgeDirectory,
    [Parameter(Mandatory = $true)][string]$SongsDirectory,
    [Parameter(Mandatory = $true)][string]$OutputDirectory,
    [string]$Origin,
    [ValidateSet('folder', 'pkg')][string]$Format = 'folder',
    [int]$ExpectedSongs
)

$ErrorActionPreference = 'Stop'

# Use LibForge with the extracted songs directory as input.
[void][Reflection.Assembly]::LoadFrom((Join-Path $ForgeDirectory 'GameArchives.dll'))
[void][Reflection.Assembly]::LoadFrom((Join-Path $ForgeDirectory 'LibForge.dll'))
$root = [GameArchives.Util]::LocalDir($SongsDirectory)
$songs = [LibForge.Util.PkgCreator]::ConvertDLCPackage($root, $true, [Action[string]]{
    param($Message)
    [Console]::WriteLine($Message)
})
if ($songs.Count -eq 0) {
    throw 'LibForge could not convert any songs from the extracted directory.'
}
if ($ExpectedSongs -and $songs.Count -ne $ExpectedSongs) {
    throw "LibForge converted $($songs.Count) of $ExpectedSongs songs from the extracted directory."
}

$songData = [System.Collections.Generic.List[LibForge.SongData.SongData]]::new()
foreach ($song in $songs) {
    if ($Origin) {
        $song.SongData.GameOrigin = $Origin
    }
    $songData.Add($song.SongData)
}
$identifier = [LibForge.Util.PkgCreator]::GenId($songData)
$description = [LibForge.Util.PkgCreator]::GenDesc($songData)
$contentId = "UP8802-CUSA02084_00-$identifier"
if ($Format -eq 'pkg') {
    $destination = Join-Path $OutputDirectory "$contentId.pkg"
    [LibForge.Util.PkgCreator]::BuildPkg($songs, $contentId, $description, $false, $destination, [Action[string]]{
        param($Message)
        [Console]::WriteLine($Message)
    })
} else {
    $destination = Join-Path $OutputDirectory $identifier
    [LibForge.Util.PkgCreator]::DLCSongsToFolder($songs, $contentId, $description, $false, $destination)
}
