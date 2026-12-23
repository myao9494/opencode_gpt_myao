"""wiki_cli のテスト。実行: python -m unittest discover -s skills/llm-wiki/tests -v   (リポジトリのルートから)"""
from __future__ import annotations

import datetime as dt
import io
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import wiki_cli as cli  # noqa: E402

NOW = dt.datetime(2026, 12, 8, 10, 0, 0)
SOURCE = "---\ncreated: 2026-11-07 09:00:00\ntags:\n---\n\n# B 橋の点検\n\n点検の周期は「5 年に 1 回」とする。\n担当は保全課。\n"
BODY = """B 橋の点検の要点。

## 要点

- 周期は「5 年に 1 回」([[B橋点検]])。
- 担当の窓口は [[山田 太郎]]。

## 出典

- [[B橋点検]]
"""


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name) / "vault"
        (self.vault / ".obsidian").mkdir(parents=True)
        self.wiki = Path(tmp.name) / "config" / "opencode" / "wiki"  # 1.9.0: wiki はコンフィグの中に 1 つ (どのフォルダから呼んでも同じ)
        self.outside = Path(tmp.name) / "work"  # Vault ではない作業フォルダ
        self.outside.mkdir()
        old_env = os.environ.get(cli.WIKI_ENV)
        os.environ[cli.WIKI_ENV] = str(self.wiki)
        self.addCleanup(lambda: os.environ.pop(cli.WIKI_ENV, None) if old_env is None else os.environ.__setitem__(cli.WIKI_ENV, old_env))
        self.write("01_data/2026/11/07/B橋点検.md", SOURCE)
        self.people = Path(tmp.name) / "config" / "opencode" / "people"  # 1.13.0: 人物ノートはコンフィグの people/
        self.people.mkdir(parents=True)
        (self.people / "山田太郎.md").write_text("---\nname: 山田 太郎\n---\n\n# 山田 太郎\n", encoding="utf-8")
        old_people = os.environ.get("OPENCODE_PEOPLE_DIR")
        os.environ["OPENCODE_PEOPLE_DIR"] = str(self.people)
        self.addCleanup(lambda: os.environ.pop("OPENCODE_PEOPLE_DIR", None) if old_people is None else os.environ.__setitem__("OPENCODE_PEOPLE_DIR", old_people))
        self.write("99_knowledge/経費精算の締め日.md", "---\nai_generated: opencode\nai_reviewed: false\n---\n\n毎月 25 日。\n")
        self.write("10_summary/B橋点検_summary.md", "# 要約\n")
        self.write("01_data/AIのまとめ.md", "---\nai_generated: opencode\nai_reviewed: false\n---\n\nまとめ\n")
        old = (NOW - dt.timedelta(days=30)).timestamp()
        os.utime(self.vault / "01_data/2026/11/07/B橋点検.md", (old, old))

    def write(self, relative: str, text: str) -> Path:
        path = self.vault / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_cli(self, *argv: str, now: dt.datetime = NOW, cwd: Path | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=cwd or self.vault, now=now)
        return code, out.getvalue(), err.getvalue()

    def put(self, title: str = "B橋の点検", body: str = BODY, *extra: str, kind: str = "テーマ", summary: str = "B 橋の点検の周期と窓口",
            now: dt.datetime = NOW) -> tuple[int, str, str]:
        self.write(".handoff/wiki/draft.md", body)
        return self.run_cli("put", "--title", title, "--type", kind, "--summary", summary, "--body-file", ".handoff/wiki/draft.md", *extra, now=now)

    def text(self, relative: str) -> str:
        return (self.vault / relative).read_text(encoding="utf-8")

    def wtext(self, name: str) -> str:
        return (self.wiki / name).read_text(encoding="utf-8")


