"""Decode the song bank using the FMOD library from the game installation."""

import ctypes as ct
import os
import re
import struct
import wave
from pathlib import Path

import numpy as np

_FMOD_VERSION = 0x00020314
_FMOD_OUTPUT_NOSOUND = 2
_FMOD_CREATESAMPLE = 0x100
_FMOD_TIMEUNIT_PCM = 2
_FMOD_PCM16 = 2
_FMOD_PCMFLOAT = 5


class Fmod:
    def __init__(self, dll: Path):
        library = ct.CDLL(str(dll))
        ptr, uint, integer, p = ct.c_void_p, ct.c_uint, ct.c_int, ct.POINTER
        definitions = {
            "System_Create": (p(ptr), uint),
            "System_SetOutput": (ptr, integer),
            "System_Init": (ptr, integer, uint, ptr),
            "System_CreateSound": (ptr, ct.c_char_p, uint, ptr, p(ptr)),
            "Sound_GetNumSubSounds": (ptr, p(integer)),
            "Sound_GetSubSound": (ptr, integer, p(ptr)),
            "Sound_GetName": (ptr, ct.c_char_p, integer),
            "Sound_GetFormat": (ptr, p(integer), p(integer), p(integer), p(integer)),
            "Sound_GetDefaults": (ptr, p(ct.c_float), p(integer)),
            "Sound_GetLength": (ptr, p(uint), uint),
            "Sound_Lock": (ptr, uint, uint, p(ptr), p(ptr), p(uint), p(uint)),
            "Sound_Unlock": (ptr, ptr, ptr, uint, uint),
            "Sound_Release": (ptr,),
            "System_Release": (ptr,),
        }
        self._methods = {}
        for name, types in definitions.items():
            method = getattr(library, f"FMOD_{name}")
            method.argtypes = types
            method.restype = integer
            self._methods[name] = method

    def call(self, name, *args):
        result = self._methods[name](*args)
        if result:
            raise RuntimeError(f"FMOD {name} failed with result {result}")


def decode_bank(bank_data: bytes, dll: Path, work_dir: Path, output: Path) -> None:
    if os.name != "nt" or ct.sizeof(ct.c_void_p) != 8:
        raise ValueError("Audio export requires 64-bit Windows Python")
    if len(bank_data) < 60 or bank_data[:4] != b"FSB5":
        raise ValueError("Expected an FMOD FSB5 audio bank")
    version, count, headers, names, samples = struct.unpack_from("<IIIII", bank_data, 4)
    if version != 1 or count == 0 or 60 + headers + names + samples != len(bank_data):
        raise ValueError("Invalid FSB5 bank layout")

    bank_path = work_dir / "audio.fsb"
    bank_path.write_bytes(bank_data)
    call = Fmod(dll).call
    system = ct.c_void_p()
    call("System_Create", ct.byref(system), _FMOD_VERSION)
    try:
        call("System_SetOutput", system, _FMOD_OUTPUT_NOSOUND)
        call("System_Init", system, 16, 0, None)
        bank = ct.c_void_p()
        call("System_CreateSound", system, str(bank_path).encode("utf-8"), _FMOD_CREATESAMPLE, None, ct.byref(bank))
        try:
            subsounds = ct.c_int()
            call("Sound_GetNumSubSounds", bank, ct.byref(subsounds))
            if subsounds.value != count:
                raise ValueError("FMOD stream count does not match the bank header")
            for index in range(count):
                sound = ct.c_void_p()
                call("Sound_GetSubSound", bank, index, ct.byref(sound))
                buffer = ct.create_string_buffer(256)
                call("Sound_GetName", sound, buffer, len(buffer))
                name = buffer.value.decode("utf-8").strip().lower()
                if not re.fullmatch(r"[a-z0-9][a-z0-9 _-]*", name):
                    raise ValueError(f"Invalid stem name {name!r}")
                _write_wave(call, sound, output / f"{name}.wav")
        finally:
            call("Sound_Release", bank)
    finally:
        call("System_Release", system)


def _write_wave(call, sound, path: Path) -> None:
    fmt, channels, bits = ct.c_int(), ct.c_int(), ct.c_int()
    call("Sound_GetFormat", sound, None, ct.byref(fmt), ct.byref(channels), ct.byref(bits))
    rate, frames = ct.c_float(), ct.c_uint()
    call("Sound_GetDefaults", sound, ct.byref(rate), None)
    call("Sound_GetLength", sound, ct.byref(frames), _FMOD_TIMEUNIT_PCM)
    if (fmt.value, bits.value) not in ((_FMOD_PCM16, 16), (_FMOD_PCMFLOAT, 32)):
        raise ValueError(f"Unsupported decoded sample format for {path.name}")
    if channels.value <= 0 or frames.value == 0 or rate.value <= 0:
        raise ValueError(f"Invalid audio dimensions for {path.name}")
    size = frames.value * channels.value * (bits.value // 8)
    first, second = ct.c_void_p(), ct.c_void_p()
    first_size, second_size = ct.c_uint(), ct.c_uint()
    call("Sound_Lock", sound, 0, size, ct.byref(first), ct.byref(second), ct.byref(first_size), ct.byref(second_size))
    try:
        if first_size.value + second_size.value != size:
            raise ValueError(f"FMOD returned incomplete audio for {path.name}")
        with path.open("xb") as file, wave.open(file, "wb") as wav:
            wav.setparams((channels.value, 2, round(rate.value), frames.value, "NONE", "not compressed"))
            for address, length in ((first.value, first_size.value), (second.value, second_size.value)):
                for offset in range(0, length, 1024 * 1024):
                    block = ct.string_at(address + offset, min(1024 * 1024, length - offset))
                    if fmt.value == _FMOD_PCMFLOAT:
                        samples = np.frombuffer(block, dtype="<f4")
                        block = np.rint(np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
                    wav.writeframesraw(block)
    finally:
        call("Sound_Unlock", sound, first, second, first_size, second_size)
