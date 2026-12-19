#!/usr/bin/env python3
"""Unit tests for legislate deterministic scripts (lint.py & lookup.py)."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "legislate" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import lint  # noqa: E402
import lookup  # noqa: E402


class TestRulesData(unittest.TestCase):
    def test_rules_counts(self) -> None:
        rules = lint.load_rules()
        self.assertEqual(len(rules["okurigana_186"]), 186)
        self.assertEqual(len({e["short"] for e in rules["okurigana_186"]}), 186)
        self.assertEqual(len(rules["tsusoku7_fixed"]), 304)
        self.assertEqual(len(rules["kanji_keep_old_9"]), 9)
        self.assertEqual(len(rules["kanji_adopt_new_3"]), 3)
        self.assertGreaterEqual(len(rules["kanji_replace_or_avoid"]), 100)


class TestConjunctions(unittest.TestCase):
    def test_hierarchy_errors_and_valid(self) -> None:
        bad = "甲並びに乙は、契約を履行する。A若しくはBを選択する。"
        issues = lint.lint_text(bad, doc_type="A")
        rules = [i.rule for i in issues]
        self.assertEqual(rules.count("conjunction_hierarchy"), 2)

        good = "甲及び乙並びに丙は、契約を履行する。A若しくはB又はCを選択する。"
        issues_good = [i for i in lint.lint_text(good, doc_type="A") if i.rule == "conjunction_hierarchy"]
        self.assertEqual(issues_good, [])

    def test_notation_modes(self) -> None:
        text_kana = "甲および乙は、契約を履行する。"
        self.assertTrue(any(i.rule == "conjunction_notation" for i in lint.lint_text(text_kana, doc_type="A")))
        self.assertFalse(any(i.rule == "conjunction_notation" for i in lint.lint_text(text_kana, doc_type="C")))

        text_mixed = "甲及び乙は、契約を履行する。丙または丁は同意する。"
        self.assertTrue(any(i.rule == "conjunction_notation" for i in lint.lint_text(text_mixed, doc_type="C")))


class TestKanjiAndOkurigana(unittest.TestCase):
    def test_always_kana_and_avoid_kanji(self) -> None:
        bad = "但し、且つ、違背した者は捺印をもって潰滅を防ぐ。"
        issues = lint.lint_text(bad, doc_type="A")
        rules = {i.rule for i in issues}
        self.assertIn("always_kana", rules)
        self.assertIn("kanji_replace_or_avoid", rules)
        self.assertIn("kanji_standard", rules)

    def test_okurigana_strict_and_verb_tsusoku7_guards(self) -> None:
        # Strict mode catches noun full forms
        bad = "第1条 利用者は、手続き及び申し込みを行う。"
        issues = [i for i in lint.lint_text(bad, doc_type="A") if i.rule == "okurigana_186"]
        self.assertEqual(len(issues), 2)

        # Verb forms and tsusoku 7 fixed compounds must NOT trigger false positives
        good = (
            "第1条 当社は個人情報を適切に取り扱う。申込書を取扱所へ提出し、締切日までに読替規定を適用する。"
            "なお、当社は個人情報を丁寧に取り扱います。"
        )
        issues_good = [i for i in lint.lint_text(good, doc_type="A") if i.rule == "okurigana_186"]
        self.assertEqual(issues_good, [])

    def test_okurigana_plain_mixed_detection(self) -> None:
        # Consistent full forms in Type C -> OK
        ok_c = "手続きとお問い合わせは窓口で行います。"
        self.assertFalse(any(i.rule.startswith("okurigana") for i in lint.lint_text(ok_c, doc_type="C")))

        # Mixed short and full in Type C -> error
        mixed_c = "手続とお問い合わせは窓口で行います。"
        self.assertTrue(any(i.rule == "okurigana_186_mixed" for i in lint.lint_text(mixed_c, doc_type="C")))


class TestPunctuationStyleAndArticles(unittest.TestCase):
    def test_punctuation_and_style(self) -> None:
        bad = (
            "甲は、義務を負う。\n"
            "乙は，権利を行使します。\n"
            "個人情報の保護に関する法律（以下「法」という）を遵守する。"
        )
        issues = lint.lint_text(bad, doc_type="B")
        rules = {i.rule for i in issues}
        self.assertIn("punctuation_mix", rules)
        self.assertIn("style_consistency", rules)
        self.assertIn("bracket_period", rules)

    def test_quote_does_not_trigger_style_mix(self) -> None:
        good = "当社は、「同意します。」と表示する。"
        issues = [i for i in lint.lint_text(good, doc_type="A") if i.rule == "style_consistency"]
        self.assertEqual(issues, [])

    def test_article_structure_checks(self) -> None:
        doc = """（目的）
