"""Which libraries a library needs, read from its header (ELF, PE, Mach-O) without loading it."""

from __future__ import annotations

import mmap
import struct
from pathlib import Path
from typing import Iterable, Set


def needed(path: Path) -> Set[str]:
    """Lower-case file names of the libraries ``path`` is linked to. Empty if it cannot be read."""
    try:
        with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as d:
            if d[:4] == b"\x7fELF":
                found: Iterable[bytes] = _elf(d)
            elif d[:2] == b"MZ":
                found = _pe(d)
            else:
                found = _macho(d, 0)
            return {n.decode("utf-8", "replace").rsplit("/", 1)[-1].lower() for n in found if n}
    except (OSError, ValueError, struct.error, IndexError, OverflowError):
        return set()


def _text(d, pos: int) -> bytes:
    end = d.find(b"\0", pos, pos + 4096)
    return d[pos:end] if end >= 0 else b""


def _elf(d) -> Set[bytes]:
    wide, order = d[4] == 2, "<" if d[5] == 1 else ">"
    if wide:
        phoff, = struct.unpack_from(order + "Q", d, 32)
        phsize, phnum = struct.unpack_from(order + "HH", d, 54)
    else:
        phoff, = struct.unpack_from(order + "I", d, 28)
        phsize, phnum = struct.unpack_from(order + "HH", d, 42)
    loads, dynamic = [], None
    for i in range(phnum):
        p = phoff + i * phsize
        if wide:
            kind, _, off, vaddr, _, size = struct.unpack_from(order + "IIQQQQ", d, p)
        else:
            kind, off, vaddr, _, size = struct.unpack_from(order + "IIIII", d, p)
        if kind == 1:
            loads.append((vaddr, off, size))
        elif kind == 2:
            dynamic = (off, size)
    if dynamic is None:
        return set()
    names, table = [], None
    step, fmt = (16, order + "qQ") if wide else (8, order + "iI")
    for pos in range(dynamic[0], dynamic[0] + dynamic[1], step):
        tag, value = struct.unpack_from(fmt, d, pos)
        if tag == 0:
            break
        if tag == 1:
            names.append(value)
        elif tag == 5:
            table = value
    for vaddr, off, size in loads:
        if table is not None and vaddr <= table < vaddr + size:
            return {_text(d, table - vaddr + off + n) for n in names}
    return set()


def _pe(d) -> Set[bytes]:
    pe, = struct.unpack_from("<I", d, 0x3C)
    if d[pe:pe + 4] != b"PE\0\0":
        return set()
    count, = struct.unpack_from("<H", d, pe + 6)
    optional, = struct.unpack_from("<H", d, pe + 20)
    start = pe + 24
    folders = start + (112 if struct.unpack_from("<H", d, start)[0] == 0x20B else 96)
    entries, = struct.unpack_from("<I", d, folders - 4)
    sections = [struct.unpack_from("<IIII", d, start + optional + 40 * i + 8) for i in range(count)]

    def offset(rva: int) -> int:
        for vsize, vaddr, rsize, raw in sections:
            if vaddr <= rva < vaddr + max(vsize, rsize):
                return rva - vaddr + raw
        raise ValueError(rva)

    found = set()
    for index, step, field in ((1, 20, 12), (13, 32, 4)):  # imports, delay-loaded imports
        if index >= entries:
            continue
        rva, = struct.unpack_from("<I", d, folders + 8 * index)
        if not rva:
            continue
        pos = offset(rva)
        while True:
            name, = struct.unpack_from("<I", d, pos + field)
            if not name:
                break
            found.add(_text(d, offset(name)))
            pos += step
    return found


def _macho(d, base: int) -> Set[bytes]:
    magic = d[base:base + 4]
    if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf") and base == 0:  # universal: all architectures
        wide = magic[3] == 0xBF
        found: Set[bytes] = set()
        for i in range(min(struct.unpack_from(">I", d, 4)[0], 16)):
            pos = struct.unpack_from(">Q", d, 8 + 32 * i + 8)[0] if wide else struct.unpack_from(">I", d, 8 + 20 * i + 8)[0]
            if pos:
                found |= _macho(d, pos)
        return found
    if magic not in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        return set()
    commands, = struct.unpack_from("<I", d, base + 16)
    pos, found = base + (32 if magic[0] == 0xCF else 28), set()
    for _ in range(commands):
        cmd, size = struct.unpack_from("<II", d, pos)
        if cmd in (0xC, 0x80000018, 0x8000001F, 0x80000023, 0x20):  # load, weak, re-export, upward, lazy
            at, = struct.unpack_from("<I", d, pos + 8)
            found.add(_text(d, pos + at))
        pos += size
    return found
