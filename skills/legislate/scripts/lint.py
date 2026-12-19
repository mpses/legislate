#!/usr/bin/env python3
"""Deterministic linter for Japanese legislative drafting and normative documents.

Zero external dependencies (Python 3.10+ standard library only).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from dataclasses import asdict, dataclass
from typing import Iterable

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
RULES_PATH = SCRIPT_DIR / "data" / "rules.json"

KANJI_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
KANJI_UNITS = {"十": 10, "百": 100, "千": 1000}

VERB_FOLLOW_RE = re.compile(
    r"^(?:ます|ません|ました|まして|て|た|だ|たら|たり|つつ|ながら|ない|なかっ|ず|ぬ|れる|られる|せる|させる|たい|たく|やすい|にくい|得|う|く|ぐ|す|つ|ぬ|ぶ|む|る)"
)

HEADING_LINE_RE = re.compile(
    r"^(?:\s*#{1,6}\s+|\s*（[^（）]{1,40}）\s*$|\s*第[0-9０-９一二三四五六七八九十百千]+[編章節款目]\b)"
)

CONJUNCTION_PAIRS = [
    ("及び", "および"),
    ("並びに", "ならびに"),
    ("又は", "または"),
    ("若しくは", "もしくは"),
]


@dataclass(frozen=True)
class Issue:
    line: int
    severity: str  # "error" | "warn" | "info"
    rule: str
    message: str
    snippet: str


def load_rules() -> dict:
    if not RULES_PATH.exists():
        raise FileNotFoundError(f"Rules data file not found: {RULES_PATH}")
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


def parse_jp_number(raw: str) -> int | None:
    normalized = raw.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    if normalized.isdigit():
        return int(normalized)
    total = 0
    current = 0
    for ch in normalized:
        if ch in KANJI_DIGITS:
            current = KANJI_DIGITS[ch]
        elif ch in KANJI_UNITS:
            unit = KANJI_UNITS[ch]
            total += (current if current > 0 else 1) * unit
            current = 0
        else:
            return None
    total += current
    return total if total > 0 else None


def mask_markdown_code(lines: list[str]) -> list[str]:
    """Mask fenced and inline code with spaces while keeping line/column indices intact."""
    masked: list[str] = []
    in_fence = False
    for line in lines:
        if re.match(r"^\s*```", line):
            in_fence = not in_fence
            masked.append(" " * len(line))
            continue
        if in_fence:
            masked.append(" " * len(line))
            continue
        masked_line = re.sub(r"`[^`]*`", lambda m: " " * len(m.group(0)), line)
        masked.append(masked_line)
    return masked


def strip_quotes(text: str) -> str:
    return re.sub(r"「[^」]*」", "", text)


def split_sentences_with_lines(masked_lines: list[str]) -> list[tuple[int, str]]:
    """Split text into sentences anchored to their starting 1-based line number."""
    sentences: list[tuple[int, str]] = []
    buf: list[str] = []
    start_line = 1
    for idx, line in enumerate(masked_lines, 1):
        stripped = line.strip()
        if not stripped:
            if buf:
                sentences.append((start_line, "".join(buf)))
                buf = []
            continue
        if HEADING_LINE_RE.match(line):
            if buf:
                sentences.append((start_line, "".join(buf)))
                buf = []
            continue
        if not buf:
            start_line = idx
        parts = re.split(r"(。)", stripped)
        for part in parts:
            if not part:
                continue
            buf.append(part)
            if part == "。":
                sentences.append((start_line, "".join(buf)))
                buf = []
                start_line = idx
    if buf:
        sentences.append((start_line, "".join(buf)))
    return sentences


def build_tsusoku7_patterns(tsusoku7: list[str]) -> list[str]:
    """Expand parenthesized forms like '売上（高）' into concrete strings for exclusion."""
    concrete: set[str] = set()
    for item in tsusoku7:
        if "（" not in item:
            concrete.add(item)
            continue
        without_parens = item.replace("（", "").replace("）", "")
        stripped = re.sub(r"（[^）]*）", "", item)
        if len(without_parens) >= 2:
            concrete.add(without_parens)
        if len(stripped) >= 2:
            concrete.add(stripped)
    return sorted(concrete, key=len, reverse=True)


def check_conjunctions(
    masked_lines: list[str],
    doc_type: str,
    conj_mode: str,
) -> list[Issue]:
    issues: list[Issue] = []

    # 1. Hierarchy check per sentence
    for line_no, sent in split_sentences_with_lines(masked_lines):
        plain = strip_quotes(sent)
        has_narabini = bool(re.search(r"並びに|ならびに", plain))
        has_oyobi = bool(re.search(r"及び|および", plain))
        if has_narabini and not has_oyobi:
            issues.append(
                Issue(
                    line=line_no,
                    severity="error",
                    rule="conjunction_hierarchy",
                    message="同一文中に「並びに／ならびに」があるが「及び／および」がありません。1段階の併合は「及び」のみを使います。",
                    snippet=sent[:80],
                )
            )
        has_moshikuwa = bool(re.search(r"若しくは|もしくは", plain))
        has_matawa = bool(re.search(r"又は|または", plain))
        if has_moshikuwa and not has_matawa:
            issues.append(
                Issue(
                    line=line_no,
                    severity="error",
                    rule="conjunction_hierarchy",
                    message="同一文中に「若しくは／もしくは」があるが「又は／または」がありません。1段階の選択は「又は」のみを使います。",
                    snippet=sent[:80],
                )
            )

    # 2. Kanji vs Kana consistency across document
    effective_mode = conj_mode
    if effective_mode == "auto":
        effective_mode = "kanji" if doc_type == "A" else "auto"

    kanji_hits: list[tuple[int, str]] = []
    kana_hits: list[tuple[int, str]] = []
    for idx, line in enumerate(masked_lines, 1):
        plain = strip_quotes(line)
        for kanji, kana in CONJUNCTION_PAIRS:
            if kanji in plain:
                kanji_hits.append((idx, kanji))
            if kana in plain:
                kana_hits.append((idx, kana))

    if effective_mode == "kanji":
        for line_no, kana in kana_hits:
            issues.append(
                Issue(
                    line=line_no,
                    severity="error",
                    rule="conjunction_notation",
                    message=f"厳格モードでは接続詞「{kana}」は漢字で表記します。",
                    snippet=masked_lines[line_no - 1].strip()[:80],
                )
            )
    elif effective_mode == "kana":
        for line_no, kanji in kanji_hits:
            issues.append(
                Issue(
                    line=line_no,
                    severity="error",
                    rule="conjunction_notation",
                    message=f"仮名接続詞モードでは「{kanji}」を仮名で統一します。",
                    snippet=masked_lines[line_no - 1].strip()[:80],
                )
            )
    else:
        if kanji_hits and kana_hits:
            first_kanji = kanji_hits[0]
            first_kana = kana_hits[0]
            issues.append(
                Issue(
                    line=first_kana[0],
                    severity="error",
                    rule="conjunction_notation",
                    message=(
                        f"4接続詞の漢字表記（例：L{first_kanji[0]}「{first_kanji[1]}」）と"
                        f"仮名表記（例：L{first_kana[0]}「{first_kana[1]}」）が文書内で混在しています。どちらかに統一してください。"
                    ),
                    snippet=masked_lines[first_kana[0] - 1].strip()[:80],
                )
            )

    return issues


def check_always_kana_and_kanji(
    masked_lines: list[str],
    rules: dict,
    doc_type: str,
) -> list[Issue]:
    issues: list[Issue] = []
    is_strict = doc_type == "A"

    for idx, line in enumerate(masked_lines, 1):
        plain = strip_quotes(line)
        if not plain.strip():
            continue

        # Always kana (strictly)
        seen_spans: list[tuple[int, int]] = []
        for entry in rules["always_kana_strict"]:
            word = entry["kanji"]
            for m in re.finditer(re.escape(word), plain):
                span = m.span()
                if any(s <= span[0] and span[1] <= e for s, e in seen_spans):
                    continue
                seen_spans.append(span)
                issues.append(
                    Issue(
                        line=idx,
                        severity="error",
                        rule="always_kana",
                        message=f"「{word}」は仮名で「{entry['kana']}」と表記します（{entry['note']}）。",
                        snippet=line.strip()[:80],
                    )
                )

        # Contextual always-kana warnings
        if re.search(r"のおそれ|恐れがある|恐れがあると|恐れの", plain) and "恐れ" in plain:
            issues.append(
                Issue(
                    line=idx,
                    severity="warn",
                    rule="always_kana_context",
                    message="「恐れ」は「〜のおそれがある」の用法では仮名で「おそれ」と表記します。",
                    snippet=line.strip()[:80],
                )
            )
        if re.search(r"(?:^|[。、\s])従って(?:、|$)", plain):
            issues.append(
                Issue(
                    line=idx,
                    severity="error" if is_strict else "warn",
                    rule="always_kana_context",
                    message="接続詞の「従って」は仮名で「したがって」と表記します（動詞「従う」は漢字）。",
                    snippet=line.strip()[:80],
                )
            )
        if re.search(r"(?:^|[。、\s])又(?:、)", plain):
            issues.append(
                Issue(
                    line=idx,
                    severity="error" if is_strict else "warn",
                    rule="always_kana_context",
                    message="接続詞の「又」は仮名で「また」と表記します（選択の「又は」は別語）。",
                    snippet=line.strip()[:80],
                )
            )

        # Keep old 9 / adopt new 3
        for entry in rules["kanji_keep_old_9"]:
            if entry["avoid"] in plain:
                issues.append(
                    Issue(
                        line=idx,
                        severity="error" if is_strict else "warn",
                        rule="kanji_standard",
                        message=f"「{entry['avoid']}」ではなく標準表記「{entry['use']}」を用います。",
                        snippet=line.strip()[:80],
                    )
                )
        for entry in rules["kanji_adopt_new_3"]:
            if entry["avoid"] in plain:
                issues.append(
                    Issue(
                        line=idx,
                        severity="error" if is_strict else "warn",
                        rule="kanji_standard",
                        message=f"平成22年改定基準により「{entry['avoid']}」ではなく「{entry['use']}」を用います。",
                        snippet=line.strip()[:80],
                    )
                )

        # Avoid or replace kanji (CLB 2010 1(6))
        for entry in rules["kanji_replace_or_avoid"]:
            avoid = entry["avoid"]
            if avoid not in plain:
                continue
            use = entry["use"]
            kind = entry["kind"]
            sev = "error" if (is_strict and kind in ("replace", "avoid")) else "warn"
            if use:
                msg = f"「{avoid}」は避け、「{use}」を用います。"
            else:
                msg = f"「{avoid}」は法令用字基準で用いない語です。平易な標準語へ言い換えてください。"
            if entry.get("note"):
                msg += f"（{entry['note']}）"
            issues.append(Issue(line=idx, severity=sev, rule="kanji_replace_or_avoid", message=msg, snippet=line.strip()[:80]))

        # Meaning distinction check (info/warn on rare-sense terms)
        for entry in rules["meaning_distinctions"]:
            for term in entry["terms"]:
                if term in ("改訂", "作製", "規正", "規整", "配付", "臨検") and term in plain:
                    issues.append(
                        Issue(
                            line=idx,
                            severity="warn",
                            rule="meaning_distinction",
                            message=f"限定的な意味の語「{term}」を使用中：{entry['rule']}",
                            snippet=line.strip()[:80],
                        )
                    )

    return issues


def check_okurigana_186(
    masked_lines: list[str],
    rules: dict,
    doc_type: str,
    okuri_mode: str,
) -> list[Issue]:
    issues: list[Issue] = []
    effective_mode = okuri_mode
    if effective_mode == "auto":
        effective_mode = "strict" if doc_type == "A" else "auto"

    tsusoku7_words = build_tsusoku7_patterns(rules["tsusoku7_fixed"])
    entries = rules["okurigana_186"]

    # Build lookup lists sorted by length descending to prevent partial overlaps
    short_hits: list[tuple[int, str, str]] = []
    full_hits: list[tuple[int, str, str]] = []

    def is_in_tsusoku7(line_text: str, start: int, end: int) -> bool:
        for t7 in tsusoku7_words:
            if len(t7) <= (end - start):
                continue
            win_start = max(0, start - len(t7))
            win_end = min(len(line_text), end + len(t7))
            sub = line_text[win_start:win_end]
            for m in re.finditer(re.escape(t7), sub):
                abs_s = win_start + m.start()
                abs_e = win_start + m.end()
                if abs_s <= start and end <= abs_e:
                    return True
        return False

    for idx, line in enumerate(masked_lines, 1):
        plain = strip_quotes(line)
        if not plain.strip():
            continue

        for entry in entries:
            short = entry["short"]
            full = entry["full"]
            candidates = [(full, "full")] + [(a, "alt") for a in entry.get("alts", [])]

            # Match full / alt forms
            for form, _kind in candidates:
                if form not in plain:
                    continue
                for m in re.finditer(re.escape(form), plain):
                    after = plain[m.end() :]
                    if VERB_FOLLOW_RE.match(after):
                        continue
                    if is_in_tsusoku7(plain, m.start(), m.end()):
                        continue
                    full_hits.append((idx, form, short))

            # Match short form
            if short in plain:
                for m in re.finditer(re.escape(short), plain):
                    after = plain[m.end() :]
                    if VERB_FOLLOW_RE.match(after):
                        continue
                    if is_in_tsusoku7(plain, m.start(), m.end()):
                        continue
                    # Avoid matching short inside its own full/alt form
                    if full in plain and any(
                        fm.start() <= m.start() and m.end() <= fm.end()
                        for fm in re.finditer(re.escape(full), plain)
                    ):
                        continue
                    short_hits.append((idx, short, full))

    if effective_mode == "strict":
        for line_no, form, short in full_hits:
            issues.append(
                Issue(
                    line=line_no,
                    severity="error",
                    rule="okurigana_186",
                    message=f"厳格法令モードでは複合名詞「{form}」は送り仮名を省き「{short}」と表記します。",
                    snippet=masked_lines[line_no - 1].strip()[:80],
                )
            )
    elif effective_mode == "full":
        for line_no, short, full in short_hits:
            issues.append(
                Issue(
                    line=line_no,
                    severity="error",
                    rule="okurigana_186",
                    message=f"送り仮名ありモードでは複合名詞「{short}」を「{full}」に統一します。",
                    snippet=masked_lines[line_no - 1].strip()[:80],
                )
            )
    else:
        # Auto mode (Type B/C/D): detect mixing between short and full across the document
        if short_hits and full_hits:
            s0 = short_hits[0]
            f0 = full_hits[0]
            issues.append(
                Issue(
                    line=s0[0],
                    severity="error",
                    rule="okurigana_186_mixed",
                    message=(
                        f"複合名詞の送り仮名方針が混在しています（省略形：L{s0[0]}「{s0[1]}」等 {len(short_hits)}件 ／ "
                        f"送りあり：L{f0[0]}「{f0[1]}」等 {len(full_hits)}件）。文書内でどちらかに統一してください。"
                    ),
                    snippet=masked_lines[s0[0] - 1].strip()[:80],
                )
            )

    return issues


def check_punctuation_style_and_archaic(
    masked_lines: list[str],
    rules: dict,
    doc_type: str,
    style_mode: str,
) -> list[Issue]:
    issues: list[Issue] = []

    ten_lines: list[int] = []
    comma_lines: list[int] = []
    plain_endings: list[tuple[int, str]] = []
    polite_endings: list[tuple[int, str]] = []

    for idx, line in enumerate(masked_lines, 1):
        plain = strip_quotes(line)
        stripped = plain.strip()
        if not stripped:
            continue

        if "、" in plain:
            ten_lines.append(idx)
        if "，" in plain:
            comma_lines.append(idx)

        # Parenthesized definition missing period: （以下「○○」という）
        if re.search(r"（[^（）]*以下「[^」]+」という）", line):
            issues.append(
                Issue(
                    line=idx,
                    severity="error",
                    rule="bracket_period",
                    message="括弧内で文が終わる定義（例：以下「○○」という。）は閉じ括弧の前に句点「。」を打ちます。",
                    snippet=line.strip()[:80],
                )
            )

        # Invalid repetition marks
        if re.search(r"[〱〲ゝゞヽヾ]", plain):
            issues.append(
                Issue(
                    line=idx,
                    severity="error",
                    rule="repetition_mark",
                    message="繰り返し符号は「々」のみを用い、それ以外の踊り字は使いません。",
                    snippet=line.strip()[:80],
                )
            )
        if re.search(r"民主々義|党々首|表外漢字々", plain):
            issues.append(
                Issue(
                    line=idx,
                    severity="error",
                    rule="repetition_mark",
                    message="複合語の切れ目では「々」を使わず漢字をそのまま書きます。",
                    snippet=line.strip()[:80],
                )
            )

        # Counter mismatch: Arabic + 箇所/箇月 or Kanji + か所/か月
        if re.search(r"[0-9０-９](?:箇所|箇月)", plain):
            issues.append(
                Issue(
                    line=idx,
                    severity="warn",
                    rule="counter_notation",
                    message="横書きの算用数字には「○か所」「○か月」を用いるのが公用文基準です（漢数字なら「○箇所」「○箇月」）。",
                    snippet=line.strip()[:80],
                )
            )
        if re.search(r"[一二三四五六七八九十百千](?:か所|か月|ヶ所|ヶ月)", plain):
            issues.append(
                Issue(
                    line=idx,
                    severity="warn",
                    rule="counter_notation",
                    message="漢数字には「○箇所」「○箇月」を用います。",
                    snippet=line.strip()[:80],
                )
            )

        # Circled numbers in electronic / non-article documents
        if doc_type in ("B", "C", "D") and re.search(r"[①-⑳]", plain):
            issues.append(
                Issue(
                    line=idx,
                    severity="warn",
                    rule="circled_number",
                    message="丸囲み数字（①②…）は電子交換で文字化け・環境差が起きやすいため、(1) や 1. を推奨します。",
                    snippet=line.strip()[:80],
                )
            )

        # Archaic expressions
        for entry in rules["archaic_expressions"]:
            if entry["pattern"] in plain:
                issues.append(
                    Issue(
                        line=idx,
                        severity="error" if doc_type == "A" else "warn",
                        rule="archaic_expression",
                        message=f"「{entry['pattern']}」は「{entry['suggest']}」へ改めます（{entry['note']}）。",
                        snippet=line.strip()[:80],
                    )
                )
        if re.search(r"(?:べし|べく)(?:[。、\s]|$)", plain):
            issues.append(
                Issue(
                    line=idx,
                    severity="warn",
                    rule="archaic_expression",
                    message="文語形の「べし」「べく」は避け、現代口語体で表現します。",
                    snippet=line.strip()[:80],
                )
            )

        # Conditional "時" misuse candidate
        if re.search(r"(?:した|する|ない|ある|できる|できない)時(?:は|に|において)", plain):
            issues.append(
                Issue(
                    line=idx,
                    severity="warn",
                    rule="toki_kanji",
                    message="条件を表す場合は漢字の「時」ではなく仮名の「とき」を用います（時点・時刻のみ「時」）。",
                    snippet=line.strip()[:80],
                )
            )

        # Style (plain vs polite) on non-heading sentences
        if not HEADING_LINE_RE.match(line):
            for m in re.finditer(r"([^。]+)。", plain):
                sent = re.sub(r"（[^（）]*）", "", m.group(1)).strip()
                if not sent:
                    continue
                if re.search(r"(?:です|ます|ません|でした|ました|ください|いたします)$", sent):
                    polite_endings.append((idx, sent[-15:]))
                elif re.search(
                    r"(?:である|とする|ものとする|しなければならない|してはならない|することができる|することができない|この限りでない|みなす|推定する|準用する|適用する|例による|効力を有する|同様とする|行う|定める|負う|生じる|生ずる|なる|ある|ない|する|できる)$",
                    sent,
                ):
                    plain_endings.append((idx, sent[-15:]))

    if ten_lines and comma_lines:
        issues.append(
            Issue(
                line=comma_lines[0],
                severity="error",
                rule="punctuation_mix",
                message=f"読点「、」（L{ten_lines[0]}等）と「，」（L{comma_lines[0]}等）が文書内で混在しています。",
                snippet=masked_lines[comma_lines[0] - 1].strip()[:80],
            )
        )

    effective_style = style_mode
    if effective_style == "auto" and doc_type == "A":
        effective_style = "plain"

    if effective_style == "plain":
        for line_no, tail in polite_endings:
            issues.append(
                Issue(
                    line=line_no,
                    severity="error",
                    rule="style_consistency",
                    message=f"常体モードに敬体文末（…{tail}。）が混在しています。",
                    snippet=masked_lines[line_no - 1].strip()[:80],
                )
            )
    elif effective_style == "polite":
        for line_no, tail in plain_endings:
            issues.append(
                Issue(
                    line=line_no,
                    severity="error",
                    rule="style_consistency",
                    message=f"敬体モードに常体文末（…{tail}。）が混在しています。",
                    snippet=masked_lines[line_no - 1].strip()[:80],
                )
            )
    else:
        if plain_endings and polite_endings:
            p0 = plain_endings[0]
            k0 = polite_endings[0]
            issues.append(
                Issue(
                    line=min(p0[0], k0[0]),
                    severity="error",
                    rule="style_consistency",
                    message=(
                        f"常体（例：L{p0[0]}「…{p0[1]}。」、{len(plain_endings)}件）と"
                        f"敬体（例：L{k0[0]}「…{k0[1]}。」、{len(polite_endings)}件）が混在しています。文書内で統一してください。"
                    ),
                    snippet=masked_lines[min(p0[0], k0[0]) - 1].strip()[:80],
                )
            )

    return issues


def check_article_structure(masked_lines: list[str], doc_type: str) -> list[Issue]:
    issues: list[Issue] = []

    # Collect article headers (main provisions before 附則)
    article_decl_re = re.compile(
        r"^\s*(?:#{1,6}\s*)?第([0-9０-９一二三四五六七八九十百千]+)条(?:の([0-9０-９一二三四五六七八九十百千]+))?(?:\s|　|$|（)"
    )
    in_fusoku = False
    main_articles: list[tuple[int, int, int | None]] = []  # (line, base_num, branch_num)
    seen_main_keys: set[tuple[int, int | None]] = set()

    for idx, line in enumerate(masked_lines, 1):
        stripped = line.strip()
        if re.match(r"^(?:#{1,6}\s*)?附\s*則(?:\s|$|（)", stripped):
            in_fusoku = True
            continue

        # Prohibited reference & numbering forms (always checked)
        if "同条同項" in line or "同条同号" in line:
            issues.append(
                Issue(
                    line=idx,
                    severity="error",
                    rule="article_ref_prohibited",
                    message="「同条同項」「同条同号」は用いません。単に「同項」「同号」とします。",
                    snippet=stripped[:80],
                )
            )
        if re.search(r"次(?:[23２３二三]|各)(?:条|項|号)", line):
            issues.append(
                Issue(
                    line=idx,
                    severity="error",
                    rule="article_ref_prohibited",
                    message="「次2条」「次3条」「次各条」等の表現は用いません。「次条及び第○条」または「次条から第○条まで」とします。",
                    snippet=stripped[:80],
                )
            )
        if re.search(r"第[0-9０-９一二三四五六七八九十]+項の[0-9０-９一二三四五六七八九十]+", line):
            issues.append(
                Issue(
                    line=idx,
                    severity="error",
                    rule="paragraph_branch_prohibited",
                    message="項には枝番号を付けません（条と号のみ枝番号可）。",
                    snippet=stripped[:80],
                )
            )

        if not in_fusoku:
            m = article_decl_re.match(line)
            if m:
                base = parse_jp_number(m.group(1))
                branch = parse_jp_number(m.group(2)) if m.group(2) else None
                if base is not None:
                    key = (base, branch)
                    if key in seen_main_keys:
                        label = f"第{base}条" + (f"の{branch}" if branch else "")
                        issues.append(
                            Issue(
                                line=idx,
                                severity="error",
                                rule="article_duplicate",
                                message=f"条番号「{label}」が重複しています。",
                                snippet=stripped[:80],
                            )
                        )
                    seen_main_keys.add(key)
                    main_articles.append((idx, base, branch))

    # Sequential numbering check when at least 2 articles exist
    if len(main_articles) >= 2:
        prev_base = 0
        prev_branch = 0
        for line_no, base, branch in main_articles:
            if branch is None:
                if prev_base > 0 and base != prev_base + 1:
                    issues.append(
                        Issue(
                            line=line_no,
                            severity="error",
                            rule="article_sequence",
                            message=f"条番号が連番になっていません（直前：第{prev_base}条 → 現在：第{base}条）。",
                            snippet=masked_lines[line_no - 1].strip()[:80],
                        )
                    )
                prev_base = base
                prev_branch = 0
            else:
                if base != prev_base:
                    issues.append(
                        Issue(
                            line=line_no,
                            severity="error",
                            rule="article_sequence",
                            message=f"枝番号「第{base}条の{branch}」の親条番号が直前の第{prev_base}条と一致しません。",
                            snippet=masked_lines[line_no - 1].strip()[:80],
                        )
                    )
                elif prev_branch == 0 and branch != 2:
                    issues.append(
                        Issue(
                            line=line_no,
                            severity="error",
                            rule="article_sequence",
                            message=f"最初の枝番号は「第{base}条の2」から始めます（現在：の{branch}）。",
                            snippet=masked_lines[line_no - 1].strip()[:80],
                        )
                    )
                elif prev_branch > 0 and branch != prev_branch + 1:
                    issues.append(
                        Issue(
                            line=line_no,
                            severity="error",
                            rule="article_sequence",
                            message=f"枝番号が連番になっていません（直前：の{prev_branch} → 現在：の{branch}）。",
                            snippet=masked_lines[line_no - 1].strip()[:80],
                        )
                    )
                prev_branch = branch

        # Reference existence check (exclude external law references like 民法第548条)
        ext_prefix_re = re.compile(r"(?:法|令|規則|条例|規程|規約|約款|憲法|条約|告示|訓令|別表)$")
        ref_re = re.compile(r"第([0-9０-９一二三四五六七八九十百千]+)条(?:の([0-9０-９一二三四五六七八九十百千]+))?")
        for idx, line in enumerate(masked_lines, 1):
            if article_decl_re.match(line):
                # Strip the leading article declaration itself before scanning references on the same line
                scan_start = article_decl_re.match(line).end()
            else:
                scan_start = 0
            for m in ref_re.finditer(line, scan_start):
                before = line[: m.start()]
                if ext_prefix_re.search(before):
                    continue
                base = parse_jp_number(m.group(1))
                branch = parse_jp_number(m.group(2)) if m.group(2) else None
                if base is not None and (base, branch) not in seen_main_keys:
                    label = f"第{base}条" + (f"の{branch}" if branch else "")
                    issues.append(
                        Issue(
                            line=idx,
                            severity="error",
                            rule="article_ref_missing",
                            message=f"参照先の「{label}」が本則に見つかりません（他法令参照なら法令名を明記してください）。",
                            snippet=line.strip()[:80],
                        )
                    )

    # Inline parenthetical definition scope check (all document types can benefit, run here too)
    def_re = re.compile(r"（[^（）]*以下「([^」]{1,20})」という。?）")
    defined: list[tuple[int, str]] = []
    for idx, line in enumerate(masked_lines, 1):
        for m in def_re.finditer(line):
            term = m.group(1)
            defined.append((idx, term))
            # Check if term appeared on earlier lines (outside headings and TOC)
            for earlier_idx in range(1, idx):
                earlier = masked_lines[earlier_idx - 1]
                if HEADING_LINE_RE.match(earlier):
                    continue
                if term in earlier and len(term) >= 2:
                    issues.append(
                        Issue(
                            line=earlier_idx,
                            severity="warn",
                            rule="definition_forward_use",
                            message=f"括弧定義「{term}」（L{idx}で定義）が定義箇所より前（L{earlier_idx}）に出現しています。効力範囲を確認してください。",
                            snippet=earlier.strip()[:80],
                        )
                    )
                    break

    # Check "同法" after defining "法"
    for def_line, term in defined:
        if term == "法":
            for idx in range(def_line + 1, len(masked_lines) + 1):
                if "同法" in masked_lines[idx - 1]:
                    issues.append(
                        Issue(
                            line=idx,
                            severity="error",
                            rule="abbreviation_vs_dou",
                            message="L{0}で略称「法」を定義済みのため、「同法」ではなく「法」を用います。".format(def_line),
                            snippet=masked_lines[idx - 1].strip()[:80],
                        )
                    )

    return issues


def check_non_article_requirements(
    masked_lines: list[str],
    doc_type: str,
    subtype: str | None,
) -> list[Issue]:
    issues: list[Issue] = []
    full_text = "\n".join(masked_lines)

    is_pp = subtype == "pp" or (
        doc_type == "C" and ("プライバシーポリシー" in full_text or "個人情報" in full_text)
    )
    if is_pp:
        # APPI core statutory coverage checks
        checks = [
            ("利用目的", r"利用目的|利用する目的"),
            ("事業者名・住所・代表者（法第32条第1項第1号）", r"代表|住所|所在地"),
            ("開示・訂正・利用停止等の請求手続（法第32条第1項第3号）", r"開示|訂正|利用停止"),
            ("安全管理措置（法第32条第1項第4号）", r"安全管理"),
            ("苦情・お問い合わせ窓口（法第32条第1項第4号）", r"苦情|問[い]?合[わ]?せ|窓口"),
            ("第三者提供（法第27条）", r"第三者"),
        ]
        for label, pat in checks:
            if not re.search(pat, full_text):
                issues.append(
                    Issue(
                        line=1,
                        severity="warn",
                        rule="appi_coverage",
                        message=f"プライバシーポリシーの必須確認項目「{label}」に関する記載が見つかりません。",
                        snippet="(文書全体)",
                    )
                )

        # Blanket security statement warning (PPC guidelines)
        for idx, line in enumerate(masked_lines, 1):
            if re.search(r"安全管理措置を(?:講じ|実施し)ています。?$", line.strip()):
                issues.append(
                    Issue(
                        line=idx,
                        severity="warn",
                        rule="appi_blanket_security",
                        message="「安全管理措置を実施しています」のみでは不適切とされます（PPCガイドライン）。具体的措置または求めに応じて遅滞なく回答する旨を記載してください。",
                        snippet=line.strip()[:80],
                    )
                )

    if doc_type == "B":
        if not re.search(r"発効日|施行日|制定|改定", full_text):
            issues.append(
                Issue(
                    line=1,
                    severity="warn",
                    rule="tos_effective_date",
                    message="消費者向け利用規約では発効日・改定日の明記を推奨します。",
                    snippet="(文書全体)",
                )
            )
        if re.search(r"規約の変更|本規約を変更", full_text) and not re.search(r"効力発生|周知|通知|告知", full_text):
            issues.append(
                Issue(
                    line=1,
                    severity="warn",
                    rule="tos_amendment_notice",
                    message="定型約款の変更規定には「効力発生時期」と「周知方法」の記載が必要です（民法第548条の4）。",
                    snippet="(文書全体)",
                )
            )

    if doc_type in ("B", "C"):
        # Warn if archaic/dense legalisms appear heavily in plain-language documents
        heavy_terms = ["当該", "に係る", "この限りでない", "妨げない"]
        counts = {t: full_text.count(t) for t in heavy_terms}
        total_heavy = sum(counts.values())
        if total_heavy >= 5:
            breakdown = "・".join(f"{k}({v})" for k, v in counts.items() if v > 0)
            issues.append(
                Issue(
                    line=1,
                    severity="info",
                    rule="plain_readability",
                    message=f"法令固有の硬い表現が多用されています（{breakdown}）。Type {doc_type} では平易な言い換えを検討してください。",
                    snippet="(文書全体)",
                )
            )

    return issues


def lint_text(
    text: str,
    doc_type: str,
    okuri_mode: str = "auto",
    conj_mode: str = "auto",
    style_mode: str = "auto",
    subtype: str | None = None,
) -> list[Issue]:
    rules = load_rules()
    raw_lines = text.splitlines()
    masked_lines = mask_markdown_code(raw_lines)

    issues: list[Issue] = []
    issues.extend(check_conjunctions(masked_lines, doc_type, conj_mode))
    issues.extend(check_always_kana_and_kanji(masked_lines, rules, doc_type))
    issues.extend(check_okurigana_186(masked_lines, rules, doc_type, okuri_mode))
    issues.extend(check_punctuation_style_and_archaic(masked_lines, rules, doc_type, style_mode))
    if doc_type in ("A", "B") or re.search(r"^\s*(?:#{1,6}\s*)?第[0-9０-９一二三四五六七八九十]+条", text, re.M):
        issues.extend(check_article_structure(masked_lines, doc_type))
    issues.extend(check_non_article_requirements(masked_lines, doc_type, subtype))

    sev_rank = {"error": 0, "warn": 1, "info": 2}
    issues.sort(key=lambda i: (sev_rank[i.severity], i.line, i.rule))
    return issues


def format_text(issues: list[Issue], doc_type: str) -> str:
    errors = sum(1 for i in issues if i.severity == "error")
    warns = sum(1 for i in issues if i.severity == "warn")
    infos = sum(1 for i in issues if i.severity == "info")
    header = f"[legislate lint] Type {doc_type}: {errors} error(s), {warns} warn(s), {infos} info(s)"
    if not issues:
        return header + "\n問題なし（0件）。"
    lines = [header]
    for issue in issues:
        lines.append(f"L{issue.line} [{issue.severity.upper()}] {issue.rule}: {issue.message}")
        if issue.snippet:
            lines.append(f"  > {issue.snippet}")
    return "\n".join(lines)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="日本の法制執務・規範文書（Type A〜D）を決定論的に検査するリンター"
    )
    parser.add_argument("target", help="検査対象ファイルパス（標準入力は '-'）")
    parser.add_argument("--type", dest="doc_type", choices=["A", "B", "C", "D"], required=True, help="文書プロファイル類型")
    parser.add_argument("--subtype", choices=["pp", "tos", "notice"], default=None, help="Type B/C/D の詳細種別（任意）")
    parser.add_argument("--okurigana", choices=["auto", "strict", "full"], default="auto", help="186語の送り仮名検査モード")
    parser.add_argument("--conjunction", choices=["auto", "kanji", "kana"], default="auto", help="4接続詞の表記モード")
    parser.add_argument("--style", choices=["auto", "plain", "polite"], default="auto", help="文体モード（常体／敬体）")
    parser.add_argument("--format", dest="fmt", choices=["text", "json"], default="text", help="出力形式")

    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.target == "-":
        text = sys.stdin.read()
    else:
        path = pathlib.Path(args.target)
        if not path.is_file():
            print(f"Error: file not found: {path}", file=sys.stderr)
            return 2
        text = path.read_text(encoding="utf-8")

    issues = lint_text(
        text=text,
        doc_type=args.doc_type,
        okuri_mode=args.okurigana,
        conj_mode=args.conjunction,
        style_mode=args.style,
        subtype=args.subtype,
    )

    if args.fmt == "json":
        payload = {
            "type": args.doc_type,
            "summary": {
                "error": sum(1 for i in issues if i.severity == "error"),
                "warn": sum(1 for i in issues if i.severity == "warn"),
                "info": sum(1 for i in issues if i.severity == "info"),
            },
            "issues": [asdict(i) for i in issues],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_text(issues, args.doc_type))

    return 1 if any(i.severity == "error" for i in issues) else 0


if __name__ == "__main__":
    raise SystemExit(main())
