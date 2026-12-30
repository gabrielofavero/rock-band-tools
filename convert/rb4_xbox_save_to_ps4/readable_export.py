"""Export character trees and band data without guessing unknown field meanings."""

import json
import re
import struct

from profile_reader import plain


TYPE_NAMES = {
    0: 'int', 1: 'float', 2: 'variable', 5: 'symbol', 6: 'empty',
    7: 'ifdef', 8: 'else', 9: 'endif', 16: 'array', 17: 'command',
    18: 'string', 19: 'macro', 21: 'color', 32: 'define', 33: 'include',
    34: 'merge', 35: 'ifndef', 36: 'autorun', 37: 'undef',
}


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')


def typed_node(node):
    kind, value = node
    result = {'type': TYPE_NAMES[kind], 'type_id': kind}
    if kind in (0, 1):
        result['raw_little_endian_hex'] = value
        number = struct.unpack('<i' if kind == 0 else '<f', bytes.fromhex(value))[0]
        # Preserve unusual float bit patterns without nonstandard JSON NaN/Inf.
        result['value'] = number if kind == 0 or abs(number) <= 3.4028235e38 else str(number)
        if kind == 1 and number != number:
            result['value'] = 'NaN'
    elif kind == 32:
        result['name'] = value[0]
        result['children'] = [typed_node(child) for child in value[1]]
    elif isinstance(value, (list, tuple)):
        result['children'] = [typed_node(child) for child in value]
    else:
        result['value'] = value
    return result


def text_node(node, depth=0):
    kind, value = node
    if kind in (0, 1):
        return str(typed_node(node)['value'])
    if isinstance(value, (list, tuple)) and kind != 32:
        nested = any(isinstance(child[1], (list, tuple)) for child in value)
        if not nested:
            return '(' + ' '.join(text_node(child, depth+1) for child in value) + ')'
        pad = '  ' * (depth+1)
        return '(\n' + '\n'.join(pad+text_node(child, depth+1) for child in value) + '\n' + '  '*depth + ')'
    return json.dumps(value, ensure_ascii=False)


def assets_from_tree(tree):
    found = []

    def walk(nodes, address):
        for i, node in enumerate(nodes):
            kind, value = node
            current = address + [i]
            if kind in (16, 17, 19, 21):
                if value and value[0][0] in (5, 18) and str(value[0][1]).endswith('.char'):
                    found.append({
                        'tree_address': current,
                        'asset_path': value[0][1],
                        'slot_data': [typed_node(child) for child in value],
                    })
                walk(value, current)
            elif kind == 32:
                walk(value[1], current)
    walk(tree, [])
    return found


def category(asset_path):
    parts = asset_path.split('/')
    if len(parts) > 3 and parts[1] == 'musician':
        return parts[3]
    if len(parts) > 2 and parts[1] == 'instrument':
        return parts[2]
    return 'other'


