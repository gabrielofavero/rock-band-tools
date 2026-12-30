param(
    [Parameter(Mandatory = $true)][string]$ForgeDirectory,
    [Parameter(Mandatory = $true)][string]$SongsDirectory,
    [Parameter(Mandatory = $true)][string]$OutputDirectory,
    [string]$Origin
)

$ErrorActionPreference = 'Stop'

# Use the same LibForge methods as con2folder, with a local songs directory as input.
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
$destination = Join-Path $OutputDirectory $identifier
[LibForge.Util.PkgCreator]::DLCSongsToFolder($songs, $contentId, $description, $false, $destination)
