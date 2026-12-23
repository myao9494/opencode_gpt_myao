"""メール (.msg / .eml / winmail.dat) と RTF の変換のテスト。本物の Outlook は使わず、mail_builder で組み立てる。

実行: python -m unittest discover -s skills/doc-convert/tests -v   (リポジトリのルートから)
"""
from __future__ import annotations

import datetime as dt
import io
import os
import sys
import tempfile
import unittest
import unittest.mock
from email.message import EmailMessage
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import convert_cli as cli  # noqa: E402
import convert_core as core  # noqa: E402
import convert_mail as mail  # noqa: E402
import mail_builder as mb  # noqa: E402

SENT = dt.datetime(2026, 11, 30, 1, 15, tzinfo=dt.timezone.utc)
RTF_JA = (rb"{\rtf1\ansi\ansicpg932\deff0{\fonttbl{\f0\fnil\fcharset128 MS Gothic;}}"
          rb"\pard\plain \'8c\'a9\'90\'cf\'82\'e8\'82\'cc\'8c\'8f\'82\'c5\'82\'b7\'81\'42\par "
          rb"\'95\\\'8e\'a6\'82\'b5\'82\'dc\'82\'b7\par }")  # 見積りの件です。 / 表示します (表 = 0x95 0x5C の 2 バイト目は \\ )
RTF_FROMHTML = (rb"{\rtf1\ansi\ansicpg1252\fromhtml1 \deff0{\fonttbl{\f0\fswiss Arial;}}"
                rb"{\*\htmltag19 <html>}{\*\htmltag34 <body>}\htmlrtf {\htmlrtf0 "
                rb"{\*\htmltag84 <p>}Hello \u12371?\u12435?\u12395?\u12385?\u12399?{\*\htmltag244 </p>}"
                rb"{\*\htmltag0 <table><tr><td>}A1{\*\htmltag0 </td><td>}B1{\*\htmltag0 </td></tr><tr><td>}A2{\*\htmltag0 </td><td>}B2{\*\htmltag0 </td></tr></table>}"
                rb"\htmlrtf }\htmlrtf0 {\*\htmltag42 </body>}{\*\htmltag27 </html>}}")


def simple_msg(**overrides: object) -> bytes:
    props = [
        (0x0037, mb.PT_UNICODE, overrides.get("subject", "見積りの件")),
        (0x0C1A, mb.PT_UNICODE, "山田 太郎"),
        (0x5D01, mb.PT_UNICODE, "yamada@example.com"),
        (0x0039, mb.PT_SYSTIME, SENT),
        (0x001A, mb.PT_UNICODE, "IPM.Note"),
    ]
    props += overrides.get("extra", [])  # type: ignore[operator]
    recipients = [
        [(0x3001, mb.PT_UNICODE, "佐藤 花子"), (0x39FE, mb.PT_UNICODE, "sato@example.com"), (0x0C15, mb.PT_LONG, 1)],
        [(0x3001, mb.PT_UNICODE, "鈴木 一郎"), (0x3003, mb.PT_UNICODE, "/O=EXCHANGE/CN=SUZUKI"), (0x0C15, mb.PT_LONG, 2)],
    ]
    return mb.build_msg(props, recipients, overrides.get("attachments", []))  # type: ignore[arg-type]


class Workspace(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, name: str, data: bytes | str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
        return path

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=self.root, config_path=self.root / "none.json")
        return code, out.getvalue(), err.getvalue()