def export_readable(profile, directory, *, compared=False):
    directory.mkdir()
    chars = plain(profile.mCharacters, positions=False)
    bands = plain(profile.mCampaignBands, positions=False)
    character_info = []
    char_dir = directory / 'characters'
    char_dir.mkdir()
    for key, tree in chars['mCharacters'].items():
        name = tree[1][1] if len(tree) > 1 and tree[1][0] in (5, 18) else f'Character {key}'
        slug = re.sub(r'[^A-Za-z0-9_-]+', '_', name).strip('_') or 'character'
        filename = f'{int(key)+1:02d}_{slug}'
        assets = assets_from_tree(tree)
        export = {
            'name': name, 'saved_index': int(key),
            'appearance_assets': assets,
            'full_typed_tree': [typed_node(node) for node in tree],
            'note': 'Asset paths and values are preserved. Numeric selectors/flags are not assigned unverified meanings.',
        }
        write_json(char_dir / f'{filename}.json', export)
        (char_dir / f'{filename}.txt').write_text(
            f'; Saved character: {name}\n; Human-readable tree; use JSON for exact node types and float bits.\n'
            + '\n'.join(text_node(node) for node in tree) + '\n', encoding='utf-8'
        )
        character_info.append({'name': name, 'file': f'characters/{filename}.json', 'assets': assets})

    write_json(directory / 'characters.raw.json', chars)
    write_json(directory / 'bands.json', bands)
    write_json(directory / 'song-stats.json', {
        'instrument_order': ['Guitar', 'Bass', 'Drums', 'Pro Drums', 'Vocals', 'Harmonies', 'Band'],
        'difficulty_order': ['Easy', 'Medium', 'Hard', 'Expert'],
        'array_keys': 'Tuple keys are (instrument_index, difficulty_index). Brutal uses its own dictionary.',
        'total_song_plays': profile.mTotalSongPlays,
        'quickplay': plain(profile.mQuickplaySongData, positions=False),
        'brutal': plain(profile.mBrutalSongData, positions=False),
        'ratings': plain(profile.mSongRatings, positions=False),
    })
    lines = [
        '# Your Rock Band 4 characters and band', '',
        'All parsed character and band fields match the compared PS4 save.' if compared else
        'Exported from the source profile. The converter validates that these fields survive conversion.', '',
        f"Saved character selection: **{chars['mSavedCharName']}**. Prefab flag: `{chars['mSavedCharIsPrefab']}`.", '',
        '## Saved characters', '',
        '| Character | Top asset | Bottom asset | Hair/hat asset | Full data |',
        '| --- | --- | --- | --- | --- |',
    ]
    for character in character_info:
        mapped = {category(asset['asset_path']): asset['asset_path'] for asset in character['assets']}
        names = [mapped.get(key, '').split('/')[-1].removesuffix('.char') or '—' for key in ('top', 'bottom', 'hair')]
        lines.append(f"| {character['name']} | {' | '.join(names)} | [JSON]({character['file']}) |")
    lines += [
        '', 'Labels above are internal asset filenames, not localized wardrobe names.',
        'Each character JSON includes the complete typed tree, equipment, appearance asset paths,',
        'numeric selectors, color values, and original float bit patterns. The adjacent `.txt` files',
        'show readable nested trees. Unknown flags remain unlabeled; asset paths refer to game files,',
        'rather than embedded character meshes or textures.', '', '## Band data', '',
    ]
    summaries = []
    for band in bands.values():
        cities = band['mCityProgress']
        fans = sum(city['mFansEarned'] for city in cities.values())
        earnings = sum(city['mMoneyEarned'] for city in cities.values())
        cash = earnings-band['mCashSpent']
        summaries.append({'name': band['mBandName'], 'fans': fans, 'cash': cash})
        lines += [
            f"### {band['mBandName']}", '',
            f"- Fans: **{fans:,}**.",
            f"- Available cash: **${cash:,}** (city earnings ${earnings:,} minus ${band['mCashSpent']:,} spent).",
            f"- Home city: `{band['mHomeCity']}`.",
            f"- Last city: `{band['mLastCityVisited']}`.",
            f"- Completed tours: **{len(band['mCompletedTours'])}**.",
            f"- Cities with saved progress: **{len(cities)}**.",
            f"- Behind the Music best fame: **{band['mBTMData']['mBestScore']['mFame']:,}**.", '',
            'Saved session-musician assignments (slot roles have not been verified):', '',
            '| Saved slot | Character | Prefab |', '| --- | --- | --- |',
        ]
        for musician in band['mSessionMusicians'].values():
            lines.append(f"| {musician['mSlot']} | {musician['mName']} | {musician['mIsPrefab']} |")
        lines += ['', 'City and gig progress:', '',
                  '| City key | Fans | Cash earned | Gig records |', '| --- | ---: | ---: | ---: |']
        for key, city in cities.items():
            lines.append(f"| `{key}` | {city['mFansEarned']:,} | {city['mMoneyEarned']:,} | {len(city['mGigProgress'])} |")
        lines += ['', 'Complete city/gig stars, tour totals, band identifiers, played-song IDs,',
                  'older band song records, and Rockudrama progress are in [bands.json](bands.json).', '']
    lines += [
        '## Song stats', '',
        f"- Total song plays: **{profile.mTotalSongPlays:,}**.",
        f'- Quickplay song records: **{len(profile.mQuickplaySongData):,}**.',
        f'- Brutal song records: **{len(profile.mBrutalSongData):,}**.', '',
        '[song-stats.json](song-stats.json) includes all parsed scores, stars, accuracy, FC flags,',
        'last-played fields, and existing companion check records. A song ID is not a song title;',
        'missing installed content or title metadata does not mean the stored record was discarded.', '',
        '## What the validation means', '',
        'Matching parsed data confirms preservation through the checked conversion/save write.',
        'It does not establish Xbox-to-PS4 online achievement, Rivals, entitlement, or leaderboard',
        'compatibility, or prove that every individual score is accepted during gameplay.', '',
    ]
    (directory / 'README.md').write_text('\n'.join(lines), encoding='utf-8')
    return {'character_names': [c['name'] for c in character_info], 'bands': summaries}
