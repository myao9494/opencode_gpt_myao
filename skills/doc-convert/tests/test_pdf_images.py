"""PDF のページの画像を取り出す (images) のテスト。

CCITT の符号は、libtiff (tiffcp -c g4 / g3:1d) で圧縮した本物のデータを使う (2026-12-04 に作成。
同じ日に、幅 9〜3,000 の画像で、G4・G3 1D・G3 2D・埋め草ありの全部が、libtiff の圧縮と完全に一致することを確かめた)。
PDF のテストは pypdf があるときだけ動く (無ければ飛ばす)。
"""
from __future__ import annotations

import base64
import io
import shutil
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import convert_cli as cli  # noqa: E402
import pdf_images as pi  # noqa: E402

W, H = 80, 60
G4 = base64.b64decode("JqB4L/J7nvgiPe37ft+37ft+37ft+37ft+37ft+ZphmbM2Zsz////v/8TbMRdmbM2Zv9v//Y//NGgR9mbM3/f/9/+ipl4RzLmXM//3//3/8TbBI4zNmb/giPf/7f/mjM2wZmzN/7///+iplzLdmGZsz/ERbER9v2/b9v2/b9v2/b9v2/b9v2/b9viPwAQAQ=")
G3_1D = base64.b64decode("ABNQPBcAE1A8FwATUDwXABNT3OABNS38ACaw9voAE1nt5AAmtFu4AE1rtxAAmtlt4AE1utjwAJrfbNYAE1pxpAAmtSM4AE1jxlAAmsiS4AE1iJKgATWDluABNbSWoAE1tZZgATWqliABNaam5ubm5/wAJrTU3Nzc3P+ABNaamfubm5/wAJrBuJ3Nzc3SABNYN3Dubm5ukACawbwc3NzdIAE1qOZ+5ubDgATWo5lzm5sOABNajmPHNzYcACa01N4Obm5/wAJrTU3xTc3P+ABNaam/Obm5/wAJrBuY8c3N0gATWDc2PW5ubpAAmsG5t6HNzdIAE1qOb85ubDgATWo5ubm5sOABNajm5ubmw4AE1pqbm3oc3P+ABNYVhSABNYWhOABNYXhKABNYohuABNYphqABNYqgOABNYrgKABNYsjEACaxbJIAE1gSJwAJrAsrgATWCpRAAmsFwSABNZSgcACaynF4AE1lSEQAJrKsMgATUDwXABNQPBcAE1A8FwA==")


def pattern(x: int, y: int) -> int:
    """1 = 黒。枠と斜線と、文字のような模様 (フィクスチャを作ったときと同じ)。"""
    return int(x < 3 or x >= W - 3 or y < 3 or y >= H - 3 or abs(x - y) < 2 or (20 < y < 40 and 10 < x < 70 and (x // 4 + y // 3) % 3 == 0))


EXPECTED = [[pattern(x, y) for x in range(W)] for y in range(H)]


def png_pixels(data: bytes) -> tuple[int, int, int, int, list[bytes]]:
    """作った PNG を読み戻す (フィルター 0 だけ)。(幅, 高さ, 色の種類, ビット数, 行)。"""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, header = 8, b"", None
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + length]
        if zlib.crc32(kind + body) & 0xFFFFFFFF != struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])[0]:
            raise AssertionError("CRC が合いません")
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    width, height, depth, color = header[0], header[1], header[2], header[3]
    channels = {0: 1, 2: 3, 3: 1}[color]
    stride = (width * channels * depth + 7) // 8
    raw = zlib.decompress(idat)
    rows = []
    for y in range(height):
        line = raw[y * (stride + 1):(y + 1) * (stride + 1)]
        assert line[0] == 0
        rows.append(line[1:])
    return width, height, color, depth, rows


def bit(row: bytes, x: int) -> int:
    return (row[x >> 3] >> (7 - (x & 7))) & 1


class CcittTests(unittest.TestCase):
    def test_libtiffのG4を展開できる(self) -> None:
        self.assertEqual(pi.decode_ccitt(G4, W, H, k=-1), EXPECTED)

    def test_libtiffのG3_1Dを展開できる(self) -> None:
        self.assertEqual(pi.decode_ccitt(G3_1D, W, H, k=0), EXPECTED)

    def test_行数が分からなくても終わりまで読む(self) -> None:
        self.assertEqual(pi.decode_ccitt(G4, W, 0, k=-1)[:H], EXPECTED)

    def test_壊れたデータは例外(self) -> None:
        with self.assertRaises(pi.CcittError):
            pi.decode_ccitt(b"\x00\x00\x00\x00\x00\x00", W, H, k=-1)
        with self.assertRaises(pi.CcittError):
            pi.decode_ccitt(G4, 0, H, k=-1)

    def test_PNGは黒が0(self) -> None:
        packed = [pi._pack_bits(row, invert=True) for row in EXPECTED]
        width, height, color, depth, rows = png_pixels(pi.png_bytes(W, H, 0, 1, packed))
        self.assertEqual((width, height, color, depth), (W, H, 0, 1))
        self.assertEqual(bit(rows[0], 0), 0, "枠は黒 (0)")
        self.assertEqual(bit(rows[10], 40), 1, "中は白 (1)")


