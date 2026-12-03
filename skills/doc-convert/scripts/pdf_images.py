"""PDF のページに入っている画像 (スキャンしたページなど) を取り出す。標準ライブラリと pypdf だけ (Pillow は使わない)。

会社の API (Azure の 2025-02-01-preview) は PDF をモデルに渡せないので、スキャンのページは、画像として取り出して read で見る。
- JPEG (DCTDecode): そのまま .jpg に書く (複合機のカラー・グレーのスキャンは、たいていこれ)
- CCITT G3/G4 (CCITTFaxDecode): 白黒の FAX 形式 (複合機の白黒のスキャンに多い)。ここで展開して .png にする
- Flate・LZW・圧縮なし: 画素を .png にする (グレー・RGB・CMYK・インデックス。1〜16 ビット)
- JPEG 2000 (JPXDecode)・JBIG2: 取り出せない (理由を返す)
線や文字で描かれた図 (画像ではないもの) は、取り出せない。
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from typing import Any

MAX_PIXELS = 120_000_000  # 1 枚の画素数の上限 (A0 の 300dpi でも約 1.4 億。巨大な画像でメモリを使い切らない)
MIN_SIDE = 48  # これより小さい画像 (ロゴ・飾り) は取り出さない


@dataclass
class PageImage:
    page: int
    name: str
    ext: str
    data: bytes
    width: int
    height: int
    kind: str  # 元の形式 (JPEG、CCITT G4 など)


@dataclass
class Extraction:
    images: list[PageImage] = field(default_factory=list)
    skipped_small: int = 0
    unsupported: list[tuple[int, str]] = field(default_factory=list)  # (ページ, 理由)
    no_image_pages: list[int] = field(default_factory=list)


# ---------------------------------------------------------------- PNG

def png_bytes(width: int, height: int, color_type: int, bit_depth: int, rows: list[bytes], palette: bytes | None = None) -> bytes:
    """PNG を作る。rows は 1 行ずつの画素のバイト列 (フィルターの 1 バイトは付けない)。"""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + row for row in rows)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0))
    if palette is not None:
        out += chunk(b"PLTE", palette)
    return out + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


# ---------------------------------------------------------------- CCITT (T.4 / T.6)

_WHITE_TERM = "00110101 000111 0111 1000 1011 1100 1110 1111 10011 10100 00111 01000 001000 000011 110100 110101 101010 101011 0100111 0001100 0001000 0010111 0000011 0000100 0101000 0101011 0010011 0100100 0011000 00000010 00000011 00011010 00011011 00010010 00010011 00010100 00010101 00010110 00010111 00101000 00101001 00101010 00101011 00101100 00101101 00000100 00000101 00001010 00001011 01010010 01010011 01010100 01010101 00100100 00100101 01011000 01011001 01011010 01011011 01001010 01001011 00110010 00110011 00110100"
_WHITE_MAKEUP = "11011 10010 010111 0110111 00110110 00110111 01100100 01100101 01101000 01100111 011001100 011001101 011010010 011010011 011010100 011010101 011010110 011010111 011011000 011011001 011011010 011011011 010011000 010011001 010011010 011000 010011011"
_BLACK_TERM = "0000110111 010 11 10 011 0011 0010 00011 000101 000100 0000100 0000101 0000111 00000100 00000111 000011000 0000010111 0000011000 0000001000 00001100111 00001101000 00001101100 00000110111 00000101000 00000010111 00000011000 000011001010 000011001011 000011001100 000011001101 000001101000 000001101001 000001101010 000001101011 000011010010 000011010011 000011010100 000011010101 000011010110 000011010111 000001101100 000001101101 000011011010 000011011011 000001010100 000001010101 000001010110 000001010111 000001100100 000001100101 000001010010 000001010011 000000100100 000000110111 000000111000 000000100111 000000101000 000001011000 000001011001 000000101011 000000101100 000001011010 000001100110 000001100111"
_BLACK_MAKEUP = "0000001111 000011001000 000011001001 000001011011 000000110011 000000110100 000000110101 0000001101100 0000001101101 0000001001010 0000001001011 0000001001100 0000001001101 0000001110010 0000001110011 0000001110100 0000001110101 0000001110110 0000001110111 0000001010010 0000001010011 0000001010100 0000001010101 0000001011010 0000001011011 0000001100100 0000001100101"
_EXT_MAKEUP = "00000001000 00000001100 00000001101 000000010010 000000010011 000000010100 000000010101 000000010110 000000010111 000000011100 000000011101 000000011110 000000011111"


def _run_table(term: str, makeup: str) -> dict[tuple[int, int], int]:
    table: dict[tuple[int, int], int] = {}
    for run, code in enumerate(term.split()):
        table[(len(code), int(code, 2))] = run
    for i, code in enumerate(makeup.split()):
        table[(len(code), int(code, 2))] = 64 * (i + 1)
    for i, code in enumerate(_EXT_MAKEUP.split()):
        table[(len(code), int(code, 2))] = 1792 + 64 * i
    return table


_RUNS = (_run_table(_WHITE_TERM, _WHITE_MAKEUP), _run_table(_BLACK_TERM, _BLACK_MAKEUP))
_MODES = {(4, 0b0001): ("P", 0), (3, 0b001): ("H", 0), (1, 0b1): ("V", 0), (3, 0b011): ("V", 1), (6, 0b000011): ("V", 2), (7, 0b0000011): ("V", 3),
          (3, 0b010): ("V", -1), (6, 0b000010): ("V", -2), (7, 0b0000010): ("V", -3)}


class CcittError(Exception):
    pass


class _Bits:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.total = len(data) * 8

    def peek(self, count: int) -> int:
        value = 0
        for i in range(count):
            p = self.pos + i
            bit = (self.data[p >> 3] >> (7 - (p & 7))) & 1 if p < self.total else 0
            value = (value << 1) | bit
        return value

    def read(self, count: int) -> int:
        value = self.peek(count)
        self.pos += count
        return value

    def align(self) -> None:
        self.pos = (self.pos + 7) & ~7

    def at_end(self) -> bool:
        return self.pos >= self.total

    def skip_eol(self) -> bool:
        """埋め草の 0 と EOL (0000 0000 0001) があれば読み飛ばす。"""
        start = self.pos
        zeros = 0
        while not self.at_end() and self.peek(1) == 0 and zeros < 64:
            self.pos += 1
            zeros += 1
        if zeros >= 11 and not self.at_end() and self.peek(1) == 1:
            self.pos += 1
            return True
        self.pos = start
        return False


def _read_code(bits: _Bits, table: dict[tuple[int, int], Any], max_len: int) -> Any:
    value = 0
    for length in range(1, max_len + 1):
        if bits.at_end():
            break
        value = (value << 1) | bits.read(1)
        hit = table.get((length, value))
        if hit is not None:
            return hit
    raise CcittError(f"符号を読めません (位置 {bits.pos})")


def _read_run(bits: _Bits, color: int) -> int:
    total = 0
    while True:
        run = _read_code(bits, _RUNS[color], 13)
        total += run
        if run < 64:
            return total


def _row_bits(changes: list[int], width: int) -> list[int]:
    """変わり目の位置から、1 行の画素 (0 = 白、1 = 黒) を作る。"""
    row = [0] * width
    color, start = 0, 0
    for pos in changes + [width]:
        pos = min(max(pos, start), width)
        if color:
            row[start:pos] = [1] * (pos - start)
        start, color = pos, color ^ 1
    return row


def _decode_1d(bits: _Bits, width: int) -> list[int]:
    changes: list[int] = []
    a0, color = 0, 0
    while a0 < width:
        a0 += _read_run(bits, color)
        changes.append(a0)
        color ^= 1
    return changes


def _decode_2d(bits: _Bits, width: int, ref: list[int]) -> list[int]:
    refs = ref + [width, width]
    changes: list[int] = []
    a0, color = -1, 0
    while a0 < width:
        mode, delta = _read_code(bits, _MODES, 7)
        i = 0
        while i < len(refs) and (refs[i] <= a0 or i % 2 != color):
            i += 1
        b1 = refs[i] if i < len(refs) else width
        b2 = refs[i + 1] if i + 1 < len(refs) else width
        if mode == "P":
            a0 = b2
        elif mode == "H":
            start = max(a0, 0)
            a1 = start + _read_run(bits, color)
            a2 = a1 + _read_run(bits, color ^ 1)
            changes += [a1, a2]
            a0 = a2
        else:
            a1 = b1 + delta
            if a1 < max(a0, 0) or a1 > width:
                raise CcittError(f"変わり目の位置が範囲の外です (位置 {bits.pos})")
            changes.append(a1)
            a0 = a1
            color ^= 1
    return [min(c, width) for c in changes]


def decode_ccitt(data: bytes, width: int, height: int, k: int = 0, byte_align: bool = False) -> list[list[int]]:
    """CCITT G3 (k >= 0) / G4 (k < 0) を展開する。戻り値は行ごとの画素 (0 = 白、1 = 黒)。height が 0 なら終わりまで。"""
    if width <= 0 or width > 100_000:
        raise CcittError(f"幅が正しくありません: {width}")
    bits = _Bits(data)
    rows: list[list[int]] = []
    ref: list[int] = []
    while (height <= 0 or len(rows) < height) and not bits.at_end():
        if byte_align:
            bits.align()
        if k < 0:
            if bits.peek(24) == 0x001001:  # EOFB
                break
            bits.skip_eol()
            changes = _decode_2d(bits, width, ref)
        else:
            had_eol = bits.skip_eol()
            if had_eol and bits.peek(12) == 1:  # RTC (EOL の連続) = 終わり
                break
            if bits.at_end():
                break
            two_d = k > 0 and bits.read(1) == 0
            changes = _decode_2d(bits, width, ref) if two_d else _decode_1d(bits, width)
        ref = changes
        rows.append(_row_bits(changes, width))
    if height > 0 and len(rows) < height:
        rows += [[0] * width for _ in range(height - len(rows))]
    return rows


def _pack_bits(row: list[int], invert: bool) -> bytes:
    out = bytearray((len(row) + 7) // 8)
    for x, bit in enumerate(row):
        if bit ^ invert:
            out[x >> 3] |= 0x80 >> (x & 7)
    return bytes(out)


# ---------------------------------------------------------------- 画素 → PNG

def _name(value: Any) -> str:
    return str(value.get_object() if hasattr(value, "get_object") else value)


def _components(colorspace: Any) -> tuple[str, int, Any]:
    """(種類, 成分の数, 付属の情報) を返す。種類は gray / rgb / cmyk / indexed / other。"""
    cs = colorspace.get_object() if hasattr(colorspace, "get_object") else colorspace
    if cs is None:
        return "gray", 1, None
    if isinstance(cs, list):
        family = _name(cs[0])
        if family == "/ICCBased":
            n = int(cs[1].get_object().get("/N", 3))
            return {1: "gray", 3: "rgb", 4: "cmyk"}.get(n, "other"), n, None
        if family == "/Indexed":
            return "indexed", 1, cs
        if family in ("/CalRGB", "/Lab"):
            return "rgb", 3, None
        if family == "/CalGray":
            return "gray", 1, None
        return "other", 0, family
    name = _name(cs)
    return {"/DeviceGray": ("gray", 1, None), "/G": ("gray", 1, None), "/DeviceRGB": ("rgb", 3, None), "/RGB": ("rgb", 3, None),
            "/DeviceCMYK": ("cmyk", 4, None), "/CMYK": ("cmyk", 4, None)}.get(name, ("other", 0, name))


def _samples(row: bytes, count: int, bpc: int) -> list[int]:
    if bpc == 8:
        return list(row[:count])
    if bpc == 16:
        return [row[i * 2] for i in range(count)]  # 上位のバイトだけ
    values = []
    mask = (1 << bpc) - 1
    for i in range(count):
        bit = i * bpc
        values.append((row[bit >> 3] >> (8 - bpc - (bit & 7))) & mask)
    return values


def raw_to_png(data: bytes, width: int, height: int, bpc: int, colorspace: Any, decode_invert: bool = False) -> bytes:
    kind, n, extra = _components(colorspace)
    if kind == "other":
        raise CcittError(f"色の形式 {extra} は取り出せません")
    if bpc not in (1, 2, 4, 8, 16):
        raise CcittError(f"1 画素のビット数 {bpc} は取り出せません")
    stride = (width * n * bpc + 7) // 8
    if len(data) < stride * height:
        height = len(data) // stride
        if height == 0:
            raise CcittError("画素のデータが足りません")
    rows_in = [data[y * stride:(y + 1) * stride] for y in range(height)]
    if kind == "indexed":
        base_kind, base_n, _ = _components(extra[1])
        lookup = extra[3].get_object()
        table = lookup.get_data() if hasattr(lookup, "get_data") else bytes(lookup.original_bytes if hasattr(lookup, "original_bytes") else lookup)
        hival = int(extra[2])
        palette = bytearray()
        for i in range(hival + 1):
            entry = table[i * base_n:(i + 1) * base_n]
            if len(entry) < base_n:
                entry = bytes(base_n)
            if base_kind == "gray":
                palette += bytes([entry[0]] * 3)
            elif base_kind == "cmyk":
                c, m, yv, k = entry
                palette += bytes([255 - min(255, c + k), 255 - min(255, m + k), 255 - min(255, yv + k)])
            else:
                palette += entry[:3]
        depth = bpc if bpc <= 8 else 8
        rows = rows_in if bpc <= 8 else [bytes(_samples(r, width, 16)) for r in rows_in]
        return png_bytes(width, height, 3, depth, rows, bytes(palette))
    if kind == "gray" and bpc in (1, 2, 4, 8) and not decode_invert:
        return png_bytes(width, height, 0, bpc, rows_in)
    rows_out = []
    for row in rows_in:
        values = _samples(row, width * n, bpc)
        scale = 255 // ((1 << min(bpc, 8)) - 1) if bpc < 8 else 1
        values = [v * scale for v in values]
        if decode_invert:
            values = [255 - v for v in values]
        if kind == "gray":
            rows_out.append(bytes(values))
        elif kind == "rgb":
            rows_out.append(bytes(values))
        else:  # CMYK → RGB (色の管理はしない。見て分かれば十分)
            out = bytearray()
            for i in range(0, len(values), 4):
                c, m, yv, k = values[i:i + 4]
                out += bytes([255 - min(255, c + k), 255 - min(255, m + k), 255 - min(255, yv + k)])
            rows_out.append(bytes(out))
    return png_bytes(width, height, 0 if kind == "gray" else 2, 8, rows_out)


# ---------------------------------------------------------------- PDF のページから

def _filters(stream: Any) -> tuple[list[str], list[Any]]:
    raw = stream.get("/Filter")
    raw = raw.get_object() if hasattr(raw, "get_object") else raw
    names = [] if raw is None else [_name(f) for f in (raw if isinstance(raw, list) else [raw])]
    parms = stream.get("/DecodeParms")
    parms = parms.get_object() if hasattr(parms, "get_object") else parms
    if parms is None:
        parms_list = [None] * len(names)
    elif isinstance(parms, list):
        parms_list = [p.get_object() if hasattr(p, "get_object") else p for p in parms]
    else:
        parms_list = [parms]
    return names, parms_list


def _decode_inverted(stream: Any) -> bool:
    decode = stream.get("/Decode")
    decode = decode.get_object() if hasattr(decode, "get_object") else decode
    return bool(decode) and len(decode) >= 2 and float(decode[0]) > float(decode[1])


def image_from_xobject(stream: Any) -> tuple[str, bytes, str]:
    """画像の XObject を (拡張子, データ, 元の形式) にする。取り出せないときは CcittError (理由つき)。"""
    width = int(stream.get("/Width", 0))
    height = int(stream.get("/Height", 0))
    if width <= 0 or height <= 0:
        raise CcittError("大きさが分かりません")
    if width * height > MAX_PIXELS:
        raise CcittError(f"大きすぎます ({width}×{height})")
    names, parms = _filters(stream)
    last = names[-1] if names else ""
    image_filters = {"/DCTDecode": "JPEG", "/DCT": "JPEG", "/CCITTFaxDecode": "CCITT", "/CCF": "CCITT", "/JPXDecode": "JPEG 2000", "/JBIG2Decode": "JBIG2"}
    if last in image_filters and len(names) > 1:
        raise CcittError(f"{image_filters[last]} の前に別の圧縮が重なっていて、取り出せません")
    if last in ("/JPXDecode", "/JBIG2Decode"):
        raise CcittError(f"{image_filters[last]} の画像は取り出せません")
    if last in ("/DCTDecode", "/DCT"):
        return "jpg", bytes(stream._data), "JPEG"
    if last in ("/CCITTFaxDecode", "/CCF"):
        p = parms[-1] or {}
        k = int(p.get("/K", 0))
        columns = int(p.get("/Columns", 1728))
        rows_hint = int(p.get("/Rows", height) or height)
        black_is_1 = bool(p.get("/BlackIs1", False))
        align = bool(p.get("/EncodedByteAlign", False))
        rows = decode_ccitt(bytes(stream._data), columns, rows_hint, k=k, byte_align=align)
        # 展開した値は 1 = 黒の連なり。画面の黒 = 黒の連なり ^ BlackIs1 ^ Decode の反転 (PDF では、値 0 が黒・マスクの塗り)。
        # PNG のグレー 1 ビットは 0 = 黒なので、画面の黒を 0 にする
        invert = not (black_is_1 ^ _decode_inverted(stream))
        packed = [_pack_bits(row[:width] + [0] * max(0, width - len(row)), invert=invert) for row in rows[:height]]
        kind = "CCITT G4" if k < 0 else ("CCITT G3 (2D)" if k > 0 else "CCITT G3")
        return "png", png_bytes(width, len(packed), 0, 1, packed), kind
    data = stream.get_data()
    if stream.get("/ImageMask"):
        rows = [data[y * ((width + 7) // 8):(y + 1) * ((width + 7) // 8)] for y in range(height)]
        invert = _decode_inverted(stream)  # 既定: 0 = 塗る (黒)
        rows = [bytes(255 - b for b in r) for r in rows] if invert else rows
        return "png", png_bytes(width, height, 0, 1, rows), "マスク"
    bpc = int(stream.get("/BitsPerComponent", 8))
    return "png", raw_to_png(data, width, height, bpc, stream.get("/ColorSpace"), _decode_inverted(stream)), (last.lstrip("/") or "圧縮なし")


def _walk_images(resources: Any, depth: int, seen: set[int]) -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []
    resources = resources.get_object() if hasattr(resources, "get_object") else resources
    if not resources or depth > 4:
        return found
    xobjects = resources.get("/XObject")
    xobjects = xobjects.get_object() if hasattr(xobjects, "get_object") else xobjects
    if not xobjects:
        return found
    for key in xobjects:
        ref = xobjects[key]
        obj = ref.get_object()
        ident = getattr(ref, "idnum", None) or id(obj)
        if ident in seen:
            continue
        seen.add(ident)
        subtype = _name(obj.get("/Subtype"))
        if subtype == "/Image":
            found.append((str(key).lstrip("/"), obj))
        elif subtype == "/Form":
            found += _walk_images(obj.get("/Resources"), depth + 1, seen)
    return found


def extract(reader: Any, pages: list[int], max_images: int = 200) -> Extraction:
    result = Extraction()
    for number in pages:
        page = reader.pages[number - 1]
        images = _walk_images(page.get("/Resources"), 0, set())
        if not images:
            result.no_image_pages.append(number)
            continue
        for name, obj in images:
            if len(result.images) >= max_images:
                result.unsupported.append((number, f"画像が {max_images} 枚を超えたので、ここで止めました"))
                return result
            width, height = int(obj.get("/Width", 0)), int(obj.get("/Height", 0))
            if min(width, height) < MIN_SIDE:
                result.skipped_small += 1
                continue
            try:
                ext, data, kind = image_from_xobject(obj)
            except CcittError as exc:
                result.unsupported.append((number, f"{name}: {exc}"))
                continue
            except Exception as exc:  # noqa: BLE001 - pypdf はさまざまな例外を出す。1 枚の失敗で止めない
                result.unsupported.append((number, f"{name}: 取り出しに失敗しました ({type(exc).__name__}: {exc})"))
                continue
            result.images.append(PageImage(number, name, ext, data, width, height, kind))
    return result
