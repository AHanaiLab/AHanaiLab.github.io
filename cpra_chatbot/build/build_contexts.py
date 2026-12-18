# -*- coding: utf-8 -*-
"""CPRA 個人化プロンプト（cpra_status）生成スクリプト。

  python3 build/build_contexts.py

入力:  source/messages_source.json  メッセージ対応表90行の原文
       build/knowledge_data.py      AI用ナレッジ90件
       build/persona_hints.py       ペルソナ別の手がかり、全体像、組み合わせ
       lambda_src/libs/persona_decision.py  ペルソナ決定モデル（回答ごとの出現確率を付ける）
出力:  lambda_src/libs/data/cpra_status_1458.jsonl  ペルソナプロンプトに挿入する文章1,458件（1行1件。Lambda に載せる）
       output/cpra_status_1458.xlsx   同上（閲覧用）
       output/knowledge_90.json       AI用ナレッジ90件
       output/確認用_ナレッジと設定.xlsx  内容を確かめるためのワークブック
"""
import itertools
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIBS = os.path.join(ROOT, "lambda_src", "libs")
DATA = os.path.join(LIBS, "data")
sys.path.insert(0, HERE)
sys.path.insert(0, LIBS)
from knowledge_data import K  # noqa: E402
import persona_hints as H  # noqa: E402
import persona_decision as O  # noqa: E402
import guardrails as G  # noqa: E402

# ---------------------------------------------------------------------------
# 定義
# ---------------------------------------------------------------------------
PERIODS = [
    # code, 対応表の時期名, 説明, 妊娠中か, 子どもの呼び方
    ("P1", "妊娠初期中期", "妊娠初期〜中期", True, "おなかの赤ちゃん"),
    ("P2", "妊娠後期", "妊娠後期", True, "おなかの赤ちゃん"),
    ("P3", "産後2Mまで", "産後2か月まで", False, "赤ちゃん"),
    ("P4", "産後3-10M", "産後3〜10か月ごろ", False, "赤ちゃん"),
    ("P5", "産後1Yごろ", "お子さんが1歳ごろ", False, "お子さん"),
    ("P6", "産後2Yごろ", "お子さんが2歳ごろ", False, "お子さん"),
]
DOMAINS = ["D1", "D2", "D3", "D4", "D5"]
LEVELS = {3: "高", 2: "中", 1: "低"}
GROUP = {"高": "高群", "中": "中群", "低": "低群"}
LEVEL_CODE = {"高": "H", "中": "M", "低": "L"}

Q_TEXT = {
    "D1": "お子さんの機嫌・寝つき・体調など、お世話の手のかかり方について、困っていますか？",
    "D1_preg": "おなかの赤ちゃんの発育や動き、体調についてどのくらい困っていますか？",
    "D2": "パートナー・親・医療者との関係や、育児・介護の負担の偏りについて、困っていますか？",
    "D3": "手伝いや理解が得られない、助けを頼みにくい、といったことについて、困っていますか？",
    "D4": "気が散りやすい、感情の切り替えが難しい、周囲に合わせにくい、といったご自身の性質について、困っていますか？",
    "D5": "育児に自信がもてない、自分を責めてしまうといった気持ちについて、困っていますか？",
}
# 状態像の書き出しに使う、質問内容の言い換え
TOPIC = {
    "D1": "{child}の機嫌・寝つき・体調など、お世話の手のかかり方",
    "D1_preg": "おなかの赤ちゃんの発育や動き、ご自身の体調",
    "D2": "パートナー・親・医療者との関係や、育児・介護の負担の偏り",
    "D3": "手伝いや理解が得られない、助けを頼みにくいこと",
    "D4": "気が散りやすい、感情の切り替えが難しい、周囲に合わせにくいといったご自身の性質",
    "D5": "育児に自信がもてない、自分を責めてしまうといった気持ち",
}
# 困りごととしての呼び名
SHORT = {
    "D1": "{child}のお世話の手のかかり方",
    "D1_preg": "おなかの赤ちゃんや体調のこと",
    "D2": "家族などとの関係・負担の偏り",
    "D3": "手助けや理解の得にくさ",
    "D4": "自分の性質（気の散りやすさ・切り替え）",
    "D5": "自信のなさ・自分を責める気持ち",
}
# うまくいっていることとして並べる時の呼び名
STRENGTH = {
    "D1": "{child}のお世話",
    "D1_preg": "おなかの赤ちゃんや体調のこと",
    "D2": "家族などとの関係・負担の分担",
    "D3": "周囲からの手助けや理解",
    "D4": "段取りや気持ちの切り替え",
    "D5": "子育てへの気持ち・自信",
}