# ---------------------------------------------------------------- PDF を作る

def make_pdf(pages: list[list[tuple[str, bytes]]], form_page: int | None = None) -> bytes:
    """pages: ページごとの画像 [(辞書の中身, データ)]。form_page のページは、画像を Form XObject の中に入れる。"""
    objects: list[bytes] = [b"", b""]  # 1: Catalog, 2: Pages

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    def stream(head: str, data: bytes) -> bytes:
        return f"<< {head} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    kids = []
    for index, images in enumerate(pages, start=1):
        names = []
        refs = []
        for number, (head, data) in enumerate(images, start=1):
            refs.append(add(stream(f"/Type /XObject /Subtype /Image {head}", data)))
            names.append(f"Im{number}")
        if form_page == index:
            inner = " ".join(f"/{n} {r} 0 R" for n, r in zip(names, refs))
            form = add(stream(f"/Type /XObject /Subtype /Form /BBox [0 0 300 200] /Resources << /XObject << {inner} >> >>", b"q 100 0 0 100 0 0 cm /Im1 Do Q"))
            xobjects = f"/Fm1 {form} 0 R"
            content = b"q /Fm1 Do Q"
        else:
            xobjects = " ".join(f"/{n} {r} 0 R" for n, r in zip(names, refs))
            content = b"".join(f"q 100 0 0 100 0 0 cm /{n} Do Q ".encode() for n in names) or f"BT /F1 12 Tf 20 100 Td (Text page {index}) Tj ET".encode()
        body = add(stream("", content))
        kids.append(add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents {body} 0 R /Resources << /Font << /F1 {font} 0 R >> /XObject << {xobjects} >> >> >>".encode()))
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
    out = b"%PDF-1.5\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start)
    return out


FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"JFIF-test" * 20 + b"\xff\xd9"
RGB = bytes(v for y in range(50) for x in range(60) for v in (x * 4, y * 5, 128))


try:
    import pypdf  # noqa: F401
    HAVE_PYPDF = True
except ImportError:
    HAVE_PYPDF = False


@unittest.skipUnless(HAVE_PYPDF, "pypdf が入っていない環境では PDF のテストを飛ばす")
class PdfImageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def write_pdf(self, pages: list[list[tuple[str, bytes]]], form_page: int | None = None) -> Path:
        path = self.tmp / "scan.pdf"
        path.write_bytes(make_pdf(pages, form_page))
        return path

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=self.tmp, config_path=self.tmp / "none.json")
        return code, out.getvalue(), err.getvalue()

    def sample_pages(self) -> list[list[tuple[str, bytes]]]:
        ccitt = f"/Width {W} /Height {H} /BitsPerComponent 1 /ColorSpace /DeviceGray /Filter /CCITTFaxDecode /DecodeParms << /K -1 /Columns {W} /Rows {H} >>"
        return [
            [],  # 1: 文字だけ
            [("/Width 600 /Height 800 /BitsPerComponent 8 /ColorSpace /DeviceRGB /Filter /DCTDecode", FAKE_JPEG)],  # 2: カラーのスキャン
            [(ccitt, G4)],  # 3: 白黒のスキャン
            [("/Width 60 /Height 50 /BitsPerComponent 8 /ColorSpace /DeviceRGB /Filter /FlateDecode", zlib.compress(RGB))],  # 4
            [("/Width 100 /Height 100 /BitsPerComponent 1 /ColorSpace /DeviceGray /Filter /JBIG2Decode", b"\x00" * 10)],  # 5
            [("/Width 10 /Height 10 /BitsPerComponent 8 /ColorSpace /DeviceGray", b"\x80" * 100)],  # 6: ロゴ
        ]

    def test_ページの画像を形式ごとに取り出す(self) -> None:
        self.write_pdf(self.sample_pages())
        code, out, err = self.run_cli("images", "scan.pdf")
        self.assertEqual(code, 0, err)
        folder = self.tmp / ".handoff" / "converted" / "scan.pdf_画像"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["p002_1.jpg", "p003_1.png", "p004_1.png"])
        self.assertTrue(out.rstrip().splitlines()[-1].startswith("検査: OK — 3 枚を読み直し"), out)
        self.assertEqual((folder / "p002_1.jpg").read_bytes(), FAKE_JPEG, "JPEG はそのまま")
        width, height, color, depth, rows = png_pixels((folder / "p003_1.png").read_bytes())
        self.assertEqual((width, height, color, depth), (W, H, 0, 1))
        for y in (0, 10, 30, H - 1):
            self.assertEqual([1 - bit(rows[y], x) for x in range(W)], EXPECTED[y], f"白黒の行 {y} (黒 = 0)")
        width, height, color, depth, rows = png_pixels((folder / "p004_1.png").read_bytes())
        self.assertEqual((width, height, color, depth), (60, 50, 2, 8))
        self.assertEqual(rows[10][5 * 3:5 * 3 + 3], bytes([20, 50, 128]))
        self.assertIn("ページ 3: .handoff/converted/scan.pdf_画像/p003_1.png (80×60、CCITT G4", out)
        self.assertIn("画像の無いページ: 1", out)
        self.assertIn("小さな画像 1 枚", out)
        self.assertIn("取り出せなかった: ページ 5: Im1: JBIG2 の画像は取り出せません", out)
        self.assertIn("画像 (PNG など) にしてもらう", out)

    def test_ページの指定と_もう一度取り出すと別のフォルダ(self) -> None:
        self.write_pdf(self.sample_pages())
        self.assertEqual(self.run_cli("images", "scan.pdf", "--pages", "3")[0], 0)
        code, out, _ = self.run_cli("images", "scan.pdf", "--pages", "3")
        self.assertEqual(code, 0)
        self.assertIn("scan.pdf_画像_2/p003_1.png", out)
        self.assertNotIn("p002", out)

    def test_画像の無いPDFは終了コード4(self) -> None:
        self.write_pdf([[], []])
        code, out, _ = self.run_cli("images", "scan.pdf")
        self.assertEqual(code, 4)
        self.assertIn("取り出せる画像はありませんでした", out)
        self.assertFalse((self.tmp / ".handoff" / "converted" / "scan.pdf_画像").exists())

    def test_BlackIs1とDecodeの反転と_Formの中の画像(self) -> None:
        ccitt = f"/Width {W} /Height {H} /BitsPerComponent 1 /ColorSpace /DeviceGray /Filter /CCITTFaxDecode /DecodeParms << /K -1 /Columns {W} /BlackIs1 true >> /Decode [1 0]"
        self.write_pdf([[(ccitt, G4)]], form_page=1)
        code, _, err = self.run_cli("images", "scan.pdf")
        self.assertEqual(code, 0, err)
        rows = png_pixels((self.tmp / ".handoff" / "converted" / "scan.pdf_画像" / "p001_1.png").read_bytes())[4]
        self.assertEqual(bit(rows[0], 0), 0, "BlackIs1 と Decode の反転が打ち消し合い、枠は黒のまま")

    def test_インデックスカラーとCMYK(self) -> None:
        palette = b"\xff\x00\x00\x00\x00\xff"
        indexed = f"/Width 50 /Height 50 /BitsPerComponent 8 /ColorSpace [/Indexed /DeviceRGB 1 <{palette.hex()}>] /Filter /FlateDecode"
        cmyk = "/Width 50 /Height 50 /BitsPerComponent 8 /ColorSpace /DeviceCMYK /Filter /FlateDecode"
        self.write_pdf([[(indexed, zlib.compress(bytes([0, 1] * 1250)))], [(cmyk, zlib.compress(bytes([0, 255, 255, 0] * 2500)))]])
        code, _, err = self.run_cli("images", "scan.pdf")
        self.assertEqual(code, 0, err)
        folder = self.tmp / ".handoff" / "converted" / "scan.pdf_画像"
        width, height, color, depth, rows = png_pixels((folder / "p001_1.png").read_bytes())
        self.assertEqual((color, depth, rows[0][:2]), (3, 8, b"\x00\x01"))
        width, height, color, depth, rows = png_pixels((folder / "p002_1.png").read_bytes())
        self.assertEqual((color, rows[0][:3]), (2, b"\xff\x00\x00"), "CMYK (0,255,255,0) は赤")

    def test_PDFでないものと_場所の外(self) -> None:
        (self.tmp / "a.png").write_bytes(b"x")
        code, _, err = self.run_cli("images", "a.png")
        self.assertEqual(code, 2)
        self.assertIn("images は PDF と Word・PowerPoint・Excel だけ", err)  # 1.10.0 から Office の画像も取り出す
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside)
        (outside / "b.pdf").write_bytes(make_pdf([[]]))
        self.assertEqual(self.run_cli("images", str(outside / "b.pdf"))[0], 3)

    def test_convertの注記がimagesを案内する(self) -> None:
        import convert_core as core
        path = self.write_pdf([[], [("/Width 600 /Height 800 /BitsPerComponent 8 /ColorSpace /DeviceRGB /Filter /DCTDecode", FAKE_JPEG)]])
        notes = core.convert_pdf(path, core.Options()).notes
        self.assertTrue(any("images --pages 2" in n for n in notes), notes)


if __name__ == "__main__":
    unittest.main()