class MsgTest(Workspace):
    def convert(self, data: bytes, name: str = "a.msg") -> core.Result:
        return core.convert_file(self.write(name, data))

    def test_text_body_and_headers(self) -> None:
        result = self.convert(simple_msg(extra=[(0x1000, mb.PT_UNICODE, "お世話になっております。\n# 1 番の件\nよろしくお願いします。")]))
        md = result.markdown
        self.assertEqual(result.kind, "msg")
        self.assertIn("# 見積りの件", md)
        self.assertIn("- 差出人: 山田 太郎 <yamada@example.com>", md)
        self.assertIn("- 宛先: 佐藤 花子 <sato@example.com>", md)
        self.assertIn("- CC: 鈴木 一郎", md)  # Exchange の内部アドレスは出さない
        self.assertNotIn("/O=EXCHANGE", md)
        self.assertRegex(md, r"- 日時: 2026-11-30 \d\d:15 .*\(送信\)")
        self.assertIn("- 本文の形式: テキスト", md)
        self.assertIn("お世話になっております。", md)
        self.assertIn("\\# 1 番の件", md)  # 本文の # は見出しにしない
        self.assertEqual([h for _, h in core.outline(md)], ["# 見積りの件", "## 本文"])

    def test_html_table_is_markdown(self) -> None:
        html = "<html><head><meta charset=shift_jis><style>p{}</style></head><body><p>下記のとおりです。</p>" \
               "<table><tr><th>品名</th><th>数量</th></tr><tr><td>ボルト<o:p></o:p></td><td>10</td></tr>" \
               "<tr><td colspan=2>合計 | 10</td></tr></table><p><a href='https://example.com/x'>資料</a></p></body></html>"
        md = self.convert(simple_msg(extra=[(0x1000, mb.PT_UNICODE, "品名 数量 ボルト 10"),
                                            (0x1013, mb.PT_BINARY, html.encode("cp932"))])).markdown
        self.assertIn("- 本文の形式: HTML", md)
        self.assertIn("| 品名 | 数量 |", md)
        self.assertIn("| ボルト | 10 |", md)
        self.assertIn("| 合計 \\| 10 |  |", md)
        self.assertIn("[資料](https://example.com/x)", md)
        self.assertNotIn("p{}", md)

    def test_rtf_only_compressed(self) -> None:
        result = self.convert(simple_msg(extra=[(0x1009, mb.PT_BINARY, mb.lzfu_compress(RTF_JA))]))
        self.assertIn("- 本文の形式: RTF", result.markdown)
        self.assertIn("見積りの件です。", result.markdown)
        self.assertIn("表示します", result.markdown)
        self.assertTrue(any("RTF から変換" in n for n in result.notes))

    def test_rtf_from_html(self) -> None:
        md = self.convert(simple_msg(extra=[(0x1009, mb.PT_BINARY, mb.mela(RTF_FROMHTML))])).markdown
        self.assertIn("- 本文の形式: RTF (HTML から作られたもの)", md)
        self.assertIn("Hello こんにちは", md)
        self.assertIn("| A1 | B1 |", md)
        self.assertIn("| A2 | B2 |", md)

    def test_string8_with_wrong_codepage(self) -> None:
        props = [(0x0037, mb.PT_STRING8, "文字化けしない件名".encode("cp932")), (0x3FFD, mb.PT_LONG, 1252),
                 (0x1000, mb.PT_STRING8, "本文です".encode("cp932"))]
        md = self.convert(mb.build_msg(props)).markdown
        self.assertIn("# 文字化けしない件名", md)
        self.assertIn("本文です", md)

    def test_string8_western(self) -> None:
        props = [(0x0037, mb.PT_STRING8, "Café menu".encode("cp1252")), (0x3FFD, mb.PT_LONG, 1252)]
        self.assertIn("# Café menu", self.convert(mb.build_msg(props)).markdown)

    def test_attachments_and_embedded_message(self) -> None:
        inner = mb.message_tree([(0x0037, mb.PT_UNICODE, "元のメール"), (0x1000, mb.PT_UNICODE, "転送された本文")], embedded=True)
        attachments = [
            {"props": [(0x3707, mb.PT_UNICODE, "見積.xlsx"), (0x3705, mb.PT_LONG, 1), (0x3701, mb.PT_BINARY, b"PK" + b"x" * 5000)]},
            {"props": [(0x3707, mb.PT_UNICODE, "image001.png"), (0x3712, mb.PT_UNICODE, "image001.png@01DA"),
                       (0x3705, mb.PT_LONG, 1), (0x3701, mb.PT_BINARY, b"\x89PNG....")]},
            {"props": [(0x3001, mb.PT_UNICODE, "元のメール"), (0x3705, mb.PT_LONG, 5)], "message": inner},
        ]
        html = b"<html><body><p>see</p><img src=\"cid:image001.png@01DA\"></body></html>"
        result = self.convert(simple_msg(extra=[(0x1013, mb.PT_BINARY, html)], attachments=attachments))
        md = result.markdown
        self.assertIn("[画像: image001.png]", md)
        self.assertIn("| 1 | 見積.xlsx | 4.9 KB |  |", md)
        self.assertIn("| 2 | image001.png | 8 バイト | 本文の画像 |", md)
        self.assertIn("| 3 | 元のメール | - | 添付のメール (下に変換した) |", md)
        self.assertIn("## 添付3のメール: 元のメール", md)
        self.assertIn("### 本文", md)
        self.assertIn("転送された本文", md)
        self.assertEqual(result.units, 2)
        self.assertEqual([n for n, _ in result.files], ["見積.xlsx", "image001.png"])
        self.assertTrue(any("添付ファイル 1 個の中身は変換していません" in n for n in result.notes))

    def test_winmail_dat_inside_msg(self) -> None:
        tnef = mb.build_tnef("件名".encode("cp932"), [(0x1000, mb.PT_UNICODE, "TNEF の本文")], [("報告書.docx", b"PK-docx")])
        attachments = [{"props": [(0x3707, mb.PT_UNICODE, "winmail.dat"), (0x3705, mb.PT_LONG, 1), (0x3701, mb.PT_BINARY, tnef)]}]
        result = self.convert(simple_msg(attachments=attachments))
        self.assertIn("TNEF の本文", result.markdown)  # 本文が無いので、winmail.dat の本文を使う
        self.assertIn("| 2 | 報告書.docx | 7 バイト | winmail.dat の中 |", result.markdown)
        self.assertEqual([n for n, _ in result.files], ["報告書.docx"])

    def test_info(self) -> None:
        lines = core.inspect_file(self.write("a.msg", simple_msg(extra=[(0x1000, mb.PT_UNICODE, "本文")])))
        self.assertIn("件名: 見積りの件", lines)
        self.assertIn("差出人: 山田 太郎 <yamada@example.com>", lines)

    def test_broken_files(self) -> None:
        with self.assertRaisesRegex(core.ConvertError, "開けません"):
            self.convert(b"not a msg" * 100)
        data = bytearray(simple_msg())
        data[0x30:0x34] = b"\xff\xff\xff\x00"  # ディレクトリの場所を壊す
        with self.assertRaises(core.ConvertError):
            self.convert(bytes(data))
        with self.assertRaisesRegex(core.ConvertError, "winmail.dat"):
            core.convert_file(self.write("other.dat", b"plain data" * 10))


