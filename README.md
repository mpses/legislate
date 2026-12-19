# legislate

日本の法制執務および規範文書（法令・条例・社内規程・契約書・利用規約・プライバシーポリシー・ガイドライン・公用文）の作成・校正・構造設計を支援するエージェントスキルです。

内閣法制局・両院法制局・文化審議会建議（令和4年「公用文作成の考え方」）・内閣訓令／長官決定・個人情報保護委員会ガイドライン等の公的一次資料で確立している共通基準をもとに、プログレッシブディスクロージャーのレイヤー構成と決定論的チェッカースクリプト（Python 3 標準ライブラリ完結）を組み合わせています。

## インストール

```bash
npx skills add mpses/legislate
```

グローバルに導入する場合は `-g` を付けます。

```bash
npx skills add mpses/legislate -g
```

## 特徴

### 1. 文書プロファイルに応じた4類型切替
対象文書を最初に次の4類型へ分類し、論理の一義性を保ったまま構造・表記・文体を切り替えます。

| 類型 | 対象文書の例 | 構造 | 表記・文体 |
|---|---|---|---|
| Type A（厳格条文型） | 法令・条例・規則・就業規則・定款・厳格な社内規程・B2B契約書 | 条・項・号 | 厳格法令モード・常体 |
| Type B（条文型・平易配慮） | 消費者向け利用規約・定型約款 | 条・項・号（見出し併設可） | 標準・平易モード（常体または敬体統一） |
| Type C（非条文型規範・開示文書） | プライバシーポリシー・見出し型利用規約・ガイドライン・運用ポリシー | 目次＋見出し階層＋箇条書き | 平易モード（敬体または常体統一） |
| Type D（現代公用文） | 通知・照会・回答・報告・案内・解説・広報 | 見出し＋横書き階層（`第1 ＞ 1 ＞ (1) ＞ ア ＞ (ア)`） | 公用文基準（対外は敬体、告示・訓令は常体） |

### 2. プログレッシブディスクロージャーのレイヤー構成
入口の [SKILL.md](skills/legislate/SKILL.md) を軽量に保ち、作業内容と文書類型に応じて必要なリファレンスだけを読み込みます。

| レイヤー | ファイル | 収録内容 |
|---|---|---|
| Layer 0（入口） | [`skills/legislate/SKILL.md`](skills/legislate/SKILL.md) | 4類型の判定手順、共通4原則、各層へのトリガー条件、スクリプト実行手順、完了チェックリスト |
| Layer 1（全類型共通） | [`references/logic-and-terms.md`](skills/legislate/references/logic-and-terms.md) | 及び／並びに・又は／若しくは、場合／とき／時、以上／未満・以前／前、その他／その他の、者／物／もの、義務・禁止述語、適用／準用、みなす／推定、即時性、ただし書・後段、定義スコープ |
| Layer 2（表記・文体） | [`references/notation-and-style.md`](skills/legislate/references/notation-and-style.md) | 厳格法令モードと平易モードの切替表、文脈判断を要する漢字／仮名、送り仮名方針、句読点・括弧と句点位置、数字・助数詞、常体／敬体 |
| Layer 3（条文型） | [`references/article-structure.md`](skills/legislate/references/article-structure.md) | 本則・附則・別表・様式、条・項・号・細分の階層、枝番号と削除、柱書、前・次・同参照、一部改正（改め文／新旧対照表）・経過措置 |
| Layer 4（非条文型・適用限界） | [`references/non-article-documents.md`](skills/legislate/references/non-article-documents.md) | 非条文型の選択基準、公用文横書き階層・Web見出し＋目次設計、消費者契約法・民法定型約款要件、個人情報保護法・PPCガイドライン要件、法令作法の適用限界 |
| 根拠出典マップ | [`references/sources.md`](skills/legislate/references/sources.md) | 各ルールの根拠となる公的一次資料と公式URL一覧 |

### 3. 決定論的スクリプト（外部依存なし）
列挙データの照合や構造チェックを目視に頼らず、Python 3.10+ の標準ライブラリだけで機械実行します。

| ファイル | 役割 |
|---|---|
| [`scripts/lint.py`](skills/legislate/scripts/lint.py) | 送り仮名186語・長官決定の用字制限106語・仮名書き語・4接続詞の階層と統一・読点／文体混在・条番号連番／参照先／禁止参照・括弧定義の前方参照・プライバシーポリシー／定型約款の基本要件を一括検査 |
| [`scripts/lookup.py`](skills/legislate/scripts/lookup.py) | 任意の語に対して送り仮名186語・通則7（304語）・用字制限・意味別使い分け・法令用語の基準を辞書照会 |
| [`scripts/data/rules.json`](skills/legislate/scripts/data/rules.json) | 公的一次資料から構造化したルール辞書 |

```bash
# 文書全体を決定論的にチェック
python3 skills/legislate/scripts/lint.py path/to/document.md --type A

# プライバシーポリシー（非条文型）をチェック
python3 skills/legislate/scripts/lint.py path/to/privacy.md --type C --subtype pp

# 個別の語のルールを検索
python3 skills/legislate/scripts/lookup.py 手続き
```

## ライセンス

[MIT License](LICENSE)
