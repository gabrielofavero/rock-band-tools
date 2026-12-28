"""Read the song index, manifest, and payloads from Stage Tour's Windows archive."""

import json
import re
import struct
from dataclasses import dataclass
from hashlib import md5, pbkdf2_hmac, sha256
from pathlib import Path
from typing import BinaryIO

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

from .unity import read_text_assets

_HEADER = struct.Struct("<4sI16s16sI")
_SONG_RECORD = struct.Struct("<16s16sQI16sQI")
_SUPPORTED_VERSION = 0x018E488D
_SONG_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_&+\-]*")


@dataclass(frozen=True)
class Payload:
    seed: bytes
    offset: int
    size: int


@dataclass(frozen=True)
class Song:
    id: str
    resource_hash: bytes
    chart: Payload
    audio: Payload
    metadata: dict

    @property
    def title(self) -> str:
        return self.metadata["Song"]["Name"]

    @property
    def artist(self) -> str:
        return self.metadata["Song"]["Artist"]


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Truncated Stage Tour archive")
    return data


def _read_song_id(stream: BinaryIO) -> str:
    # BinaryReader prefixes the UTF-8 string with a 7-bit encoded length.
    length = 0
    for shift in range(0, 35, 7):
        byte = _read_exact(stream, 1)[0]
        length |= (byte & 0x7F) << shift
        if byte < 128:
            break
    if not 1 <= length <= 255 or byte >= 128:
        raise ValueError("Invalid song identifier length")
    song_id = _read_exact(stream, length).decode("ascii")
    if not _SONG_ID.fullmatch(song_id):
        raise ValueError(f"Invalid song identifier {song_id!r}")
    return song_id


def _read_rdata(loader_path: Path) -> bytes:
    with loader_path.open("rb") as file:
        dos_header = _read_exact(file, 64)
        pe_offset = struct.unpack_from("<I", dos_header, 60)[0]
        file.seek(pe_offset)
        pe_header = _read_exact(file, 24)
        if dos_header[:2] != b"MZ" or pe_header[:4] != b"PE\0\0":
            raise ValueError("Invalid AssetLoading.dll PE header")
        _, count = struct.unpack_from("<HH", pe_header, 4)
        optional_size = struct.unpack_from("<H", pe_header, 20)[0]
        file.seek(optional_size, 1)
        for _ in range(count):
            section = _read_exact(file, 40)
            if section[:8].rstrip(b"\0") == b".rdata":
                raw_size, raw_offset = struct.unpack_from("<II", section, 16)
                if raw_size < 0xF0:
                    break
                file.seek(raw_offset)
                return _read_exact(file, 0xF0)
    raise ValueError("The installed asset loader has no expected .rdata section")