class TnefAndEmlTest(Workspace):
    def test_winmail_dat_file(self) -> None:
        tnef = mb.build_tnef("会議の件".encode("cp932"), [(0x1009, mb.PT_BINARY, mb.lzfu_compress(RTF_JA))], [("a.pdf", b"%PDF-1.4")])
        result = core.convert_file(self.write("winmail.dat", tnef))
        self.assertEqual(result.kind, "winmail.dat")
        self.assertIn("# 会議の件", result.markdown)
        self.assertIn("見積りの件です。", result.markdown)
        self.assertEqual(result.files, [("a.pdf", b"%PDF-1.4")])

    def test_eml(self) -> None:
        inner = EmailMessage()
        inner["Subject"] = "転送元"
        inner.set_content("元の本文")
        message = EmailMessage()
        message["Subject"] = "定例会のご案内"
        message["From"] = "田中 <tanaka@example.com>"
        message["To"] = "all@example.com"
        message["Date"] = "Mon, 30 Nov 2026 10:15:00 +0900"
        message.set_content("来週の定例会です。", charset="iso-2022-jp")
        message.add_attachment(b"PK-xlsx", maintype="application", subtype="octet-stream", filename="議事次第.xlsx")
        message.add_attachment(inner)
        result = core.convert_file(self.write("a.eml", message.as_bytes()))
        md = result.markdown
        self.assertIn("# 定例会のご案内", md)
        self.assertIn("- 差出人: 田中 <tanaka@example.com>", md)
        self.assertIn("来週の定例会です。", md)
        self.assertIn("| 1 | 議事次第.xlsx | 7 バイト |  |", md)
        self.assertIn("## 添付2のメール: 転送元", md)
        self.assertIn("元の本文", md)
        self.assertEqual(result.files, [("議事次第.xlsx", b"PK-xlsx")])

    def test_eml_raw_shift_jis_header(self) -> None:
        raw = "Subject: 生のシフトJIS\r\nFrom: a@example.com\r\nContent-Type: text/plain; charset=shift_jis\r\n\r\n本文\r\n".encode("cp932")
        md = core.convert_file(self.write("b.eml", raw)).markdown
        self.assertIn("# 生のシフトJIS", md)
        self.assertIn("本文", md)