class PutTests(Base):
    def test_ページと目次と記録を作り_検査OK(self) -> None:
        code, out, err = self.put()
        self.assertEqual(code, 0, out + err)
        self.assertIn("検査: OK", out)
        page = self.wtext("B橋の点検.md")
        for line in ("created: 2026-12-08 10:00:00", "updated: 2026-12-08 10:00:00", "wiki_type: テーマ", 'summary: "B 橋の点検の周期と窓口"',
                     "ai_generated: opencode", "ai_reviewed: false"):
            self.assertIn(line, page)
        index = self.wtext("index.md")
        self.assertIn("- [[B橋の点検]] — B 橋の点検の周期と窓口 (出典 1・更新 2026-12-08)", index)
        self.assertIn("## 目的", index)
        log = self.wtext("log.md")
        self.assertIn("## [2026-12-08] ingest | B橋の点検", log)
        self.assertIn("- 出典: " + (self.vault / "01_data/2026/11/07/B橋点検.md").resolve().as_posix(), log)
        self.assertFalse((self.vault / "20_wiki").exists(), "Vault の中には作らない")
        page = self.wtext("B橋の点検.md")
        self.assertIn("## 出典\n\n- `" + (self.vault / "01_data/2026/11/07/B橋点検.md").resolve().as_posix() + "`", page, "出典は絶対パスに直す")

    def test_dry_runは確かめるだけで書かない(self) -> None:
        code, out, _ = self.put("B橋の点検", BODY.replace("[[山田 太郎]]", "[[無いページ]]"), "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("[試行] 作るページ", out)
        self.assertIn("[[無いページ]]", out)
        self.assertFalse((self.wiki).exists())
        code, out, _ = self.put("B橋の点検", "要点だけ。\n", "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("書いていません", out)

    def test_出典が無いと書かない(self) -> None:
        code, out, _ = self.put(body="要点だけ。\n")
        self.assertEqual(code, 2)
        self.assertIn("「## 出典」の節がありません", out)
        self.assertFalse((self.wiki / "B橋の点検.md").exists())

    def test_無い出典_AIのまとめ_wikiのページは出典にできない(self) -> None:
        for source, message in (("[[無いノート]]", "Vault にありません"), ("[[B橋点検_summary]]", "未レビューの AI のまとめ"),
                                ("[[AIのまとめ]]", "未レビューの AI のまとめ")):
            code, out, _ = self.put(body=f"要点。\n\n## 出典\n\n- {source}\n")
            self.assertEqual(code, 2, source)
            self.assertIn(message, out, source)
        self.assertEqual(self.put()[0], 0)
        code, out, _ = self.put("別のページ", body="要点。\n\n## 出典\n\n- [[B橋の点検]]\n")
        self.assertEqual(code, 2)
        self.assertIn("wiki のページです", out)

    def test_知識ノートと外のファイルは出典にできる(self) -> None:
        pdf = self.write("資料/契約書.pdf", "%PDF-1.4")
        body = f"要点。\n\n## 出典\n\n- [[経費精算の締め日]]\n- `{pdf}`\n- 資料/契約書.pdf — 同じ資料\n"
        code, out, err = self.put("締め日", body=body)
        self.assertEqual(code, 0, out + err)

    def test_人物ノートと同じ名前のページは作らない(self) -> None:
        code, _, err = self.put("山田 太郎")
        self.assertEqual(code, 2)
        self.assertIn("people", err)
        self.write(".handoff/wiki/draft.md", BODY)
        (self.outside / ".handoff/wiki").mkdir(parents=True)
        (self.outside / ".handoff/wiki/draft.md").write_text(BODY, encoding="utf-8")
        code, _, err = self.run_cli("put", "--title", "山田 太郎", "--type", "テーマ", "--summary", "x", "--body-file", ".handoff/wiki/draft.md", cwd=self.outside)
        self.assertEqual(code, 2, "Vault の外の作業でも、人物ノートと同じ名前は作らない")

    def test_既存のページは_updateが無いと上書きしない(self) -> None:
        self.put()
        code, _, err = self.put()
        self.assertEqual(code, 2)
        self.assertIn("--update", err)
        code, _, err = self.put("無いページ", BODY, "--update")
        self.assertEqual(code, 2)

    def test_updateは作成日時を保ち_前の版を残し_未レビューに戻す(self) -> None:
        self.put()
        page = self.wiki / "B橋の点検.md"
        page.write_text(page.read_text(encoding="utf-8").replace("ai_reviewed: false", "ai_reviewed: true"), encoding="utf-8")
        later = NOW + dt.timedelta(days=1)
        code, out, err = self.put("B橋の点検", BODY.replace("要点。", "要点 (直した)。"), "--update", now=later)
        self.assertEqual(code, 0, out + err)
        text = page.read_text(encoding="utf-8")
        self.assertIn("created: 2026-12-08 10:00:00", text)
        self.assertIn("updated: 2026-12-09 10:00:00", text)
        self.assertIn("ai_reviewed: false", text)
        self.assertIn("未レビュー (ai_reviewed: false) に戻しました", out)
        self.assertTrue(list((self.wiki / ".backup").glob("*_B橋の点検.md")))

    def test_引用の食い違いと切れたリンクを知らせる(self) -> None:
        body = BODY.replace("「5 年に 1 回」", "「3 年ごと」").replace("[[山田 太郎]]", "[[まだ無いページ]]")
        code, out, _ = self.put(body=body)
        self.assertEqual(code, 0)
        self.assertIn("「3 年ごと」", out)
        self.assertIn("[[まだ無いページ]]", out)

    def test_大きすぎる本文と長い要約は書かない(self) -> None:
        code, out, _ = self.put(body="あ" * 7000 + "\n\n## 出典\n\n- [[B橋点検]]\n")
        self.assertEqual(code, 2)
        self.assertIn("上限", out)
        code, _, err = self.put(summary="長" * 100)
        self.assertEqual(code, 2)
        self.assertIn("80 文字以内", err)

    def test_frontmatterの付いた本文と_目次の名前は使えない(self) -> None:
        self.assertEqual(self.put(body="---\na: 1\n---\n" + BODY)[0], 2)
        self.assertEqual(self.put("index")[0], 2)

    def test_目次を作り直しても目的は残る(self) -> None:
        self.assertEqual(self.run_cli("init", "--purpose", "点検の周期を間違えない")[0], 0)
        self.put()
        self.put("C橋の点検", BODY, summary="C 橋")
        index = self.wtext("index.md")
        self.assertIn("点検の周期を間違えない", index)
        self.assertEqual(index.count("[[B橋の点検]]"), 1)
        self.assertIn("## テーマ (2)", index)


class ReadTests(Base):
    def test_場所はXDG_CONFIG_HOMEに従う(self) -> None:
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x/cfg"}):
            os.environ.pop(cli.WIKI_ENV, None)
            os.environ.pop("OPENCODE_PEOPLE_DIR", None)
            self.assertEqual(cli.wiki_root(), Path("/x/cfg/opencode/wiki").resolve())
            self.assertEqual(cli.people_root(), Path("/x/cfg/opencode/people").resolve())

    def test_wikiが無いときのshow(self) -> None:
        code, out, _ = self.run_cli("show")
        self.assertEqual(code, 0)
        self.assertIn("まだありません", out)
        # 空の wiki が空のままにならないように: 頼まれたときだけ、と読める案内を出さず、答えの後に聞くよう促す
        self.assertNotIn("取り込みを頼まれたら", out)
        self.assertIn("wiki に入れます", out)
        self.assertIn("答えの最後", out)

    def test_showは目次と最近の記録(self) -> None:
        self.put()
        code, out, _ = self.run_cli("show")
        self.assertEqual(code, 0)
        self.assertIn("[[B橋の点検]]", out)
        self.assertIn("ingest | B橋の点検", out)
        self.assertNotIn("<!--", out)
        self.assertIn("wiki に入れます", out, "show の最後に、答えた後に聞く形を出す (答える直前まで残る)")
        self.assertIn("この内容で入れてよいですか", out)

    def test_showでページの中身を読める(self) -> None:
        """会社の設定では、作業フォルダの外 (コンフィグの wiki/) を read で開けないので、スクリプトで中身を出す。"""
        self.put()
        code, out, err = self.run_cli("show", "--title", "B橋の点検", cwd=self.outside)
        self.assertEqual(code, 0, err)
        self.assertIn("周期は「5 年に 1 回」", out)
        self.assertIn("## 出典", out)
        self.assertIn("種類: テーマ", out)
        self.assertIn("出典の原典", out)  # 根拠は原典。wiki を根拠にしない
        code, _, err = self.run_cli("show", "--title", "B橋の点")
        self.assertEqual(code, 2)
        self.assertIn("近い名前: B橋の点検", err)
        for argv in (("show",), ("search", "周期")):
            _, out, _ = self.run_cli(*argv)
            self.assertIn('show --title "題名"', out)
            self.assertNotIn("read で", out)

    def test_search(self) -> None:
        self.put()
        code, out, _ = self.run_cli("search", "周期")
        self.assertIn("[[B橋の点検]]", out)
        code, out, _ = self.run_cli("search", "無関係な語")
        self.assertIn("当てはまるページはありません", out)
        self.assertIn("wiki に入れます", out, "ページが無い話題は、答えの後に聞く候補")

    def test_draftは本文だけを書き出す(self) -> None:
        self.put()
        code, out, _ = self.run_cli("draft", "--title", "B橋の点検")
        self.assertEqual(code, 0, out)
        draft = self.text(".handoff/wiki/B橋の点検.md")
        self.assertIn("周期は「5 年に 1 回」", draft)
        self.assertIn("- `" + (self.vault / "01_data/2026/11/07/B橋点検.md").resolve().as_posix() + "`", draft)


class MaintenanceTests(Base):
    def test_lintは古い原典_切れたリンク_重複_出典の消失を見つける(self) -> None:
        self.put()
        self.put("B橋の点検2", BODY.replace("[[山田 太郎]]", "[[B橋の点けん]]"), summary="重複")
        self.put("C橋", "要点 [[B橋の点検]]。\n\n## 出典\n\n- 資料/c.txt\n".replace("資料/c.txt", str(self.write("資料/c.txt", "C 橋の資料"))), summary="C")
        newer = (NOW + dt.timedelta(days=2)).timestamp()
        os.utime(self.vault / "01_data/2026/11/07/B橋点検.md", (newer, newer))
        (self.vault / "資料/c.txt").unlink()
        code, out, _ = self.run_cli("lint")
        self.assertEqual(code, 0)
        self.assertIn("原典がページより新しい", out)
        self.assertIn("[[B橋の点けん]]", out)
        self.assertIn("候補: [[B橋の点検]]", out)
        self.assertIn("[[B橋の点検]] と [[B橋の点検2]]", out)
        self.assertIn("がありません", out)
        self.assertIn("孤立", out)

    def test_lintは原典より大きいページを知らせる_小さいページは知らせない(self) -> None:
        self.put()
        _, out, _ = self.run_cli("lint")
        self.assertNotIn("原典より大きい", out)
        self.put("長いページ", "要点。\n\n" + "い" * 2000 + "\n\n## 出典\n\n- [[B橋点検]]\n", summary="長い")
        _, out, _ = self.run_cli("lint")
        self.assertIn("[[長いページ]]: 本文", out)

    def test_lintは目次の食い違いを見つけ_reindexで直る(self) -> None:
        self.put()
        (self.wiki / "B橋の点検.md").rename(self.wiki / "改名.md")
        _, out, _ = self.run_cli("lint")
        self.assertIn("目次が古い", out)
        code, out, _ = self.run_cli("reindex")
        self.assertEqual(code, 0, out)
        _, out, _ = self.run_cli("lint")
        self.assertNotIn("目次が古い", out)

    def test_retireは削除せず案内にする(self) -> None:
        self.put()
        self.put("B橋の点検2", BODY, summary="重複")
        code, out, _ = self.run_cli("retire", "--title", "B橋の点検2", "--into", "B橋の点検")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.wiki / "B橋の点検2.md").exists())
        self.assertIn("wiki_status: retired", self.wtext("B橋の点検2.md"))
        self.assertIn("## 統合済み (1)", self.wtext("index.md"))
        _, out, _ = self.run_cli("lint")
        self.assertNotIn("重複の疑い", out)

    def test_logは記録に足す(self) -> None:
        self.put()
        code, out, _ = self.run_cli("log", "--op", "lint", "--title", "定期の整理", "--text", "切れたリンクを 2 つ直した\n重複を 1 つ統合")
        self.assertEqual(code, 0, out)
        log = self.wtext("log.md")
        self.assertTrue(log.rstrip().endswith("- 重複を 1 つ統合"))
        self.assertIn("## [2026-12-08] lint | 定期の整理", log)

    def test_initは上書きしない(self) -> None:
        self.assertEqual(self.run_cli("init")[0], 0)
        (self.wiki / "index.md").write_text(self.wtext("index.md").replace(cli.PURPOSE_PLACEHOLDER, "人が書いた目的"), encoding="utf-8")
        code, out, _ = self.run_cli("init", "--purpose", "上書き")
        self.assertIn("もうあります", out)
        self.assertIn("人が書いた目的", self.wtext("index.md"))