class Archive:
    def __init__(self, game_dir: Path):
        self.game_data = game_dir / "ProjectRebirth_Data"
        self.path = self.game_data / "StreamingAssets" / "songs.pac"
        if not self.path.is_file():
            raise ValueError(f"Stage Tour archive was not found at {self.path}")
        self.resources = self.game_data / "resources.assets"
        loader_path = self.game_data / "Plugins" / "x86_64" / "AssetLoading.dll"
        archive_size = self.path.stat().st_size
        with self.path.open("rb") as file:
            header = _read_exact(file, _HEADER.size)
            magic, version, resource_hash, seed, manifest_size = _HEADER.unpack(header)
            if magic != b"STpc" or version != _SUPPORTED_VERSION:
                raise ValueError(f"Unsupported Stage Tour archive header {magic!r}, version {version:#x}")
            if not 0 < manifest_size <= archive_size - _HEADER.size or manifest_size % AES.block_size:
                raise ValueError("Invalid encrypted manifest size")
            self.version = version
            self._header_prefix = header[:8]
            self._constants = _read_rdata(loader_path)
            manifest = self._read_manifest(_read_exact(file, manifest_size), seed, resource_hash)
            count = struct.unpack("<I", _read_exact(file, 4))[0]
            if count != len(manifest):
                raise ValueError("Manifest and archive index have different song counts")
            songs = {}
            for _ in range(count):
                song_id = _read_song_id(file)
                if song_id in songs or song_id not in manifest:
                    raise ValueError(f"Unexpected song identifier {song_id!r} in archive index")
                key_hash, chart_seed, chart_offset, chart_size, audio_seed, audio_offset, audio_size = (
                    _SONG_RECORD.unpack(_read_exact(file, _SONG_RECORD.size))
                )
                songs[song_id] = Song(
                    song_id,
                    key_hash,
                    Payload(chart_seed, chart_offset, chart_size),
                    Payload(audio_seed, audio_offset, audio_size),
                    manifest[song_id],
                )
            index_end = file.tell()
        for song in songs.values():
            for payload in (song.chart, song.audio):
                if (
                    not index_end <= payload.offset <= archive_size - payload.size
                    or payload.offset % 4096
                    or payload.size <= 0
                    or payload.size % AES.block_size
                ):
                    raise ValueError(f"Invalid payload bounds for {song.id}")
        self.songs = songs

    def _resource(self, digest: bytes) -> bytes:
        result = read_text_assets(self.resources, {digest})
        if digest not in result:
            raise ValueError("The installed Unity resources do not match the archive")
        return result[digest]

    def _key(self, seed: bytes, resource: bytes) -> bytes:
        # Reproduce the asset loader's derivation using this installation's constants.
        lut = self._constants[0x80:0x90]
        factor = struct.unpack_from("<d", self._constants, 0x98)[0]
        offset = int(sum(seed) * factor * max(0, len(resource) - 1024))
        digest = sha256(resource[offset:offset + 1024]).digest()

        def encode(data: bytes) -> bytes:
            return bytes(lut[nibble] for byte in data for nibble in (byte & 15, byte >> 4))

        password = (
            encode(self._constants[0xA0:0xA8])
            + encode(digest)
            + self._constants[0xB0:0xF0]
            + encode(self._header_prefix)
        )
        return pbkdf2_hmac("sha256", password, seed, 10_000, dklen=16)

    def _read_manifest(self, ciphertext: bytes, seed: bytes, resource_hash: bytes) -> dict:
        key = self._key(seed, self._resource(resource_hash))
        plaintext = unpad(AES.new(key, AES.MODE_CBC, bytes(16)).decrypt(ciphertext), 16)
        # The first block contains the package name. CBC blocks after it are
        # independent of the initial IV, and the song index starts after it.
        marker = re.search(rb'"Songs"\s*:\s*(?=\{)', plaintext[16:])
        if marker is None:
            raise ValueError("The archive manifest has no song list")
        songs, _ = json.JSONDecoder().raw_decode(plaintext[16 + marker.end():].decode("utf-8"))
        if not isinstance(songs, dict):
            raise ValueError("Invalid song list in archive manifest")
        return songs

    def find(self, query: str) -> Song:
        query = query.strip().casefold()
        for song in self.songs.values():
            if query == song.id.casefold():
                return song
        matches = [
            song for song in self.songs.values()
            if query in (song.title.casefold(), f"{song.artist} - {song.title}".casefold())
        ]
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise ValueError(f"Ambiguous song title. Use one of these IDs: {', '.join(s.id for s in matches)}")
        raise ValueError("Song was not found. Run stage-tour list for song IDs and titles.")

    def _song_key(self, song: Song) -> tuple[bytes, bytes]:
        resource = self._resource(song.resource_hash)
        mask = md5(f"{song.id}{self.version}".encode("utf-8"), usedforsecurity=False).digest()
        return resource, mask

    def _read_chart(self, file: BinaryIO, song: Song, resource: bytes, mask: bytes) -> bytes:
        chart = self._decrypt_payload(file, song.chart, resource, mask)
        if not chart.startswith(b"STSG"):
            raise ValueError(f"Unrecognized chart container for {song.id}")
        return chart

    def read_chart(self, song: Song) -> bytes:
        resource, mask = self._song_key(song)
        with self.path.open("rb") as file:
            return self._read_chart(file, song, resource, mask)

    def read_song(self, song: Song) -> tuple[bytes, bytes]:
        resource, mask = self._song_key(song)
        with self.path.open("rb") as file:
            chart = self._read_chart(file, song, resource, mask)
            audio = self._decrypt_payload(file, song.audio, resource, mask)
        if not audio.startswith(b"FSB5"):
            raise ValueError(f"Unrecognized audio bank for {song.id}")
        return chart, audio

    def _decrypt_payload(self, file: BinaryIO, payload: Payload, resource: bytes, mask: bytes) -> bytes:
        seed = bytes(a ^ b for a, b in zip(payload.seed, mask, strict=True))
        file.seek(payload.offset)
        cipher = AES.new(self._key(seed, resource), AES.MODE_CBC, mask)
        return unpad(cipher.decrypt(_read_exact(file, payload.size)), AES.block_size)