class RtfTest(Workspace):
    def test_rtf_file_with_table_and_unicode(self) -> None:
        rtf = (rb"{\rtf1\ansi\ansicpg932{\fonttbl{\f0\fcharset128 MS Mincho;}}{\header ignored header}"
               rb"\pard \'8c\'a9\'8f\'6f\'82\'b5\par # not heading\par"
               rb"\trowd\cellx1000\cellx2000\pard\intbl \'95\\\cell 10\cell\row"
               rb"\trowd\cellx1000\cellx2000\pard\intbl A|B\cell \uc1\u12354?\cell\row\pard after\par}")
        result = core.convert_file(self.write("a.rtf", rtf))
        md = result.markdown
        self.assertIn("見出し", md)
        self.assertIn("\\# not heading", md)
        self.assertIn("| 表 | 10 |", md)
        self.assertIn("| A\\|B | あ |", md)
        self.assertIn("after", md)
        self.assertNotIn("ignored header", md)

    def test_not_rtf(self) -> None:
        with self.assertRaisesRegex(core.ConvertError, "RTF"):
            core.convert_file(self.write("a.rtf", b"hello"))


class CompressionAndHtmlTest(unittest.TestCase):
    def test_lzfu_round_trip(self) -> None:
        for raw in (b"{\\rtf1 abc}", b"{\\rtf1\\ansi " + b"abcabcabc" * 400 + b"\\par}", bytes(range(256)) * 20, RTF_JA):
            self.assertEqual(mail.decompress_rtf(mb.lzfu_compress(raw)), raw)
        self.assertEqual(mail.decompress_rtf(mb.mela(b"{\\rtf1 x}")), b"{\\rtf1 x}")
        with self.assertRaises(mail.MailError):
            mail.decompress_rtf(b"\x00" * 16)

    def test_nested_and_layout_tables(self) -> None:
        html = "<table><tr><td><table><tr><td>a</td><td>b</td></tr><tr><td>1</td><td>2</td></tr></table></td></tr></table>" \
               "<table><tr><td rowspan=2>x</td><td>y</td></tr><tr><td>z</td></tr></table>"
        text, _ = mail.html_to_markdown(html)
        self.assertIn("| a | b |\n| --- | --- |\n| 1 | 2 |", text)
        self.assertIn("| x | y |\n| --- | --- |\n|  | z |", text)

    def test_recover_garbled(self) -> None:
        raw = "日本語の件名".encode("cp932")  # 1252 で読んだもの (未定義のバイトは C1 の制御文字になる)
        garbled = "".join(bytes([b]).decode("cp1252", errors="ignore") or chr(b) for b in raw)
        self.assertEqual(mail.recover_if_garbled(garbled), "日本語の件名")
        self.assertEqual(mail.recover_if_garbled("plain English"), "plain English")


