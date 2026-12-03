"""テスト用に、Outlook のメール (.msg)・winmail.dat (TNEF)・圧縮した RTF を組み立てる (標準ライブラリだけ)。

本物の Outlook は使わない。[MS-CFB] [MS-OXMSG] [MS-OXTNEF] [MS-OXRTFCP] の最小の形を書く。
"""
from __future__ import annotations

import datetime as dt
import struct
import zlib
from typing import Any

ENDOFCHAIN, FREESECT, FATSECT, NOSTREAM = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD, 0xFFFFFFFF
PREBUF = (b"{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss \\fmodern \\fscript "
          b"\\fdecor MS Sans SerifSymbolArialTimes New RomanCourier{\\colortbl\\red0\\green0\\blue0\r\n\\par "
          b"\\pard\\plain\\f0\\fs20\\b\\i\\u\\tab\\tx")

# ---------------------------------------------------------------------------
# 複合ファイル (CFB 版 3、セクター 512 バイト)
# ---------------------------------------------------------------------------


def build_cfb(tree: dict[str, Any]) -> bytes:
    """tree: {名前: bytes (ストリーム) | dict (ストレージ)}。"""
    entries: list[dict[str, Any]] = [{"name": "Root Entry", "kind": 5, "child": NOSTREAM, "right": NOSTREAM, "data": None}]

    def add(storage: dict[str, Any], parent: int) -> None:
        names = sorted(storage, key=lambda n: (len(n), n.upper()))
        previous = None
        for name in names:
            value = storage[name]
            index = len(entries)
            entries.append({"name": name, "kind": 1 if isinstance(value, dict) else 2, "child": NOSTREAM, "right": NOSTREAM,
                            "data": None if isinstance(value, dict) else bytes(value)})
            if previous is None:
                entries[parent]["child"] = index
            else:
                entries[previous]["right"] = index  # 右へ並べた木 (名前の順)
            previous = index
            if isinstance(value, dict):
                add(value, index)

    add(tree, 0)
    mini = bytearray()
    minifat: list[int] = []
    big: list[dict[str, Any]] = []
    for entry in entries[1:]:
        data = entry["data"]
        if data is None:
            entry["start"], entry["size"] = 0, 0
        elif len(data) == 0:
            entry["start"], entry["size"] = ENDOFCHAIN, 0
        elif len(data) < 4096:
            first = len(mini) // 64
            count = (len(data) + 63) // 64
            mini += data + b"\x00" * (count * 64 - len(data))
            minifat += [first + i + 1 for i in range(count - 1)] + [ENDOFCHAIN]
            entry["start"], entry["size"] = first, len(data)
        else:
            big.append(entry)
            entry["size"] = len(data)
    sectors: list[bytes] = []
    fat: list[int] = []

    def place(data: bytes) -> int:
        count = max(1, (len(data) + 511) // 512)
        first = len(sectors)
        for i in range(count):
            sectors.append(data[i * 512:(i + 1) * 512].ljust(512, b"\x00"))
            fat.append(first + i + 1 if i < count - 1 else ENDOFCHAIN)
        return first

    for entry in big:
        entry["start"] = place(entry["data"])
    root_start = place(bytes(mini)) if mini else ENDOFCHAIN
    minifat_start = place(struct.pack(f"<{len(minifat)}I", *minifat)) if minifat else ENDOFCHAIN
    minifat_sectors = (len(minifat) * 4 + 511) // 512 if minifat else 0
    directory = bytearray()
    entries[0]["start"], entries[0]["size"] = root_start, len(mini)
    for entry in entries:
        name = entry["name"].encode("utf-16-le") + b"\x00\x00"
        raw = bytearray(128)
        raw[: len(name)] = name
        struct.pack_into("<HBB", raw, 64, len(name), entry["kind"], 1)
        struct.pack_into("<III", raw, 68, NOSTREAM, entry["right"], entry["child"])
        struct.pack_into("<IQ", raw, 116, entry["start"], entry["size"])
        directory += raw
    while len(directory) % 512:
        empty = bytearray(128)
        struct.pack_into("<III", empty, 68, NOSTREAM, NOSTREAM, NOSTREAM)
        directory += empty
    dir_start = place(bytes(directory))
    content = len(sectors)
    fat_count = 1
    while fat_count * 128 < content + fat_count:
        fat_count += 1
    fat += [FATSECT] * fat_count
    fat += [FREESECT] * (fat_count * 128 - len(fat))
    fat_start = len(sectors)
    for i in range(fat_count):
        sectors.append(struct.pack("<128I", *fat[i * 128:(i + 1) * 128]))
    header = bytearray(512)
    header[:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    struct.pack_into("<HHHHH", header, 0x18, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<IIIIIIIII", header, 0x28, 0, fat_count, dir_start, 0, 4096, minifat_start, minifat_sectors, ENDOFCHAIN, 0)
    difat = [fat_start + i for i in range(fat_count)] + [FREESECT] * (109 - fat_count)
    struct.pack_into("<109I", header, 0x4C, *difat)
    return bytes(header) + b"".join(sectors)


# ---------------------------------------------------------------------------
# MSG
# ---------------------------------------------------------------------------

PT_LONG, PT_BOOLEAN, PT_SYSTIME, PT_STRING8, PT_UNICODE, PT_BINARY = 0x0003, 0x000B, 0x0040, 0x001E, 0x001F, 0x0102


def filetime(value: dt.datetime) -> int:
    return int((value - dt.datetime(1601, 1, 1, tzinfo=dt.timezone.utc)).total_seconds() * 10_000_000)


def storage(props: list[tuple[int, int, Any]], header: bytes, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """props: [(番号, 型, 値)]。可変長の値は __substg1.0_ のストリームに、固定長の値はプロパティのストリームに書く。"""
    tree: dict[str, Any] = dict(extra or {})
    fixed = bytearray(header)
    for pid, ptype, value in props:
        tag = (pid << 16) | ptype
        if ptype in (PT_STRING8, PT_UNICODE, PT_BINARY):
            if ptype == PT_UNICODE:
                data = value.encode("utf-16-le") + b"\x00\x00"
            elif ptype == PT_STRING8:
                data = bytes(value) + b"\x00"
            else:
                data = bytes(value)
            tree[f"__substg1.0_{pid:04X}{ptype:04X}"] = data
            fixed += struct.pack("<IIII", tag, 6, len(data), 0)
        elif ptype == PT_LONG:
            fixed += struct.pack("<IIiI", tag, 6, value, 0)
        elif ptype == PT_BOOLEAN:
            fixed += struct.pack("<IIII", tag, 6, 1 if value else 0, 0)
        elif ptype == PT_SYSTIME:
            fixed += struct.pack("<IIQ", tag, 6, filetime(value))
        else:
            raise ValueError(ptype)
    tree["__properties_version1.0"] = bytes(fixed)
    return tree


def message_tree(props: list[tuple[int, int, Any]], recipients: list[list[tuple[int, int, Any]]] = (),
                 attachments: list[dict[str, Any]] = (), embedded: bool = False) -> dict[str, Any]:
    """attachments: {"props": [...], "message": message_tree(..., embedded=True)} (message は添付のメール)。"""
    extra: dict[str, Any] = {"__nameid_version1.0": {"__substg1.0_00020102": b"", "__substg1.0_00030102": b"", "__substg1.0_00040102": b""}}
    for number, recip in enumerate(recipients):
        extra[f"__recip_version1.0_#{number:08X}"] = storage(recip, b"\x00" * 8)
    for number, item in enumerate(attachments):
        sub = {}
        if "message" in item:
            sub["__substg1.0_3701000D"] = item["message"]
        extra[f"__attach_version1.0_#{number:08X}"] = storage(item["props"], b"\x00" * 8, sub)
    if embedded:
        extra.pop("__nameid_version1.0")
        header = struct.pack("<8xIIII", len(recipients), len(attachments), len(recipients), len(attachments))
    else:
        header = struct.pack("<8xIIII8x", len(recipients), len(attachments), len(recipients), len(attachments))
    return storage(props, header, extra)


def build_msg(*args: Any, **kwargs: Any) -> bytes:
    return build_cfb(message_tree(*args, **kwargs))


# ---------------------------------------------------------------------------
# 圧縮した RTF
# ---------------------------------------------------------------------------


def rtf_crc(data: bytes) -> int:
    """[MS-OXRTFCP] の CRC (初期値 0、最後の反転なし)。"""
    return zlib.crc32(data, 0xFFFFFFFF) ^ 0xFFFFFFFF


def lzfu_compress(raw: bytes) -> bytes:
    """後方参照 (重なる参照も) を使う、素直な LZFu 圧縮。テスト用なので速さは考えない。"""
    window = bytearray(4096)
    window[: len(PREBUF)] = PREBUF
    write = len(PREBUF)
    out = bytearray()
    i = 0
    while True:
        control_at = len(out)
        out.append(0)
        flags = 0
        for bit in range(8):
            if i >= len(raw):
                flags |= 1 << bit
                out += bytes([write >> 4, (write & 0xF) << 4])  # 終わりの印: 書く位置を指す参照
                out[control_at] = flags
                body = bytes(out)
                return struct.pack("<IIII", len(body) + 12, len(raw), 0x75465A4C, rtf_crc(body)) + body
            best, best_offset = 0, 0
            for offset in range(4096):
                if offset == write or window[offset] != raw[i]:
                    continue
                distance = (write - offset) & 0xFFF
                length = 0
                while length < 17 and i + length < len(raw):
                    expected = window[(offset + length) & 0xFFF] if length < distance else raw[i + length - distance]
                    if expected != raw[i + length]:
                        break
                    length += 1
                if length > best:
                    best, best_offset = length, offset
            if best >= 2:
                flags |= 1 << bit
                ref = (best_offset << 4) | (best - 2)
                out += bytes([ref >> 8, ref & 0xFF])
                for k in range(best):
                    window[write] = raw[i + k]
                    write = (write + 1) & 0xFFF
                i += best
            else:
                out.append(raw[i])
                window[write] = raw[i]
                write = (write + 1) & 0xFFF
                i += 1
        out[control_at] = flags


def mela(raw: bytes) -> bytes:
    """圧縮していない形 (MELA)。"""
    return struct.pack("<IIII", len(raw) + 12, len(raw), 0x414C454D, 0) + raw


# ---------------------------------------------------------------------------
# TNEF (winmail.dat)
# ---------------------------------------------------------------------------


def tnef_attr(level: int, attr_id: int, attr_type: int, data: bytes) -> bytes:
    return struct.pack("<BHHI", level, attr_id, attr_type, len(data)) + data + struct.pack("<H", sum(data) & 0xFFFF)


def mapi_props(props: list[tuple[int, int, Any]]) -> bytes:
    out = bytearray(struct.pack("<I", len(props)))
    for pid, ptype, value in props:
        out += struct.pack("<HH", ptype, pid)
        if ptype in (PT_UNICODE, PT_STRING8, PT_BINARY):
            data = value.encode("utf-16-le") + b"\x00\x00" if ptype == PT_UNICODE else bytes(value)
            out += struct.pack("<II", 1, len(data)) + data + b"\x00" * (-len(data) & 3)
        elif ptype == PT_LONG:
            out += struct.pack("<i", value)
        else:
            raise ValueError(ptype)
    return bytes(out)


def build_tnef(subject: bytes, body_props: list[tuple[int, int, Any]], attachments: list[tuple[str, bytes]], codepage: int = 932) -> bytes:
    out = bytearray(struct.pack("<IH", 0x223E9F78, 0x0001))
    out += tnef_attr(1, 0x9007, 0x000B, struct.pack("<II", codepage, 0))  # attOemCodepage
    out += tnef_attr(1, 0x8004, 0x0001, subject + b"\x00")  # attSubject
    out += tnef_attr(1, 0x9003, 0x0006, mapi_props(body_props))  # attMsgProps
    for name, data in attachments:
        out += tnef_attr(2, 0x9002, 0x0006, b"\x00" * 14)  # attAttachRendData
        out += tnef_attr(2, 0x8010, 0x0001, name.encode("ascii", "replace") + b"\x00")  # attAttachTitle (8.3 の名前)
        out += tnef_attr(2, 0x800F, 0x0006, data)  # attAttachData
        out += tnef_attr(2, 0x9005, 0x0006, mapi_props([(0x3707, PT_UNICODE, name)]))  # attAttachment
    return bytes(out)