class AnywhereTests(Base):
    """1.9.0: wiki はコンフィグの中に 1 つ。Vault の外の作業フォルダからも使え、同じ wiki が見える。"""

    def test_Vaultの外でも絶対パスの出典で作れ_Vaultから同じwikiが見える(self) -> None:
        source = self.outside / "仕様" / "契約.txt"
        source.parent.mkdir()
        source.write_text("報告の期限は「翌月 10 日まで」とする。", encoding="utf-8")
        draft = self.outside / ".handoff" / "wiki" / "d.md"
        draft.parent.mkdir(parents=True)
        draft.write_text("期限は「翌月 10 日まで」。\n\n## 出典\n\n- 仕様/契約.txt\n", encoding="utf-8")
        code, out, err = self.run_cli("put", "--title", "契約の報告", "--type", "資料", "--summary", "報告の期限",
                                      "--body-file", ".handoff/wiki/d.md", cwd=self.outside)
        self.assertEqual(code, 0, out + err)
        self.assertIn("- `" + source.resolve().as_posix() + "`", self.wtext("契約の報告.md"))
        _, out, _ = self.run_cli("show")
        self.assertIn("[[契約の報告]]", out)
        _, out, _ = self.run_cli("lint", cwd=self.outside)
        self.assertNotIn("出典が無い・使えない (", out)

    def test_Vaultの外では_ノートのリンクを出典にできない(self) -> None:
        draft = self.outside / "d.md"
        draft.write_text("要点。\n\n## 出典\n\n- [[B橋点検]]\n", encoding="utf-8")
        code, out, _ = self.run_cli("put", "--title", "x", "--type", "テーマ", "--summary", "x", "--body-file", str(draft), cwd=self.outside)
        self.assertEqual(code, 2)
        self.assertIn("Vault の中でしか探せません", out)

    def test_Vaultのノートへの本文のリンクは知らせる(self) -> None:
        code, out, _ = self.put()
        self.assertEqual(code, 0)
        self.assertIn("Vault のノートへのリンク", out)
        self.assertIn("[[山田 太郎]]", out)

    def test_置き場所の既定はコンフィグの中(self) -> None:
        os.environ.pop(cli.WIKI_ENV, None)
        self.assertEqual(cli.wiki_root(), (Path.home() / ".config" / "opencode" / "wiki").resolve())


