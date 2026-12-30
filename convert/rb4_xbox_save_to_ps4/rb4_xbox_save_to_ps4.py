"""Convert a revision-25 Xbox RB4 profile using an existing PS4 profile as donor."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

from profile_reader import MAX_FILE_BYTES, load_readers, parse_profile, plain
from readable_export import export_readable, write_json


HERE = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_input(path):
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f'Input exceeds 16 MiB: {path}')
    return path.read_bytes()


def find_xbox_profile(path):
    if path.is_file():
        return path.resolve()
    candidates = sorted(path.glob('**/reconstructed/rb_profile.bin/data'))
    if not candidates and (path / 'rb_profile.bin').is_file():
        candidates = [path / 'rb_profile.bin']
    if len(candidates) != 1:
        raise ValueError(
            f'Expected one reconstructed RB4 profile, found {len(candidates)}. '
            'Pass the specific profile file instead.'
        )
    return candidates[0].resolve()


class Codec:
    def __init__(self, library, work):
        self.library = library
        self.work = work
        self.serial = 0

    def run(self, mode, data, template=None):
        if not self.library or not self.library.is_file():
            raise ValueError('A local LibForge.dll is required; pass --libforge or --rb4pc.')
        powershell = shutil.which('powershell.exe') or shutil.which('pwsh')
        if not powershell:
            raise ValueError('PowerShell is required for the existing LibForge codec.')
        self.serial += 1
        input_path = self.work / f'codec-{self.serial}.input'
        output_path = self.work / f'codec-{self.serial}.output'
        input_path.write_bytes(data)
        command = [
            powershell, '-NoProfile', '-NonInteractive', '-File',
            str(HERE / 'profile_codec.ps1'), '-Mode', mode,
            '-InputPath', str(input_path), '-OutputPath', str(output_path),
            '-LibraryPath', str(self.library),
        ]
        if template is not None:
            template_path = self.work / f'codec-{self.serial}.template'
            template_path.write_bytes(template)
            command += ['-TemplatePath', str(template_path)]
        result = subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding='utf-8', errors='replace', timeout=120,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if result.returncode:
            raise ValueError(f'LibForge adapter failed:\n{result.stdout.strip()}')
        return output_path.read_bytes()


def load_profile(raw, is_ps4, readers, codec):
    if raw[:5] == b'\x7a\x19\x00\x00\x00':
        data = raw
        wrapped = False
    elif raw[:5] == b'\x7a\x00\x00\x00\x00':
        data = codec.run('Read', raw)
        wrapped = True
    else:
        raise ValueError('Input must be a revision-25 RB4 profile, not a sealed console container.')
    # Refuse to misinterpret a donor as the source (or a source as the donor).
    detected_ps4 = data[5:10] == b'\x7a\x1c\x00\x00\x00'
    if detected_ps4 != is_ps4:
        raise ValueError(f'Expected {"PS4" if is_ps4 else "Xbox"} profile; platform layout differs.')
    profile = parse_profile(data, is_ps4, readers)
    end = profile._end
    if wrapped:
        if raw[9+end:10+end] != b'\x7b':
            raise ValueError('Wrapped profile has no closing marker at its logical end.')
        ignored = len(raw) - end - 10
    else:
        ignored = len(data) - end
    return profile, data[:end], ignored


def common_fields(profile):
    result = plain(profile, positions=False)
    result.pop('mSystemOptions', None)
    achievement = result['mAchPersistentData']
    for key in ('mUnknown1', 'mUnknown2', 'mUnknown3'):
        achievement.pop(key, None)
    achievement['IsPlayStation'] = False
    return result


def convert_profile(xbox, xb, donor, ps, readers):
    ach = xbox.mAchPersistentData
    ps_ach = donor.mAchPersistentData
    options = donor.mSystemOptions
    extra = ps[ps_ach.mCampaign._end:ps_ach._end-5]
    if len(extra) != 12 or ach._end-ach.mCampaign._end != 5:
        raise ValueError('Unexpected achievement layout; conversion stopped.')
    candidate = (
        xb[:5] + ps[options._start:options._end] + xb[5:ach._start+1]
        + struct.pack('<i', 6) + xb[ach._start+5:ach.mCampaign._end]
        + extra + xb[ach.mCampaign._end:]
    )
    profile = parse_profile(candidate, True, readers)
    if profile._end != len(candidate):
        raise ValueError('Candidate was not consumed exactly.')
    if common_fields(xbox) != common_fields(profile):
        raise ValueError('Candidate differs in common profile data; no output published.')
    if plain(donor.mSystemOptions, False) != plain(profile.mSystemOptions, False):
        raise ValueError('Donor system options changed.')
    # Check exact source byte preservation, including fields whose meanings are unknown.
    new_ach = profile.mAchPersistentData
    prefix_equal = xb[5:ach._start] == candidate[profile.mSystemOptions._end:new_ach._start]
    ach_equal = xb[ach._start+5:ach.mCampaign._end] == candidate[new_ach._start+5:new_ach.mCampaign._end]
    suffix_equal = xb[ach.mCampaign._end:] == candidate[new_ach.mCampaign._end+12:]
    if not (prefix_equal and ach_equal and suffix_equal):
        raise ValueError('Original byte spans changed; conversion stopped.')
    return profile, candidate


def ensure_game_closed():
    if os.name != 'nt':
        raise ValueError('Automatic installation is supported on Windows only.')
    result = subprocess.run(
        ['tasklist.exe', '/FI', 'IMAGENAME eq RB4.exe', '/FO', 'CSV', '/NH'],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    if result.returncode or b'rb4.exe' in result.stdout.lower():
        raise ValueError('Close RB4.exe before installing; unable to confirm it is stopped.')


def atomic_write(target, data):
    # Staging is on the destination volume so replace is atomic.
    fd, name = tempfile.mkstemp(prefix='.rb4-conversion-', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, target)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def run(args):
    source = find_xbox_profile(args.xbox_save)
    raw = read_input(source)
    template = args.ps4_template
    if template is None and args.rb4pc and not args.inspect_only:
        template = args.rb4pc / 'user/home/1000/savedata/CUSA02084/slot017/rb_profile.bin'
    if not args.inspect_only and template is None:
        raise ValueError('Pass --ps4-template or --rb4pc for a conversion.')
    if template is not None:
        template = template.resolve()
    donor_raw = read_input(template) if template and not args.inspect_only else None
    library = args.libforge or (args.rb4pc / 'forgetool/LibForge.dll' if args.rb4pc else None)
    if library:
        library = library.resolve()
    install = args.install_to.resolve() if args.install_to else None
    if install:
        if args.inspect_only:
            raise ValueError('--install-to cannot be used with --inspect-only.')
        if install == source or not install.is_file():
            raise ValueError('Installation must replace an existing PC save, never the Xbox input.')
        ensure_game_closed()
        install_original = read_input(install)
    else:
        install_original = None
    output = args.output_dir.resolve()
    if output.exists():
        raise ValueError(f'Output directory already exists; choose a new directory: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    readers, schema_hashes = load_readers(args.davesave_source)
    # Everything is staged and verified before a final output or installed save is changed.
    with tempfile.TemporaryDirectory(prefix='.rb4-save-', dir=output.parent) as scratch:
        work = Path(scratch)
        codec = Codec(library, work)
        if install_original is not None:
            load_profile(install_original, True, readers, codec)
        source_ps4 = args.inspect_only and args.platform == 'ps4'
        profile, decoded, ignored = load_profile(raw, source_ps4, readers, codec)
        comparison = None
        comparison_raw = None
        if args.compare_save:
            comparison_raw = read_input(args.compare_save)
            compared, _, _ = load_profile(comparison_raw, True, readers, codec)
            left = common_fields(profile)
            right = common_fields(compared)
            comparison = {key: left[key] == right.get(key) for key in left}
            if not all(comparison.values()):
                changed = ', '.join(key for key, equal in comparison.items() if not equal)
                raise ValueError(f'Compared save differs in: {changed}. No installation performed.')
        report = {
            'mode': 'inspect' if args.inspect_only else 'convert',
            'source_path': str(source), 'source_sha256': digest(raw),
            'source_unused_trailing_bytes': ignored,
            'davesave_source_sha256': digest(args.davesave_source.read_bytes()),
            'schema_source_hashes': schema_hashes,
            'libforge_sha256': digest(library.read_bytes()) if library else None,
            'total_song_plays': profile.mTotalSongPlays,
            'quickplay_song_records': len(profile.mQuickplaySongData),
            'brutal_song_records': len(profile.mBrutalSongData),
            'compared_save_path': str(args.compare_save) if args.compare_save else None,
            'compared_save_sha256': digest(comparison_raw) if comparison_raw else None,
            'compared_common_sections': comparison,
            'in_game_test_performed_by_this_run': False,
            'limitations': [
                'Preserves stored records; does not establish every score is accepted in gameplay.',
                'Does not transfer Xbox online achievements, entitlements, or leaderboard state to PS4 services.',
                'Requires installed content for asset paths and song IDs to display correctly.',
                'Only the supplied revision-25 schema and supported nested revisions are accepted.',
            ],
        }
        deliver = work / 'delivery'
        deliver.mkdir()
        if not args.inspect_only:
            if donor_raw[:5] != b'\x7a\x00\x00\x00\x00':
                raise ValueError('The PS4 donor must be an existing wrapped game profile.')
            donor, donor_decoded, donor_ignored = load_profile(donor_raw, True, readers, codec)
            converted, candidate = convert_profile(profile, decoded, donor, donor_decoded, readers)
            encoded = codec.run('Write', candidate, donor_raw)
            roundtrip, roundtrip_bytes, _ = load_profile(encoded, True, readers, codec)
            if roundtrip_bytes != candidate or common_fields(profile) != common_fields(roundtrip):
                raise ValueError('Encoded candidate failed round-trip verification.')
            (deliver / 'rb_profile.bin').write_bytes(encoded)
            backup = deliver / 'backup'
            backup.mkdir()
            (backup / 'ps4-template.bin').write_bytes(donor_raw)
            if install:
                (backup / 'pre-install-rb_profile.bin').write_bytes(install_original)
            report.update({
                'template_path': str(template), 'template_sha256': digest(donor_raw),
                'template_unused_trailing_bytes': donor_ignored,
                'output_sha256': digest(encoded), 'output_bytes': len(encoded),
                'all_common_fields_equal': True, 'original_byte_spans_preserved': True,
                'codec_roundtrip_equal': True,
                'preserved_common_sections': sorted(common_fields(profile)),
                'ps4_system_options_bytes': converted.mSystemOptions._end-converted.mSystemOptions._start,
                'ps4_achievement_bytes_added': 12,
            })
        report['readable_summary'] = export_readable(profile, deliver / 'readable-data', compared=comparison is not None)
        if read_input(source) != raw or (donor_raw is not None and read_input(template) != donor_raw):
            raise ValueError('An input changed during conversion; output was not published.')
        write_json(deliver / 'validation.json', report)
        (deliver / 'README.md').write_text(
            '# Rock Band 4 save export\n\n'
            + ('Conversion and round-trip validation passed. `rb_profile.bin` is the converted PS4 save.\n\n'
               if not args.inspect_only else 'Read-only inspection completed.\n\n')
            + '[Characters, band, and stats](readable-data/README.md) · [Validation](validation.json)\n\n'
            + 'The Xbox source is unchanged. Original donor/installation backups, when applicable, are in `backup/`.\n'
            + 'To restore: close the game, then copy the appropriate backup over the installed profile.\n'
            + 'This run did not launch the game or play audio.\n', encoding='utf-8'
        )
        # mkdir is exclusive even if another process creates output after preflight.
        output.mkdir()
        try:
            for path in deliver.iterdir():
                shutil.move(str(path), str(output / path.name))
        except Exception:
            # Preserve partially delivered diagnostics rather than deleting user-visible files.
            raise ValueError(f'Output publication failed; inspect {output} before retrying.')
        if install:
            ensure_game_closed()
            if read_input(install) != install_original:
                raise ValueError('Target changed during conversion; output is ready but installation was skipped.')
            atomic_write(install, encoded)
            try:
                if read_input(install) != encoded:
                    raise ValueError('Installed file differs from the verified candidate')
            except Exception:
                atomic_write(install, install_original)
                raise
            report['installed_path'] = str(install)
            report['installed_sha256_verified'] = True
            write_json(output / 'validation.json', report)
    return output


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument('xbox_save', type=Path, help='Profile file or Xbox export directory')
    result.add_argument('--davesave-source', type=Path, required=True, help='Local davesave source ZIP (not davesave-web)')
    result.add_argument('--ps4-template', type=Path, help='Existing PS4/RB4PC rb_profile.bin to retain system options')
    result.add_argument('--rb4pc', type=Path, help='RB4PC folder; locates LibForge and default user 1000 / slot017 donor')
    result.add_argument('--libforge', type=Path, help='Path to an existing LibForge.dll with stream codecs')
    result.add_argument('--output-dir', type=Path, required=True, help='New, nonexistent output directory')
    result.add_argument('--install-to', type=Path, help='Explicit existing PC profile to back up and replace after validation')
    result.add_argument('--inspect-only', action='store_true', help='Export readable data without conversion')
    result.add_argument('--platform', choices=('xbox', 'ps4'), default='xbox', help='Input platform for --inspect-only')
    result.add_argument('--compare-save', type=Path, help='Require all common fields to match this PS4 save')
    return result


def main():
    args = parser().parse_args()
    try:
        output = run(args)
    except (OSError, ValueError, KeyError, IndexError, TypeError, SyntaxError,
            zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print(f'Conversion stopped: {error}', file=sys.stderr)
        return 1
    print(f'Completed: {output}')
    print('Characters and band: ' + str(output / 'readable-data/README.md'))
    if not args.inspect_only:
        print('Validated output: ' + str(output / 'rb_profile.bin'))
    if args.install_to:
        print('Installed and verified: ' + str(args.install_to.resolve()))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
