#!/usr/bin/env python3
"""Deterministic dictionary lookup for legislate rules (186 okurigana, tsusoku 7, CLB kanji, legal terms)."""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Iterable

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
RULES_PATH = SCRIPT_DIR / "data" / "rules.json"


def load_rules() -> dict:
    if not RULES_PATH.exists():
        raise FileNotFoundError(f"Rules data file not found: {RULES_PATH}")
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


def lookup(query: str) -> dict:
    rules = load_rules()
    q = query.strip()
    if not q:
        raise ValueError("Query must not be empty")

    results: dict[str, list] = {
        "okurigana_186": [],
        "tsusoku7_fixed": [],
        "always_kana": [],
        "kanji_rules": [],
        "meaning_distinctions": [],
        "legal_terms": [],
    }

    for entry in rules["okurigana_186"]:
        forms = [entry["short"], entry["full"], *entry.get("alts", [])]
        if any(q in f or f in q for f in forms):
            results["okurigana_186"].append(entry)

    for w in rules["tsusoku7_fixed"]:
        clean = w.replace("（", "").replace("）", "")
        if q in w or q in clean or (len(q) >= 2 and clean in q):
            results["tsusoku7_fixed"].append(w)

    for entry in rules["always_kana_strict"]:
        if q in entry["kanji"] or q in entry["kana"] or entry["kanji"] in q:
            results["always_kana"].append(entry)
    for entry in rules["always_kana_contextual"]:
        if q in entry["pattern"] or q in entry["kana"]:
            results["always_kana"].append(entry)

    for entry in rules["kanji_keep_old_9"]:
        if q in entry["avoid"] or q in entry["use"]:
            results["kanji_rules"].append({"category": "keep_old_9", **entry})
    for entry in rules["kanji_adopt_new_3"]:
        if q in entry["avoid"] or q in entry["use"]:
            results["kanji_rules"].append({"category": "adopt_new_3", **entry})
    for entry in rules["kanji_replace_or_avoid"]:
        if q in entry["avoid"] or (entry["use"] and q in entry["use"]):
            results["kanji_rules"].append({"category": "replace_or_avoid", **entry})

    for entry in rules["meaning_distinctions"]:
        if any(q in t or t in q for t in entry["terms"]):
            results["meaning_distinctions"].append(entry)

    for entry in rules["legal_terms"]:
        if any(q in t or t in q for t in entry["terms"]):
            results["legal_terms"].append(entry)

    return {k: v for k, v in results.items() if v}


def format_text(query: str, hits: dict) -> str:
    if not hits:
        return f"該当なし：「{query}」"
    lines = [f"[legislate lookup] 「{query}」"]
    if "okurigana_186" in hits:
        lines.append("■ 送り仮名省略186語（通則6許容・活用のない複合名詞）")
        for e in hits["okurigana_186"]:
            lines.append(f"  - 厳格法令：{e['short']} ／ 一般・学校教育：{e['full']}（動詞形は本則どおり送る）")
    if "tsusoku7_fixed" in hits:
        lines.append("■ 通則7 慣用固定語（送り仮名を付けない）")
        lines.append("  - " + "、".join(hits["tsusoku7_fixed"]))
    if "always_kana" in hits:
        lines.append("■ 仮名表記ルール")
        for e in hits["always_kana"]:
            src = e.get("kanji") or e.get("pattern")
            lines.append(f"  - {src} → {e['kana']}（{e['note']}）")
    if "kanji_rules" in hits:
        lines.append("■ 法令用字基準（平成22年内閣法制局長官決定）")
        for e in hits["kanji_rules"]:
            if e.get("use"):
                lines.append(f"  - 避ける：{e['avoid']} → 用いる：{e['use']}")
            else:
                lines.append(f"  - 用いない：{e['avoid']}")
    if "meaning_distinctions" in hits:
        lines.append("■ 意味による使い分け")
        for e in hits["meaning_distinctions"]:
            lines.append(f"  - {'／'.join(e['terms'])}：{e['rule']}")
    if "legal_terms" in hits:
        lines.append("■ 法令用語の基準")
        for e in hits["legal_terms"]:
            lines.append(f"  - {'／'.join(e['terms'])}：{e['summary']}")
    return "\n".join(lines)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="法制執務・用字基準の決定論的辞書検索")
    parser.add_argument("query", help="調べる語（例：手続き、捺印、改訂、並びに、その他の）")
    parser.add_argument("--format", dest="fmt", choices=["text", "json"], default="text", help="出力形式")
    args = parser.parse_args(list(argv) if argv is not None else None)

    hits = lookup(args.query)
    if args.fmt == "json":
        print(json.dumps({"query": args.query, "hits": hits}, ensure_ascii=False, indent=2))
    else:
        print(format_text(args.query, hits))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