第1条 本規程は、基準を定める。
（定義）
第1条の2 本規程において法とは、個人情報の保護に関する法律（平成15年法律第57号。以下「法」という。）をいう。
（適用）
第3条 民法第548条の2の規定にかかわらず、第99条及び同条同項並びに次2条の規定は、第1項の2に準用する。同法第17条も同様とする。
"""
        issues = lint.lint_text(doc, doc_type="A")
        rules = {i.rule for i in issues}
        self.assertIn("article_sequence", rules)  # 1 -> 1の2 -> 3 (missing 2)
        self.assertIn("article_ref_missing", rules)  # 第99条 missing (民法第548条の2 is NOT flagged)
        self.assertIn("article_ref_prohibited", rules)  # 同条同項 & 次2条
        self.assertIn("paragraph_branch_prohibited", rules)  # 第1項の2
        self.assertIn("abbreviation_vs_dou", rules)  # 同法 after defining 法

        # Verify external law reference 民法第548条の2 was NOT flagged as missing
        missing_msgs = [i.message for i in issues if i.rule == "article_ref_missing"]
        self.assertTrue(all("548" not in m for m in missing_msgs))

    def test_code_fence_ignored(self) -> None:
        doc = "```text\n但し、同条同項及び手続き\n```\n当社は手続を行う。"
        issues = lint.lint_text(doc, doc_type="A")
        self.assertEqual(issues, [])


class TestNonArticleAndCli(unittest.TestCase):
    def test_pp_checks(self) -> None:
        weak_pp = "# プライバシーポリシー\n\n当社は個人情報を適切に扱い、安全管理措置を実施しています。\n"
        issues = lint.lint_text(weak_pp, doc_type="C", subtype="pp")
        rules = {i.rule for i in issues}
        self.assertIn("appi_coverage", rules)
        self.assertIn("appi_blanket_security", rules)

    def test_lookup_terms(self) -> None:
        h1 = lookup.lookup("手続き")
        self.assertIn("okurigana_186", h1)
        self.assertEqual(h1["okurigana_186"][0]["short"], "手続")

        h2 = lookup.lookup("捺印")
        self.assertIn("kanji_rules", h2)
        self.assertEqual(h2["kanji_rules"][0]["use"], "押印")

        h3 = lookup.lookup("その他の")
        self.assertIn("legal_terms", h3)

    def test_cli_json_and_exit_codes(self) -> None:
        proc_ok = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "lint.py"), "-", "--type", "A", "--format", "json"],
            input="第1条 甲及び乙は、手続を行う。\n",
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc_ok.returncode, 0)
        payload = json.loads(proc_ok.stdout)
        self.assertEqual(payload["summary"]["error"], 0)

        proc_err = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "lint.py"), "-", "--type", "A", "--format", "json"],
            input="第1条 但し、手続きを行う。\n",
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc_err.returncode, 1)
        self.assertGreater(json.loads(proc_err.stdout)["summary"]["error"], 0)

        proc_missing = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "lint.py"), "/nonexistent/file.md", "--type", "A"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc_missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