class WesternTextTest(Workspace):
    """英文のメールの「’」「“ ”」「–」は、Shift-JIS として読むと漢字になる (’s = 痴、’t = 稚)。欧文として自然なら、欧文のまま読む。"""

    ENGLISH = ("It’s John’s drawing.", "I don’t think we’ll need it. They’re ready.", "The users’ parts don’t fit.", "It’s–well–urgent… “Ready” for review",
               "The tolerance is ±0.1 mm at 45°.", "Müller’s café – São Paulo", "• Item 1\n• Item 2", "<p>“It’s ready”</p>",
               "I’m sure he’d say ‘yes’.", "word—word and 10–20", "25 mm², 5 kN·m, 3 × 4, ½ inch", "© 2026 ACME®", "¥1,000 or €100", "crème brûlée")
    JAPANESE = ("お世話になっております。", "見積りの件", "図.pdf", "本品", "品目", "大", "中", "会議", "山田", "A社", "ABC 株式会社", "日本語の件名", "電話番号", "確認中…。“重要”です", "10±0.1 mm の寸法",
                "Excel用", "AI用 Markdown用", "MAP 店", "PC 土", "ABC地")
    HALF_KANA = ("NCﾌﾟﾛ", "･Item A")  # 半角カナだけの文字列は、1252 と書かれていれば欧文と区別できない。記載がなければ日本語で読む

    def test_欧文は_文字コードの書き方によらず欧文のまま(self) -> None:
        for text in self.ENGLISH:
            for label, got in (("1252 の記載", mail.decode_ansi(text.encode("cp1252"), 1252)), ("記載なし", mail.decode_ansi(text.encode("cp1252"), None)),
                               ("記載なし (本文)", mail.decode_best_effort(text.encode("cp1252"))), ("UTF-8 で記載なし", mail.decode_best_effort(text.encode("utf-8"))),
                               ("正しく読めたもの", mail.recover_if_garbled(text))):
                self.assertEqual(got, text, label)

    def test_日本語を1252と誤って書いたものは_これまでどおり日本語で読む(self) -> None:
        for text in self.JAPANESE:
            raw = text.encode("cp932")
            self.assertEqual(mail.decode_ansi(raw, 1252), text)
            self.assertEqual(mail.decode_best_effort(raw), text)
            garbled = "".join(bytes([b]).decode("cp1252", errors="ignore") or chr(b) for b in raw)
            self.assertEqual(mail.recover_if_garbled(garbled), text)
            self.assertEqual(mail.decode_best_effort(text.encode("utf-8")), text)
        for text in self.HALF_KANA:
            self.assertEqual(mail.decode_best_effort(text.encode("cp932")), text)

    def test_英文のemlを変換しても_漢字にならない(self) -> None:
        body = "It’s John’s drawing. We don’t need the supplier’s part.\r\n"
        head = ('From: John <john@example.com>\r\nTo: taro@example.co.jp\r\nSubject: Drawing\r\nMIME-Version: 1.0\r\n'
                'Content-Type: text/plain; charset="windows-1252"\r\nContent-Transfer-Encoding: 8bit\r\n\r\n')
        (self.root / "en.eml").write_bytes(head.encode("ascii") + body.encode("cp1252"))
        self.run_cli("convert", "en.eml")
        text = next((self.root / ".handoff" / "converted").glob("en.eml*.md")).read_text(encoding="utf-8")
        self.assertIn("It’s John’s drawing. We don’t need the supplier’s part.", text)


class RadicalTest(unittest.TestCase):
    def test_PDFの部首の文字を普通の漢字に直す(self) -> None:
        text, count = core.fix_radicals("受\u2f0a検査 項\u2f6c 普通の入と目")
        self.assertEqual(text, "受入検査 項目 普通の入と目")
        self.assertEqual(count, 2)
        self.assertEqual(core.fix_radicals("そのまま"), ("そのまま", 0))