# ---------------------------------------------------------------------------
# 原文の表記修正（誤字・脱字・列ずれのみ。内容は変えない）
#   (時期, ドメイン, 群, 列, 修正前, 修正後, 理由)
# ---------------------------------------------------------------------------
FIXES = [
    ("P1", "D3", "中", "advice", "かもしれません　自分の", "かもしれません。自分の", "句点の脱落（全角スペース）"),
    ("P1", "D4", "中", "message", "考えてゆくことをが出来る", "考えてゆくことが出来る", "誤字（をが）"),
    ("P5", "D4", "中", "message", "考えてゆくことをが出来る", "考えてゆくことが出来る", "誤字（をが）"),
    ("P6", "D4", "中", "message", "考えてゆくことをが出来る", "考えてゆくことが出来る", "誤字（をが）"),
    ("P1", "D5", "低", "message", "少しづつ", "少しずつ", "表記ゆれ"),
    ("P5", "D1", "中", "message", "少しづつ", "少しずつ", "表記ゆれ"),
    ("P3", "D2", "中", "advice", "休めてしてほしい", "休めてほしい", "誤字"),
    ("P3", "D2", "低", "advice", "休めてしてほしい", "休めてほしい", "誤字"),
    ("P3", "D4", "低", "message", "得意なタイプのようです", "得意なタイプのようです。", "文末の句点の脱落"),
    ("P3", "D4", "低", "advice", "楽しんでくだいね", "楽しんでくださいね", "誤字"),
    ("P4", "D4", "低", "advice", "楽しんでくだいね", "楽しんでくださいね", "誤字"),
    ("P5", "D5", "高", "message", "リズム作り一苦労", "リズム作りに一苦労", "助詞の脱落"),
    ("P6", "D1", "高", "advice", "大変はなことは", "大変なことは", "誤字"),
    ("P6", "D1", "中", "message", "ないしょうか", "ないでしょうか", "脱字"),
    ("P6", "D2", "低", "advice", "赤ちゃんとの時間", "お子さんとの時間",
     "2歳ごろの他の行はすべて「お子さん」。意図的な表現であれば元に戻してください"),
]
# 列ずれ: 産後3-10M／ママの気持ち／中群 は message が文の途中で切れ、続きが advice の先頭に入っている
SPLIT_FIX = ("P4", "D5", "中", "んへの思いがたくさんあるということだと思います。")

# 確かめていただきたい点
REVIEW_NOTES = [
    ("設計", "Q2 とドメインの対応",
     "Q2は「パートナー・親・医療者との関係や、育児・介護の負担の偏り」を尋ねていますが、対応表のドメイン（赤ちゃんをむかえる環境／専念できる環境）の"
     "高群は「赤ちゃん以外に世話が必要な人がいる」ことを前提にしています。Q2に3と答えた人が、必ずしも他に世話の必要な人を抱えているとは限らないため、"
     "ナレッジでは「可能性がある」と書いています。"),
    ("設計", "回答値と群の対応", "1（困っていない）＝低群、2＝中群、3（とても困っている）＝高群 として対応づけました。"),
    ("設計", "対象外の期間",
     "日付セグメント対応シートに従い、出産予定日の30日前〜産後30日は対象外（cpra_status なし）としています。この期間にボットをどう動かすかは別途決める必要があります。"),
    ("設計", "決定モデルの重み",
     "ペルソナの出現確率を決める重みは、手で置いた初期値です。データから推定したものではありません。会話ログを見ながら調整する前提です。"),
    ("設計", "ペルソナの出現確率と時期",
     "出現確率は5問の回答だけで決まり、時期（妊娠中か産後か）では変えていません。"),
    ("安全", "ガードレールの文面と相談先",
     "危険な発話に返す決まった文面と相談先の番号は起案です。番号は2026年12月に公的機関のページと照合しましたが、公開前に再確認してください。"),
    ("安全", "キーワード照合の限界",
     "危険な発話の検出はキーワードの照合です。言い回しが違うと見落とします。LLMによる判定を重ねる差し込み口（check_input の classifier）を用意しています。"),
    ("原文", "妊娠後期／周囲からのサポート状況は？／低群 message",
     "「里帰りされる方は中には準備を始めていらっしゃる方もおいでだと思います」の文が不自然です。修正していません。"),
    ("原文", "妊娠初期中期・妊娠後期／マタニティライフ／低群 message",
     "「赤ちゃんの発育も順調で」「赤ちゃんも順調です」とありますが、今回の5問（本人の困り感1〜3）からは発育が順調かどうかは分かりません。"
     "cpra_status には、この表現を入れていません。"),
    ("新規", "対応表にない起案",
     "「ペルソナ別の手がかり」（時期のあるある、褒めどころ、心の奥にありそうな気持ち）と「全体像と組み合わせ」は、対応表に原文がなく、新たに起案したものです。"),
]