TAUGHT = """経費精算の締め日は毎月 25 日(利用者に教わった)。

## 要点
- 締め日は「毎月 25 日」。過ぎたら翌月に回す

## 出典
- 利用者
"""


class TaughtTests(Base):
    """1.13.0: 知識ノート (99_knowledge/) を wiki の「教わったこと」にまとめた。出典は利用者と日付。聞かずに入れ、根拠にしてよい。"""

    def test_利用者を出典にして作れる_日付が付く(self) -> None:
        code, out, _ = self.put("経費精算の締め日", TAUGHT, "--op", "teach", kind="教わったこと", summary="経費精算の締め日は毎月 25 日")
        self.assertEqual(code, 0, out)
        self.assertIn("検査: OK", out)
        page = self.wtext("経費精算の締め日.md")
        self.assertIn("wiki_type: 教わったこと", page)
        self.assertIn("- 利用者 (2026-12-08)", page)
        index = self.wtext("index.md")
        self.assertIn("## 教わったこと (1)", index)
        self.assertIn("[[経費精算の締め日]]", index)
        self.assertIn("teach | 経費精算の締め日", self.wtext("log.md"))

    def test_教わった日が書いてあれば残す_ファイルの出典も併せてよい(self) -> None:
        body = TAUGHT.replace("- 利用者\n", "- 利用者 (2026-11-30)\n- `" + (self.vault / "01_data/2026/11/07/B橋点検.md").as_posix() + "`\n")
        code, out, _ = self.put("経費精算の締め日", body, kind="教わったこと", summary="締め日")
        self.assertEqual(code, 0, out)
        page = self.wtext("経費精算の締め日.md")
        self.assertIn("- 利用者 (2026-11-30)", page)
        self.assertIn("B橋点検.md`", page)

    def test_教わったことには利用者の出典が要る(self) -> None:
        code, out, _ = self.put("経費精算の締め日", BODY, kind="教わったこと", summary="締め日")
        self.assertEqual(code, 2)
        self.assertIn("利用者", out)

    def test_ほかの種類では利用者を出典にできない(self) -> None:
        code, out, _ = self.put("経費精算の締め日", TAUGHT, kind="テーマ", summary="締め日")
        self.assertEqual(code, 2)
        self.assertIn("--type 教わったこと", out)

    def test_lintは利用者の出典を問題にしない(self) -> None:
        self.put("経費精算の締め日", TAUGHT, kind="教わったこと", summary="締め日")
        _, out, _ = self.run_cli("lint")
        self.assertNotIn("経費精算の締め日]]: ", out.split("切れたリンク")[0])

    def test_showは教わったことを聞かずに入れるよう案内する(self) -> None:
        _, out, _ = self.run_cli("show")
        self.assertIn("教わったこと", out)
        self.assertIn("聞かずに", out)


if __name__ == "__main__":
    unittest.main()