class CliTest(Workspace):
    def msg_with_attachment(self) -> bytes:
        attachments = [{"props": [(0x3707, mb.PT_UNICODE, "../見積:最終.xlsx"), (0x3705, mb.PT_LONG, 1), (0x3701, mb.PT_BINARY, b"PK1")]},
                       {"props": [(0x3707, mb.PT_UNICODE, "見積:最終.xlsx"), (0x3705, mb.PT_LONG, 1), (0x3701, mb.PT_BINARY, b"PK2")]}]
        return simple_msg(extra=[(0x1000, mb.PT_UNICODE, "本文")], attachments=attachments)

    def test_convert_without_attachments(self) -> None:
        self.write("mail/a.msg", self.msg_with_attachment())
        code, out, err = self.run_cli("convert", "mail/a.msg")
        self.assertEqual(code, 0, err)
        self.assertIn("変換しました: .handoff/converted/a.msg.md", out)
        self.assertIn("添付: 2 個 (取り出すには --attachments)", out)
        self.assertIn("種類: msg / 1 通", out)
        self.assertFalse((self.root / ".handoff/converted/a.msg_添付").exists())

    def test_convert_with_attachments(self) -> None:
        self.write("a.msg", self.msg_with_attachment())
        code, out, err = self.run_cli("convert", "a.msg", "--attachments")
        self.assertEqual(code, 0, err)
        folder = self.root / ".handoff/converted/a.msg_添付"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["_見積_最終.xlsx", "見積_最終.xlsx"])
        self.assertIn("  .handoff/converted/a.msg_添付/見積_最終.xlsx", out)
        self.assertNotIn("--attachments で取り出し", out)
        code, out, _ = self.run_cli("convert", "a.msg", "--attachments")  # 2 回目は別のフォルダ
        self.assertTrue((self.root / ".handoff/converted/a.msg_2_添付").is_dir())

    def test_links(self) -> None:
        vault = self.root
        (vault / ".obsidian").mkdir()
        self.write("01_data/2026/a.msg", simple_msg())
        self.write("01_data/2026/sub/c.pdf", b"%PDF")
        self.write("資料/b.xlsx", b"PK")
        self.write("01_data/2026/d.png", b"png")
        self.write("01_data/2026/図.excalidraw.md", "x")
        abs_doc = self.write("外/e.docx", b"PK")
        note = self.write("01_data/2026/note.md", (
            "![[a.msg]] と [[b.xlsx|見積]] と [資料](sub/c.pdf) と ![[d.png|200]] と ![[図.excalidraw]]\n"
            f"[[古い.xls]] と [[ノート]] と [x](file:///{abs_doc.as_posix().lstrip('/').replace(' ', '%20')}) と [[無い.msg]] と [w](https://x/y.pdf)\n"))
        code, out, err = self.run_cli("links", str(note))
        self.assertEqual(code, 0, err)
        self.assertIn("文書 (doc-convert の convert で読む):", out)
        self.assertIn("  a.msg: 01_data/2026/a.msg", out)
        self.assertIn("  b.xlsx: 資料/b.xlsx", out)
        self.assertIn("  sub/c.pdf: 01_data/2026/sub/c.pdf", out)
        self.assertIn("  無い.msg: 見つかりません", out)
        self.assertIn(f"e.docx: 外/e.docx", out)
        self.assertIn("  d.png: 01_data/2026/d.png", out)
        self.assertIn("  図.excalidraw.md: 01_data/2026/図.excalidraw.md", out)
        self.assertIn("古い形式", out)
        self.assertIn("リンク切れ 3 個 (ユーザーに報告する。直すのはユーザーなので、自分では直さない):", out)
        self.assertIn("  2 行目: [[ノート]]\n", out)
        self.assertIn("  2 行目: [[無い.msg]]\n", out)
        self.assertIn("Web の上のファイル (browser-session の download <URL> で保存し", out)
        self.assertIn("  https://x/y.pdf\n", out)

    def test_broken_links(self) -> None:
        (self.root / ".obsidian").mkdir()
        self.write("01_data/a/既存のノート.md", "x")
        self.write("01_data/a/図面.dwg", b"cad")
        self.write("01_data/b/v1.2 メモ.md", "x")
        note = self.write("01_data/a/打合せ.md", (
            "# 打合せ\n[[既存のノート]] と [[既存のノート#見出し|別名]] と [[消えたノート]]\n"
            "![[図面.dwg]] と [[古い図面.dwg]] と [[v1.2 メモ]]\n"
            "[相対](../b/v1.2%20メモ.md) と [切れた相対](../b/無い.md) と [見出し](#打合せ) と [Web](https://x/y)\n"
            "```\n[[コードの中.md]]\n```\n`[[インライン.md]]`\n"
            "[共有](file:///Volumes/共有/消えた.xlsx)\n"))
        # この PC の app-ecosystem/config.local.json（files のポートを変えていることがある）を読まず、既定の URL で確かめる
        with unittest.mock.patch.object(cli, "SKILL_DIR", self.root / "skills" / "doc-convert"):
            code, out, err = self.run_cli("links", str(note))
        self.assertEqual(code, 0, err)
        broken = out.split("リンク切れ 4 個", 1)[1]
        for line in ("  2 行目: [[消えたノート]]", "  3 行目: [[古い図面.dwg]]", "  4 行目: ../b/無い.md", "  9 行目: /Volumes/共有/消えた.xlsx"):
            self.assertIn(line + "\n", broken)
        for name in ("既存のノート", "[[図面.dwg]]", "v1.2", "コードの中", "インライン", "#打合せ", "https://x/y"):
            self.assertNotIn(name, broken)
        self.assertIn("ノートを開く (ファイルマネージャー): http://127.0.0.1:8001/?path=", out)
        self.assertIn("&open_file=" + __import__("urllib.parse").parse.quote(str(note), safe="") + "&open_mode=web", out)

    def test_no_broken_links(self) -> None:
        self.write("a.md", "x")
        note = self.write("b.md", "[[a]] だけ\n")
        _, out, _ = self.run_cli("links", str(note))
        self.assertIn("リンク切れ: なし", out)
        empty = self.write("c.md", "リンクなし\n")
        _, out, _ = self.run_cli("links", str(empty))
        self.assertIn("リンク切れ: なし", out)

    def test_files_url_from_ecosystem_config(self) -> None:
        config = cli.SKILL_DIR.parent / "app-ecosystem" / "config.local.json"
        with unittest.mock.patch.object(cli, "SKILL_DIR", self.root / "skills" / "doc-convert"):
            self.write("skills/app-ecosystem/config.local.json", '{"apps": {"files": "http://127.0.0.1:9101/"}}')
            self.assertEqual(cli.files_base_url(), "http://127.0.0.1:9101")
            self.write("skills/app-ecosystem/config.local.json", '{"apps": {"files": "http://evil.example/"}}')
            self.assertEqual(cli.files_base_url(), "http://127.0.0.1:8001")  # この PC の URL だけ
        self.assertTrue(config.parent.is_dir())

    def test_links_web(self) -> None:
        note = self.write("note.md", (
            "社内の [手順](https://intra.example/wiki/手順?id=1) と <https://intra.example/a>、"
            "本文の https://intra.example/b。と http://intra.example/c)\n"
            "[規程](https://intra.example/files/%E8%A6%8F%E7%A8%8B.pdf) と ![図](https://intra.example/x.png)\n"
            "`https://code.example/x` と\n```\nhttps://code.example/y\n```\n[メール](mailto:a@example.com) と [[社内のノート]]\n"))
        code, out, err = self.run_cli("links", str(note))
        self.assertEqual(code, 0, err)
        web = out.split("Web のページ", 1)[1].split("Web の上のファイル", 1)[0]
        for url in ("https://intra.example/wiki/手順?id=1", "https://intra.example/a", "https://intra.example/b",
                    "http://intra.example/c", "https://intra.example/x.png"):
            self.assertIn(f"  {url}\n", web)
        self.assertIn("スキル browser-session で open → text で読む。ログインは人に頼む", out)
        self.assertIn("  https://intra.example/files/%E8%A6%8F%E7%A8%8B.pdf\n", out.split("Web の上のファイル", 1)[1])
        self.assertIn("webfetch など) ではなく、スキル browser-session で読む", out)
        self.assertNotIn("code.example", out)
        self.assertNotIn("mailto", out)
        self.assertNotIn("見つかりません", out)  # Web のリンクは Vault の中を探さない

    def test_links_without_web(self) -> None:
        note = self.write("note.md", "![[無い.xlsx]]\n")
        _, out, _ = self.run_cli("links", str(note))
        self.assertNotIn("browser-session", out)

    def test_links_outside_scope(self) -> None:
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        outside = Path(os.path.realpath(other.name)) / "x.msg"
        outside.write_bytes(b"x")
        note = self.write("note.md", f"[x](file:///{outside.as_posix().lstrip('/')})\n")
        code, out, _ = self.run_cli("links", str(note))
        self.assertEqual(code, 0)
        self.assertIn("(読んでよい場所の外。読めない)", out)

    def test_file_url_path(self) -> None:
        self.assertEqual(cli.file_url_path("file:///C:/Docs/a.xlsx"), "C:/Docs/a.xlsx")
        self.assertEqual(cli.file_url_path("file:///Users/a/b.pdf"), "/Users/a/b.pdf")
        self.assertEqual(cli.file_url_path("file://server/share/a.msg"), "//server/share/a.msg")
        # Windows で as_posix() に file:// を付けただけの形 (スラッシュが 2 つ)。C: はサーバー名ではなくドライブ
        self.assertEqual(cli.file_url_path("file://C:/Docs/a.xlsx"), "C:/Docs/a.xlsx")
        self.assertEqual(cli.file_url_path("file:////server/share/a.msg"), "//server/share/a.msg")


if __name__ == "__main__":
    unittest.main()