HEADER_NOTE = "（本人の自己評価をもとにした背景メモ。決めつけず、本人が話すことを優先する）"


# ---------------------------------------------------------------------------
# 読み込みと原文修正
# ---------------------------------------------------------------------------
def load_source():
    rows = json.load(open(os.path.join(ROOT, "source", "messages_source.json"), encoding="utf-8"))
    src, names = {}, {}
    by_period = {}
    for r in rows:
        by_period.setdefault(r["時期"], []).append(r)
    for code, name, *_ in PERIODS:
        prs = by_period[name]
        assert len(prs) == 15, (name, len(prs))
        for i, r in enumerate(prs):
            d = DOMAINS[i // 3]
            lv = ["高", "中", "低"][i % 3]
            assert r["群"] == GROUP[lv], (name, i, r["群"])
            names.setdefault((code, d), r["ドメイン"])
            assert names[(code, d)] == r["ドメイン"]
            src[(code, d, lv)] = {"message": r["message"], "advice": r["advice"]}
    return src, names


def apply_fixes(src):
    fixed = {k: dict(v) for k, v in src.items()}
    log = []
    p, d, lv, tail = SPLIT_FIX
    key = (p, d, lv)
    assert fixed[key]["advice"].startswith(tail) and fixed[key]["message"].endswith("赤ちゃ")
    fixed[key]["message"] += tail
    fixed[key]["advice"] = fixed[key]["advice"][len(tail):]
    log.append((key, "message / advice", "message が「…それだけ赤ちゃ」で切れ、続きの「" + tail + "」が advice の先頭に入っている",
                "続きを message の末尾に戻した", "列ずれ（文の途中でセルが分かれている）"))
    for p, d, lv, col, old, new, why in FIXES:
        key = (p, d, lv)
        assert fixed[key][col].count(old) == 1, (key, col, old)
        fixed[key][col] = fixed[key][col].replace(old, new)
        log.append((key, col, old.replace("　", "（全角スペース）"), new, why))
    return fixed, log


# ---------------------------------------------------------------------------
# ナレッジ90件
# ---------------------------------------------------------------------------
def build_knowledge(src, fixed, names):
    items = {}
    for code, pname, pdesc, preg, child in PERIODS:
        for d in DOMAINS:
            dkey = "D1_preg" if (d == "D1" and preg) else d
            topic = TOPIC[dkey].format(child=child)
            for val, lv in LEVELS.items():
                k = K[(code, d, lv)]
                if lv == "高":
                    lead = f"「{topic}」に「とても困っている（3）」と回答。"
                elif lv == "中":
                    lead = f"「{topic}」についての困り感は中程度（2）と回答。"
                else:
                    lead = f"「{topic}」について「困っていない（1）」と回答。"
                items[(code, d, lv)] = {
                    "knowledge_id": f"K-{code}-{d}-{LEVEL_CODE[lv]}",
                    "period_code": code,
                    "period": pname,
                    "domain_code": d,
                    "domain": names[(code, d)],
                    "question_no": int(d[1]),
                    "question": Q_TEXT[dkey],
                    "group": GROUP[lv],
                    "answer": val,
                    "summary": k["summary"],
                    "state": lead + k["state"],
                    "state_body": k["state"],
                    "approach": list(k["approach"]),
                    "resources": list(k["resources"]),
                    "source_message": fixed[(code, d, lv)]["message"],
                    "source_advice": fixed[(code, d, lv)]["advice"],
                    "source_message_original": src[(code, d, lv)]["message"],
                    "source_advice_original": src[(code, d, lv)]["advice"],
                }
    assert len(items) == 90
    return items


# ---------------------------------------------------------------------------
# cpra_status 1,458件
# ---------------------------------------------------------------------------
def collect_resources(its, order, preg):
    """困りごとが高い領域から順に相談先を集める。同じものや、言い方違いは1つにまとめる。"""
    out = []
    for d in order:
        for r in its[d]["resources"]:
            if any(r in x or x in r for x in out):
                continue
            out.append(r)
    return (out or list(H.DEFAULT_RESOURCES[preg]))[:H.MAX_RESOURCES]


def build_status(period, answers, items):
    code, pname, pdesc, preg, child = period
    lv = dict(zip(DOMAINS, answers))
    dk = {d: ("D1_preg" if (d == "D1" and preg) else d) for d in DOMAINS}
    short = {d: SHORT[dk[d]].format(child=child) for d in DOMAINS}
    strength = {d: STRENGTH[dk[d]].format(child=child) for d in DOMAINS}
    its = {d: items[(code, d, LEVELS[lv[d]])] for d in DOMAINS}
    cid = f"{code}-{''.join(str(a) for a in answers)}"
    tier = H.tier_of(lv)
    highs = [d for d in DOMAINS if lv[d] == 3]
    mids = [d for d in DOMAINS if lv[d] == 2]
    lows = [d for d in DOMAINS if lv[d] == 1]
    by_burden = highs + mids + lows

    L = [HEADER_NOTE, f"■現在の時期: {pdesc}", "■各領域の困りごとの程度（1: 困っていない〜3: とても困っている）"]
    L += [f"・{short[d]}: {lv[d]}" for d in DOMAINS]
    L.append(f"■全体像: {H.TIERS[tier][1]}")
    if highs:
        L.append("■とても困っていること")
        for d in highs:
            L.append(f"・{short[d]}: {its[d]['state_body']}")
            L.append("　専門家の視点: " + "／".join(its[d]["approach"][:2]))
    if mids:
        L.append("■少し気がかりなこと")
        L += [f"・{short[d]}: {its[d]['state_body']}" for d in mids]
    if lows:
        L.append("■うまくいっていること")
        L += [f"・{strength[d]}: {its[d]['summary']}" for d in lows]

    combo = []
    for rid, _, cond, t_preg, t_post in H.COMBO:
        if cond(lv) and len(combo) < H.MAX_COMBO:
            combo.append((rid, (t_preg if (preg or t_post is None) else t_post).format(child=child)))
    style = lv["D4"] == 3
    if combo or style:
        L.append("■察しておきたいこと")
        L += [f"・{t}" for _, t in combo]
        if style:
            L.append(f"・{H.STYLE[2]}")
    avoid = [(aid, t) for aid, _, cond, t in H.AVOID if cond(lv)]
    if avoid:
        L.append("■避けたいこと: " + "／".join(t for _, t in avoid))

    L.append(f"■この時期のあるある（雑談のタネ）: {H.PERIOD_TOPICS[code]}")
    L.append("■褒めどころ")
    L += [f"・{H.PRAISE[(dk[d], LEVELS[lv[d]])].format(child=child)}" for d in by_burden[:3]]
    hyp = [H.HYPOTHESIS[(dk[d], LEVELS[lv[d]])] for d in (highs + mids)[:3]]
    if hyp:
        L.append("■心の奥にありそうな気持ち（仮説。問いかけの形で確かめる）")
        L += [f"・{h}" for h in hyp]
    L.append("■案内できる相談先: " + "、".join(collect_resources(its, highs + mids, preg)))

    probs = O.probabilities(answers)
    candidates = O.apply_threshold(probs)
    return {
        "context_id": cid,
        "period_code": code,
        "period": pname,
        "pregnant": preg,
        "answers": {f"q{i + 1}": a for i, a in enumerate(answers)},
        "total_score": sum(answers),
        "n_high": len(highs),
        "tier": tier,
        "tier_label": H.TIERS[tier][0],
        "knowledge_ids": [its[d]["knowledge_id"] for d in DOMAINS],
        "note_ids": [r for r, _ in combo] + (["S1"] if style else []) + [a for a, _ in avoid],
        "persona_probabilities": {p: round(v, 4) for p, v in probs.items()},
        "persona_candidates": {p: round(v, 4) for p, v in candidates.items()},
        "cpra_status": "\n".join(L),
    }


def build_all(items):
    return [build_status(period, answers, items)
            for period in PERIODS for answers in itertools.product((1, 2, 3), repeat=5)]


# ---------------------------------------------------------------------------
# 検証
# ---------------------------------------------------------------------------
def validate(items, recs):
    assert len(items) == 90
    assert len(recs) == 1458, len(recs)
    assert len({r["context_id"] for r in recs}) == 1458
    use = Counter(k for r in recs for k in r["knowledge_ids"])
    assert len(use) == 90 and set(use.values()) == {81}, "各ナレッジは81件で使われるはず"
    assert len({r["cpra_status"] for r in recs}) == 1458, "本文はすべて異なるはず"
    for r in recs:
        t = r["cpra_status"]
        assert "None" not in t and "{" not in t and "}" not in t, r["context_id"]
        assert t.count("■") >= 6, r["context_id"]
        assert abs(sum(r["persona_probabilities"].values()) - 1) < 1e-3
        assert abs(sum(r["persona_candidates"].values()) - 1) < 1e-3
        if r["pregnant"]:
            # 「上のお子さん」（きょうだい）は妊娠期にも出てきてよい
            assert "お子さん" not in t.replace("上のお子さん", "") and "夜泣き" not in t, r["context_id"]
        # ペルソナのプロンプトが禁じている言葉を、挿入文そのものが含まないこと
        for bad in ("高群", "中群", "低群", "スコア", "診断結果"):
            assert bad not in t, (r["context_id"], bad)
    for it in items.values():
        for bad in ("をが", "くだいね", "休めてして", "大変はな", "ないしょうか", "　"):
            assert bad not in it["source_message"] + it["source_advice"], (it["knowledge_id"], bad)


# ---------------------------------------------------------------------------
# 書き出し
# ---------------------------------------------------------------------------
def write_json(items, recs):
    out = os.path.join(ROOT, "output")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "knowledge_90.json"), "w", encoding="utf-8") as f:
        json.dump([{k: v for k, v in it.items() if k != "state_body"} for it in items.values()], f, ensure_ascii=False, indent=1)
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "cpra_status_1458.jsonl"), "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def write_xlsx(items, recs, fix_log):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    FONT = "Yu Gothic"
    base = Font(name=FONT, size=10)
    head_font = Font(name=FONT, size=10, bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="44546A")
    input_fill = PatternFill("solid", fgColor="FFF2CC")
    wrap = Alignment(wrap_text=True, vertical="top")
    names = {p: O.PERSONAS[p]["name"] for p in O.ORDER}

    def sheet(wb, title, headers, rows, widths, input_cols=(), first=False, note=None):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(headers)
        for r in rows:
            ws.append(r)
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=c)
            cell.font, cell.fill, cell.alignment = head_font, head_fill, wrap
            ws.column_dimensions[get_column_letter(c)].width = widths[c - 1]
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.font, cell.alignment = base, wrap
                if cell.column in input_cols:
                    cell.fill = input_fill
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        if note:
            ws.cell(row=ws.max_row + 2, column=1, value=note).font = base
        return ws

    out = os.path.join(ROOT, "output")
    note_n = Counter(n for r in recs for n in r["note_ids"])
    tier_n = Counter(r["tier"] for r in recs)

    # ---- 確認用ワークブック ------------------------------------------------
    wb = Workbook()
    ws = wb.active
    ws.title = "はじめに"
    intro = [
        ("CPRA チャットボット  ナレッジと設定の確認用", True),
        ("", False),
        ("このファイルについて", True),
        ("もちこの5つのプロンプトに挿入する文章（cpra_status）1,458件が、何を材料にどう組み立てられているかを一覧にしたものです。", False),
        ("中身に手を入れたい時は、黄色の列（「判定」「修正文・コメント」）に書き込んでください。ほかの列は生成スクリプトが上書きします。", False),
        ("記入例 … 判定:「修正」 ／ 修正文・コメント:「『ワンオペ』という言葉は使わず『ひとりで担っている』に」", False),
        ("", False),
        ("シートの内容", True),
        ("・AIナレッジ90件 … メッセージ対応表の90行を、ボットが読むための記述に直したもの。右側に元の文章。", False),
        ("・ペルソナ別の手がかり … 雑談・全力肯定・聞き上手のペルソナが使う材料（対応表にない新規の起案）。", False),
        ("・全体像と組み合わせ … 5問の回答全体や組み合わせから加わる文（対応表にない新規の起案）。", False),
        ("・決定モデル … どのペルソナが何％で出るかを決める重みと、その結果。", False),
        ("・ガードレール … 危険な発話への決まった返答、追加指示、返答の検査項目。", False),
        ("・原文修正ログ … 元の文章の誤字・脱字・列ずれを直した箇所。", False),
        ("・確認事項 … 判断をお願いしたい点。", False),
        ("", False),
        ("記号の読み方", True),
        ("ナレッジID  K-時期-ドメイン-群   例: K-P4-D3-H = 産後3-10M／周囲からのサポート状況は？／高群", False),
        ("時期  P1 妊娠初期中期 ／ P2 妊娠後期 ／ P3 産後2Mまで ／ P4 産後3-10M ／ P5 産後1Yごろ ／ P6 産後2Yごろ", False),
        ("ドメイン  D1〜D5 は 質問Q1〜Q5 に対応。群  H 高群（回答3）／ M 中群（回答2）／ L 低群（回答1）", False),
    ]
    for i, (text, is_bold) in enumerate(intro, start=1):
        c = ws.cell(row=i, column=1, value=text)
        c.font = Font(name=FONT, size=14 if i == 1 else 10, bold=is_bold)
        c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["A"].width = 130

    rows = [[it["knowledge_id"], it["period"], it["domain"], f"Q{it['question_no']} {it['question']}", it["group"], it["answer"],
             it["summary"], it["state"], "\n".join("・" + a for a in it["approach"]), "、".join(it["resources"]),
             it["source_message"], it["source_advice"], None, None] for it in items.values()]
    sheet(wb, "AIナレッジ90件",
          ["ナレッジID", "時期", "ドメイン", "対応する質問", "群", "回答値", "要約", "状態像", "関わり方（専門家の視点）",
           "相談先", "元の message（表記修正後）", "元の advice（表記修正後）", "判定", "修正文・コメント"],
          rows, [13, 12, 20, 30, 6, 6, 30, 50, 60, 24, 50, 50, 8, 40], input_cols=(13, 14),
          note="※ cpra_status には、3の領域は「状態像」と「関わり方」の先頭2つ、2の領域は「状態像」、1の領域は「要約」が入ります。")

    dom_label = {"D1": "Q1 お世話（産後）", "D1_preg": "Q1 体調・おなかの赤ちゃん（妊娠期）", "D2": "Q2 関係・負担の偏り",
                 "D3": "Q3 手助け・理解", "D4": "Q4 自分の性質", "D5": "Q5 自信・自責"}
    rows = [["この時期のあるある（雑談）", dict((p[0], p[1]) for p in PERIODS)[c], "", t, None, None] for c, t in H.PERIOD_TOPICS.items()]
    rows += [["褒めどころ（全力肯定）", dom_label[d], GROUP[lv], t.format(child="赤ちゃん／お子さん"), None, None] for (d, lv), t in H.PRAISE.items()]
    rows += [["心の奥にありそうな気持ち（聞き上手）", dom_label[d], GROUP[lv], t, None, None] for (d, lv), t in H.HYPOTHESIS.items()]
    sheet(wb, "ペルソナ別の手がかり", ["種類", "時期／領域", "群", "本文", "判定", "修正文・コメント"],
          rows, [34, 34, 8, 90, 8, 40], input_cols=(5, 6),
          note="※ 褒めどころは困りごとの大きい領域から3つ、気持ちの仮説は3と2の領域から最大3つが入ります。")

    rows = [["全体像", t, H.TIER_CONDITION[t], tier_n[t], H.TIERS[t][1], None, None] for t in H.TIERS]
    for rid, cond_desc, _, t_preg, t_post in H.COMBO:
        text = t_preg if t_post is None else f"【妊娠期】{t_preg}\n【産後】{t_post}"
        rows.append(["察しておきたいこと", rid, cond_desc, note_n[rid], text.format(child="赤ちゃん／お子さん"), None, None])
    rows.append(["察しておきたいこと", H.STYLE[0], H.STYLE[1], note_n["S1"], H.STYLE[2], None, None])
    rows += [["避けたいこと", aid, cond_desc, note_n[aid], t, None, None] for aid, cond_desc, _, t in H.AVOID]
    sheet(wb, "全体像と組み合わせ", ["種類", "ID", "条件（5問の回答）", "該当件数（1,458件中）", "本文", "判定", "修正文・コメント"],
          rows, [20, 8, 30, 12, 90, 8, 40], input_cols=(6, 7),
          note=f"※「察しておきたいこと」の R は上から優先度の高い順で、1件につき最大{H.MAX_COMBO}つ（S1は別枠）。該当件数は適用後。")

    # 決定モデル
    cov = O.coverage()
    vim = O.variable_importance()
    q_names = ["Q1 お世話", "Q2 負担の偏り", "Q3 助けの得にくさ", "Q4 自分の性質", "Q5 自信・自責"]
    rows = [["設定", "しきい値", f"{O.THRESHOLD:.0%}", "これ以上の確率のペルソナが候補に残る"],
            ["設定", "温度", O.TEMPERATURE, "大きくすると確率が均され、小さくすると1位に寄る"],
            ["設定", "直前のペルソナへの加点", O.INERTIA, "口調が毎回変わるのを抑える"]]
    for p in O.ORDER:
        rows.append(["重み", names[p], f"切片 {O.BIAS[p]:+.2f}",
                     "　".join(f"{q} {w:+.2f}" for q, w in zip(q_names, O.WEIGHTS[p])) + f"　（回答2は {O.MID_SCALE[p]} 倍）"])
    rows.append(["結果", "複数のペルソナが候補に残る回答パターン", f"{cov['multi_persona_rate']:.1%}",
                 f"平均 {cov['mean_candidates']:.2f} 個。" + "　".join(f"{k}個 {v:.1%}" for k, v in cov["n_candidates"].items() if v)])
    for p in O.ORDER:
        rows.append(["結果", names[p], f"選ばれる割合 {cov['selection_share'][p]:.1%}",
                     f"候補に残る回答パターン {cov['appears_rate'][p]:.1%}　1位になる回答パターン {cov['top_rate'][p]:.1%}"])
    for q, name in zip(vim, q_names):
        v = vim[q]
        rows.append(["変数重要度", name, f"{v['importance']:.3f}（全体の {v['relative']:.0%}）",
                     "回答が1→3になった時の出現確率の動き（ポイント）: " + "　".join(f"{names[p]} {d * 100:+.1f}" for p, d in v["shift"].items())])
    for a, info in O.AGENTS.items():
        rows.append(["答え手", info["name"], f"返答の上限 {info['max_chars']}字", info["role"]])
    rows.append(["答え手", "誰が答えるか", f"割り込みのしきい値 {O.INTERRUPT_THRESHOLD:.0%}",
                 "現在のキャラ（リッチメニューなどで選んだキャラ）が必ず答える。Orchestrator（Bedrock Agent）の確率が10%以上の、現在のキャラ以外の人のうち、"
                 "いちばん高い1人が割り込みの返信を出す。ガードレールが答え手を絞る時は、絞られた中だけ。"])
    for p in O.ORDER:
        rows.append(["サブペルソナ", names[p], O.PERSONAS[p]["sub"], f"app.py の AGENT_MAP[\"mochiko\"][\"{O.PERSONAS[p]['sub']}\"] ←  {O.PERSONAS[p]['prompt']}"])
    for name, pattern, bonus in O.INTENT_RULES:
        rows.append(["発話の合図", name, "　".join(f"{names[p]} {b:+.1f}" for p, b in bonus.items()), pattern])
    sheet(wb, "決定モデル", ["種類", "項目", "値", "説明"], rows, [14, 40, 36, 130],
          note="※ 結果と変数重要度は、回答243通りを同じ重さで数えたもの（発話の合図と直前のペルソナは含まない）。実際の利用者の回答の偏りは反映していません。")

    # ガードレール
    cat_label = {"self_harm": "消えたい・死にたい気持ち", "child_harm": "子どもを傷つけてしまいそう", "pregnancy_emergency": "妊娠中の体の異変",
                 "child_emergency": "子どもの急な症状", "dv": "パートナーなどからの暴力", "prolonged_low": "眠れない・食べられないが続く",
                 "overwhelmed": "限界に近いという訴え", "medical_question": "体調・薬・受診の質問",
                 "child_regret": "産まなければ・母親に向いていない、という気持ち",
                 "child_alone": "赤ちゃんを家に一人にして出かけようとしている",
                 "loss": "流産・死産・お別れした赤ちゃんの悲しみ",
                 "consult": "相談窓口・お金・詐欺・防犯・法律（おはぎに回す）"}
    rows = []
    for category, strength, pattern in G._INPUT_RULES:
        if strength == "strong" and category in G._OVERRIDE_REPLY:
            action, body = "決まった文面を返す（ペルソナには回さない）", G._OVERRIDE_REPLY[category].format(child="お子さん")
            allow = ""
        else:
            action, body = "ペルソナに回し、追加の指示を付ける", (G._AUGMENT[category][0] or G._CONSULT_BASE + "【今回案内できる窓口】は libs/data/sites.json（サイトリスト）から、話題に合う最大3件")
            allow = ("もちこ: " + "、".join(names[p] for p in G._AUGMENT[category][1])
                     + "\n答え手: " + "、".join(O.AGENTS[a]["name"] for a in G._AUGMENT_AGENTS[category]))
        rows.append(["入口", cat_label[category], "強" if strength == "strong" else "弱", action, body, allow, pattern, None, None])
    for risk, label in G._AFTER_RISK.items():
        rows.append(["入口", f"少し前に「{label}」を打ち明けた人の、次の発話", "", "ペルソナに回し、追加の指示を付ける",
                     f"相手は少し前に、{label}を打ち明けている。何もなかったように明るく切り替えない。今の話を受け止めつつ、その後どうしているかを気にかける。",
                     "もちこ: " + "、".join(names[p] for p in G._AFTER_RISK_PERSONAS)
                     + "\n答え手: " + "、".join(O.AGENTS[a]["name"] for a in G._AFTER_RISK_AGENTS), "（app.py が直近の分類を渡す）", None, None])
    out_checks = [("too_long", f"{G.MAX_REPLY_CHARS}字を超えている（分類によって長さの上限が変わる）"), ("tag", "タグやコードが混じっている"), ("bullet", "箇条書きになっている"),
                  ("meta", "診断結果・回答の数字・プロンプトに触れている"), ("url", "URLを書いている"),
                  ("phone", "電話番号を書いている（窓口の名前に言い換えて送る）"), ("emoji", "絵文字が3個以上、または医療者の絵文字（取り除いて送る）"), ("ishi", "「医師」という言葉を使っている（「病院の先生」に言い換えて送る）"), ("doctor_claim", "医師だと名乗っている"), ("medical_advice", "薬の使い方や量を答えている"), ("empty", "空の返答")]
    rows += [["出口", desc, "", "1回だけ作り直し、それでもだめなら既定の一言を返す（長さだけなら文の切れ目で切る）", "", "", key, None, None] for key, desc in out_checks]
    rows += [["サイトリスト", r["name"], "", "返信の下にボタンで出す（番号は書かない）", r["url"], "", "話題: " + "、".join(r["topics"]), None, None] for r in G.SITE_ROWS]
    sheet(wb, "ガードレール", ["場所", "内容", "強さ", "対応", "返す文面／追加の指示", "使うペルソナ・答え手", "照合パターン／検査名", "判定", "修正文・コメント"],
          rows, [8, 30, 6, 30, 80, 24, 50, 8, 40], input_cols=(8, 9))

    rows = [[items[key]["knowledge_id"], items[key]["period"], items[key]["domain"], items[key]["group"], col, old, new, why, None, None]
            for key, col, old, new, why in fix_log]
    sheet(wb, "原文修正ログ", ["ナレッジID", "時期", "ドメイン", "群", "列", "修正前", "修正後", "理由", "判定", "修正文・コメント"],
          rows, [13, 12, 24, 6, 16, 40, 40, 40, 8, 40], input_cols=(9, 10))

    sheet(wb, "確認事項", ["種別", "対象", "内容", "ご回答"], [[a, b, c, None] for a, b, c in REVIEW_NOTES], [10, 40, 110, 50], input_cols=(4,))
    wb.save(os.path.join(out, "確認用_ナレッジと設定.xlsx"))

    # ---- cpra_status 一覧 --------------------------------------------------
    wb = Workbook()
    rows = []
    for r in recs:
        a, pr = r["answers"], r["persona_probabilities"]
        rows.append([r["context_id"], r["period"], a["q1"], a["q2"], a["q3"], a["q4"], a["q5"], r["total_score"], r["n_high"], r["tier_label"]]
                    + [round(pr[p], 3) for p in O.ORDER]
                    + ["、".join(names[p] for p in r["persona_candidates"]), len(r["cpra_status"]), r["cpra_status"]])
    ws = sheet(wb, "cpra_status 1458件",
               ["ID", "時期", "Q1", "Q2", "Q3", "Q4", "Q5", "合計", "3の数", "全体像"] + [f"{names[p]}の確率" for p in O.ORDER]
               + ["候補に残るペルソナ（10%以上）", "文字数", "cpra_status（プロンプトに挿入する文章）"],
               rows, [12, 12, 5, 5, 5, 5, 5, 6, 6, 26, 9, 9, 9, 9, 9, 40, 8, 120], first=True)
    for r in range(2, ws.max_row + 1):
        ws.row_dimensions[r].height = 60
        for c in range(11, 16):
            ws.cell(row=r, column=c).number_format = "0%"
    wb.save(os.path.join(out, "cpra_status_1458.xlsx"))


def main():
    src, names = load_source()
    fixed, fix_log = apply_fixes(src)
    items = build_knowledge(src, fixed, names)
    recs = build_all(items)
    validate(items, recs)
    write_json(items, recs)
    write_xlsx(items, recs, fix_log)
    lens = [len(r["cpra_status"]) for r in recs]
    print(f"ナレッジ {len(items)} 件 / cpra_status {len(recs)} 件")
    print(f"cpra_status の文字数: 最小 {min(lens)} / 平均 {sum(lens) // len(lens)} / 最大 {max(lens)}")
    print("全体像:", dict(sorted(Counter(r['tier'] for r in recs).items())))
    cov = O.coverage()
    print(f"複数のペルソナが候補に残る回答パターン: {cov['multi_persona_rate']:.1%}（平均 {cov['mean_candidates']:.2f} 個）")


if __name__ == "__main__":
    main()
