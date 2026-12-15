"""Finalize unsigned Inno output before hashing. Leave the payload at its original offset."""
from __future__ import annotations

from pathlib import Path
from struct import pack_into, unpack_from

from valorant_translator.version import APP_VERSION


def _align(n: int) -> int:
    return (n + 3) & ~3


def _check_numbers(ms: int, ls: int) -> None:
    parts = (ms >> 16, ms & 65535, ls >> 16, ls & 65535)
    if parts != (*map(int, APP_VERSION.split(".")), 0):
        raise ValueError(f"Wrong numeric ProductVersion: {parts}")


def _product(raw: bytes, *, finalize: bool) -> bytes:
    # SetupLdr.version.rc reserves 50 UTF-16 characters. ISCC overwrites only
    # the prefix. Accept that exact input for conversion, never for validation.
    expected = (APP_VERSION + "\0").encode("utf-16le")
    if len(raw) == len(expected) and raw == expected:
        return raw
    if finalize and raw == (APP_VERSION.ljust(50, " ") + "\0").encode("utf-16le"):
        return expected
    raise ValueError(f"ProductVersion must equal {APP_VERSION!r} exactly")


def _edits(image: bytes, *, finalize: bool) -> list[tuple[int, bytes]]:
    import pefile  # Installed by PyInstaller on the Windows builder.

    with pefile.PE(data=image, fast_load=True) as pe:
        cert = pe.OPTIONAL_HEADER.DATA_DIRECTORY[4]
        if finalize and (cert.VirtualAddress or cert.Size or pe.OPTIONAL_HEADER.CheckSum):
            raise ValueError("Expected unsigned Inno output with an unset PE checksum")
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        # Require the single version resource and translation used by SetupLdr.
        version, = (e for e in pe.DIRECTORY_ENTRY_RESOURCE.entries if e.id == 16)
        name, = version.directory.entries
        language, = name.directory.entries
        entry = language.data.struct
        base = pe.get_offset_from_rva(entry.OffsetToData)
        root, = pe.VS_VERSIONINFO
        fixed, = pe.VS_FIXEDFILEINFO
        _check_numbers(fixed.ProductVersionMS, fixed.ProductVersionLS)
        (strings, var), = pe.FileInfo
        table, = strings.StringTable
        if table.entries.get(b"Comments") != b"This installation was built with Inno Setup.":
            raise ValueError("Not the expected Inno Setup loader")
        key, value = table.entries_offsets[b"ProductVersion"]
        field = key - 6
        length, units, kind = unpack_from("<HHH", image, field)
        end = value + units * 2
        if (root.get_file_offset() != base or root.Length != entry.Size
                or fixed.Signature != 0xFEEF04BD or table.LangID != b"000004b0"
                or var.Key != b"VarFileInfo" or kind != 1
                or not base < field < value < end <= base + entry.Size <= len(image)
                or field + length != end or table.get_file_offset() + table.Length != end
                or strings.get_file_offset() + strings.Length != end
                or var.get_file_offset() != _align(end)
                or var.get_file_offset() + var.Length != base + entry.Size):
            raise ValueError("Unexpected Inno version resource layout")
        if image[base:base + entry.Size].count("ProductVersion\0".encode("utf-16le")) != 1:
            raise ValueError("Ambiguous ProductVersion")
        raw = image[value:end]
        exact = _product(raw, finalize=finalize)
        if exact == raw:
            return []

        # ProductVersion is the last string. Move only VarFileInfo to its new
        # DWORD boundary and zero the unused resource bytes. Never resize the PE.
        data = bytearray(image[base:base + entry.Size])
        removed = len(raw) - len(exact)
        new_var = _align(end - removed) - base
        new_size = new_var + var.Length
        pack_into("<H", data, 0, new_size)
        for block in (strings, table):
            pack_into("<H", data, block.get_file_offset() - base, block.Length - removed)
        pack_into("<HH", data, field - base, length - removed, len(exact) // 2)
        tail = data[var.get_file_offset() - base:]
        data[value - base:] = bytes(len(data) - (value - base))
        data[value - base:value - base + len(exact)] = exact
        data[new_var:new_size] = tail
        size_at = entry.get_field_absolute_offset("Size")
        return [(base, bytes(data)), (size_at, new_size.to_bytes(4, "little"))]


def check_installer(path: Path, *, finalize: bool = False) -> None:
    # Inno's loader fits in the first few MiB. Do not read or rewrite the
    # multi-GB compressed payload. Reject unsupported layouts before writing.
    limit = 4 * 1024 * 1024
    with path.open("r+b" if finalize else "rb") as stream:
        changes = _edits(stream.read(limit), finalize=finalize)
        for offset, block in changes:
            stream.seek(offset)
            stream.write(block)
    if finalize:
        with path.open("rb") as stream:
            _edits(stream.read(limit), finalize=False)
    print(f"{path.name}: raw ProductVersion={APP_VERSION!r} length={len(APP_VERSION)} fixed={APP_VERSION}.0")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--finalize", action="store_true", help="Only for freshly compiled unsigned installers")
    parser.add_argument("installer", type=Path)
    args = parser.parse_args()
    check_installer(args.installer, finalize=args.finalize)
