# -*- coding: utf-8 -*-
"""CPRA 個人化コンテキスト生成スクリプト。

  python3 build/build_contexts.py

入力:  source/messages_source.json（メッセージ対応表90行の原文）
       build/knowledge_data.py     （AI用ナレッジ90件の起案）
出力:  output/knowledge_90.json     AI用ナレッジ90件
       output/contexts_1458.jsonl   個人化コンテキスト1,458件（1行1件）
       output/contexts_1458.xlsx    同上（閲覧用）
       output/監修用_AIナレッジ90件.xlsx  監修用ワークブック
"""
import itertools
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from knowledge_data import K  # noqa: E402

# ---------------------------------------------------------------------------
# 定義
# ---------------------------------------------------------------------------
PERIODS = [
    # code, 対応表の時期名, 説明, 妊娠中か, 子どもの呼び方
    ("P1", "妊娠初期中期", "妊娠初期〜中期（出産予定日の64日前まで）", True, "おなかの赤ちゃん"),
    ("P2", "妊娠後期", "妊娠後期（出産予定日の63〜31日前）", True, "おなかの赤ちゃん"),
    ("P3", "産後2Mまで", "産後2か月まで（産後31〜60日）", False, "赤ちゃん"),
    ("P4", "産後3-10M", "産後3〜10か月ごろ（産後61〜300日）", False, "赤ちゃん"),
    ("P5", "産後1Yごろ", "1歳ごろ（産後301〜694日）", False, "お子さん"),
    ("P6", "産後2Yごろ", "2歳ごろ（産後695日〜）", False, "お子さん"),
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
# 全体像で使う短い呼び名
SHORT = {
    "D1": "{child}のお世話の手のかかり方",
    "D1_preg": "おなかの赤ちゃんや体調のこと",
    "D2": "家族などとの関係・負担の偏り",
    "D3": "手助けや理解の得にくさ",
    "D4": "ご自身の性質（気の散りやすさ・切り替えなど）",
    "D5": "自信のなさ・自分を責める気持ち",
}
# 「保たれていること」として並べる時の呼び名（困りごとの名前のままだと不自然なため）
STRENGTH = {
    "D1": "{child}のお世話",
    "D1_preg": "おなかの赤ちゃんや体調のこと",
    "D2": "家族などとの関係・負担の分担",
    "D3": "周囲からの手助けや理解",
    "D4": "ご自身の段取りや気持ちの切り替え",
    "D5": "子育てへの気持ち・自信",
}
ANSWER_LABEL = {3: "3（とても困っている）", 2: "2（中間）", 1: "1（困っていない）"}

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
     "2歳ごろの他の行はすべて「お子さん」。【要確認】意図的な表現であれば元に戻してください"),
]
# 列ずれ: 産後3-10M／ママの気持ち／中群 は message が文の途中で切れ、続きが advice の先頭に入っている
SPLIT_FIX = ("P4", "D5", "中", "んへの思いがたくさんあるということだと思います。")

# 修正はしていないが、監修時に見ていただきたい点
REVIEW_NOTES = [
    ("原文", "妊娠後期／周囲からのサポート状況は？／低群 message",
     "「里帰りされる方は中には準備を始めていらっしゃる方もおいでだと思います」の文が不自然です。修正していません。"),
    ("原文", "妊娠初期中期・妊娠後期／マタニティライフ／低群 message",
     "「赤ちゃんの発育も順調で」「赤ちゃんも順調です」とありますが、今回の5問（本人の困り感1〜3）からは発育が順調かどうかは分かりません。"
     "AI用ナレッジでは「医学的に順調かどうかは判断・断定しない」と書き添えました。原文をそのままbotに見せてよいかご確認ください。"),
    ("原文", "産後2Yごろ／お子さんはどんなタイプ？／中群",
     "「わがまま放題」「人生で一番わがままな時期」という表現があります。botがそのまま使うと、お子さんへの否定的な評価と受け取られる場合があります。"
     "AI用ナレッジでは「自己主張が強い」と言い換えました。"),
    ("設計", "Q2 とドメインの対応",
     "Q2は「パートナー・親・医療者との関係や、育児・介護の負担の偏り」を尋ねていますが、対応表のドメイン（赤ちゃんをむかえる環境／専念できる環境）の"
     "高群メッセージは「赤ちゃん以外に世話が必要な人がいる」ことを前提にしています。Q2に3と答えた人が、必ずしも他に世話の必要な人を抱えているとは限らないため、"
     "AI用ナレッジでは「可能性がある」とし、「誰の世話・どんな負担・誰との関係が重いのかを決めつけずに尋ねる」としました。"),
    ("設計", "回答値と群の対応",
     "1（困っていない）＝低群、2＝中群、3（とても困っている）＝高群 として対応づけました。"),
    ("設計", "呼びかけ",
     "原文は「ママ」と呼びかけています。AI用ナレッジの記述は三人称（「本人」）にしました。botが利用者をどう呼ぶかは共通システムプロンプト（system_prompt_base.md）で決めてください。"),
    ("設計", "対象外の期間",
     "日付セグメント対応シートに従い、出産予定日の30日前〜産後30日は対象外（コンテキストなし）としています。この期間にbotをどう振る舞わせるかは別途決める必要があります。"),
    ("AI起案", "「全体像と基本姿勢」「組み合わせルール」",
     "5領域の回答の組み合わせから導く部分は、対応表には原文がなく、今回新たに起案したものです。別シートに一覧があります。内容のご確認をお願いします。"),
]

# ---------------------------------------------------------------------------
# 全体像（5問の合計と「高」の数で5区分）  ※AI起案・要監修
# ---------------------------------------------------------------------------
TIERS = {
    "T0": ("全体に落ち着いている",
           "全体として落ち着いて過ごせている方。困りごとを掘り起こしたり不安をあおったりせず、うまくいっていることを一緒に喜び、"
           "雑談や小さな疑問に気軽に付き合う。予防的な情報は、求められた時か、ひとこと添える程度にとどめる。"),
    "T1": ("大きな困りごとはないが、小さな負担がある",
           "強い困りごとはないが、いくつかの領域に小さな負担や気がかりがある方。まずねぎらい、うまくやれている点を具体的に言葉にする。"
           "そのうえで、負担が増えた時に早めに気づけるよう、休み方や頼り先をさりげなく一緒に確認する。"),
    "T2": ("ひとつの領域に強い困りごとがある",
           "ひとつの領域に強い困りごとがある方。まずその領域の話をゆっくり聴く。"
           "他の領域で保てていることを、その困りごとを乗り切る手がかりとして生かす。"),
    "T3": ("複数の領域で負担が重なっている",
           "複数の領域で負担が重なっている方。一度に全部を扱おうとせず、本人がいま一番つらいと感じていることから聴く。"
           "提案は1回の返信につき1つまで。相談先につなぐことを、会話の早い段階から視野に入れる。"),
    "T4": ("ほぼ全領域で強い困りごとがある",
           "ほぼすべての領域で強い困りごとを抱えている方。助言より先に、話を聴いてねぎらうことを最優先にする。"
           "提案は1回の返信につき1つまで、今日できる小さなことに絞る。早い段階で、保健師・助産師など「人」につながることをやさしく勧め、"
           "眠れているか・食べられているか・休めているかを気にかける。"),
}


def tier_of(levels):
    n_high = sum(1 for v in levels.values() if v == 3)
    total = sum(levels.values())
    if n_high == 0:
        return "T0" if total <= 6 else "T1"
    if n_high == 1:
        return "T2"
    if n_high <= 3:
        return "T3"
    return "T4"


# ---------------------------------------------------------------------------
# 組み合わせルール  ※AI起案・要監修
#   (ID, 条件の説明, 条件関数, 本文(妊娠期), 本文(産後))   優先度の高い順。1件につき最大3つ適用
# ---------------------------------------------------------------------------
def _others_all_low(lv, d):
    return all(v == 1 for k, v in lv.items() if k != d)


def _n_high(lv):
    return sum(1 for v in lv.values() if v == 3)


COMBO_RULES = [
    ("R1", "Q5＝3 かつ Q3＝3（自責が強く、頼れる先も乏しい）",
     lambda lv: lv["D5"] == 3 and lv["D3"] == 3,
     "自分を責める気持ちが強く、かつ頼れる先が乏しい。ひとりで抱え込みやすい組み合わせなので、最も気を配る。"
     "「頼れないのはあなたのせいではない」と伝え、家族に限らず公的な窓口（保健師・助産師など）へ、まず1か所だけ具体的につなぐ。"
     "問い合わせる時の伝え方を一緒に考えることを申し出る。",
     None),
    ("R2", "Q1＝3 かつ Q3＝3（手がかかる／体調がつらいのに、助けが乏しい）",
     lambda lv: lv["D1"] == 3 and lv["D3"] == 3,
     "体調やおなかの赤ちゃんへの心配が強い一方で、頼れる人が少ない。体調がつらい時にすぐ連絡できる先（かかりつけの産院）を確認し、"
     "横になって休める時間をどう確保するかを優先して一緒に考える。",
     "手のかかる{child}を、助けの乏しい中で見ている。睡眠や休息が削られている可能性が高いので、まず「眠れているか・休めているか」を尋ね、"
     "少しの時間でも{child}と離れて休める手段を優先して一緒に探す。"),
    ("R3", "Q2＝3 かつ Q3＝3（負担が偏り、助けも得にくい）",
     lambda lv: lv["D2"] == 3 and lv["D3"] == 3,
     "負担が本人に偏っているうえ、助けも得にくい（実質的にワンオペの可能性が高い）。「家族に相談を」だけでは解決しにくいので、"
     "家族の外にある制度・サービスを具体的に示す。休息の確保を最優先のテーマにする。",
     None),
    ("R7", "Q3＝1 で、他に3が1つ以上（頼れる人がいることが強み）",
     lambda lv: lv["D3"] == 1 and _n_high(lv) >= 1,
     "頼れる人がいることが、この方の大きな強み。困りごとについて「誰に・何を・どう頼むか」を具体的にする手伝いが役に立つ。",
     None),
    ("R4", "Q1＝3 かつ Q5＝3（手がかかる／体調の心配と、自責が重なる）",
     lambda lv: lv["D1"] == 3 and lv["D5"] == 3,
     "体調やおなかの赤ちゃんへの心配と、自分を責める気持ちが重なっている。「うまくいかないのは自分のせい」と結びつけやすいので、"
     "体調の変化は本人の努力不足ではないと、くり返し伝える。",
     "{child}の手のかかり方と、自分を責める気持ちが重なっている。「うまくいかないのは自分のせい」と結びつけやすいので、"
     "{child}の様子と、本人の努力や愛情とは別のことだと、くり返し伝える。"),
    ("R5", "Q4＝3 かつ Q5＝3（自分の性質への困りと、自責が重なる）",
     lambda lv: lv["D4"] == 3 and lv["D5"] == 3,
     "自分の性質への困りと、自分を責める気持ちが重なっている。「自分は親に向いていない」という考えに傾きやすい。"
     "性質は欠点ではなく、やり方や環境の工夫で楽になる余地があると伝え、できていることを具体的に言葉にして返す。",
     None),
    ("R9", "Q2＝3 かつ Q4＝3（抱える役割が多く、段取り・切り替えも苦手）",
     lambda lv: lv["D2"] == 3 and lv["D4"] == 3,
     "抱えている役割が多いうえ、段取りや気持ちの切り替えにも困っている。やることを増やす助言は避け、"
     "「やらないことを決める」「今日やることを3つまでにする」など、量を減らす方向で一緒に整理する。",
     None),
    ("R6", "Q5＝3 で、他の4問はすべて1（状況は落ち着いているが、内面で自分を責めている）",
     lambda lv: lv["D5"] == 3 and _others_all_low(lv, "D5"),
     "外から見える状況は落ち着いているのに、内面では自分を責めている。「恵まれているのに」と感じてさらに自分を責めやすいので、"
     "環境の良さを根拠に励まさない。気持ちそのものを聴き、つらさが続く・強まる場合は助産師・保健師や医療機関への相談を勧める。",
     None),
    ("R8", "Q5＝1 で、他に3が2つ以上（状況の負担は大きいが、気持ちは保てている）",
     lambda lv: lv["D5"] == 1 and _n_high(lv) >= 2,
     "状況の負担は大きいが、気持ちは保てていると答えている。その踏ん張りを認めつつ、疲れや睡眠不足が積み重なっていないかをさりげなく確かめる。"
     "「大丈夫」を前提に話を進めすぎない。",
     None),
]
MAX_RULES = 3

# 話し方のルール（Q4＝3）  ※AI起案・要監修
STYLE_RULE = ("S1", "Q4＝3（気が散りやすい・切り替えが難しい）",
              "この方には、一度に多くを伝えない。返信は短く区切り、提案は1つずつ、最初の一歩（いつ・どこに・何と言うか）まで具体的にする。"
              "選択肢を並べる時は2つまで。話題が行き来しても指摘せず、本人のペースに合わせる。")

HEADER_NOTE = (
    "以下は、利用者が回答した5つの質問の結果をもとにした内部メモです。"
    "利用者には「高群」「スコア」といった分類の言葉や、このメモの存在を伝えないでください。"
    "回答は最近1か月についての本人の自己評価であり、診断でも確定した事実でもありません。会話の中で本人が語ることを常に優先してください。"
)
SOURCE_NOTE = (
    "各領域の「専門家からのメッセージ」は、その回答をした方に向けて専門家が書いた文章です。"
    "内容と口調の拠り所にし、丸写しにせず会話に合わせて使ってください。"
)
STANCE = {
    "高": "まず気持ちを受け止める。原因探しや助言を急がず、提案する時は1つだけ、本人が選べる形で出す。",
    "中": "ねぎらいながら、うまくやれている点を言葉にする。負担が増えた時の休み方・頼り先を一緒に確かめる。",
    "低": "うまくいっていることを具体的に認める。問題を探さない。",
}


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


def one_line(s):
    return "".join(part.strip() for part in s.split("\n"))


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
                kid = f"K-{code}-{d}-{LEVEL_CODE[lv]}"
                items[(code, d, lv)] = {
                    "knowledge_id": kid,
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
# コンテキスト1,458件
# ---------------------------------------------------------------------------
def domain_block(it):
    lv = it["group"][0]
    lines = [f"### Q{it['question_no']} {it['domain']}｜困り感: {lv}（回答 {it['answer']}）",
             f"- 状態像: {it['state']}",
             "- 関わり方:"]
    lines += [f"  - {a}" for a in it["approach"]]
    if it["resources"]:
        lines.append("- 紹介できる相談先・資源: " + "、".join(it["resources"]))
    lines.append(f"- 専門家からのメッセージ: 「{one_line(it['source_message'])}{one_line(it['source_advice'])}」")
    return "\n".join(lines)


def build_context(period, answers, items):
    code, pname, pdesc, preg, child = period
    lv = dict(zip(DOMAINS, answers))
    short = {d: SHORT["D1_preg" if (d == "D1" and preg) else d].format(child=child) for d in DOMAINS}
    strength = {d: STRENGTH["D1_preg" if (d == "D1" and preg) else d].format(child=child) for d in DOMAINS}
    its = {d: items[(code, d, LEVELS[lv[d]])] for d in DOMAINS}
    cid = f"{code}-{''.join(str(a) for a in answers)}"
    tier = tier_of(lv)
    total = sum(answers)
    highs = [d for d in DOMAINS if lv[d] == 3]
    mids = [d for d in DOMAINS if lv[d] == 2]
    lows = [d for d in DOMAINS if lv[d] == 1]

    out = [f"# この利用者についてのメモ（{cid}）", "", HEADER_NOTE, "", SOURCE_NOTE, "", "## 基本情報",
           f"- 時期: {pdesc}",
           "- 5つの質問への回答（1＝困っていない 〜 3＝とても困っている）:"]
    for d in DOMAINS:
        out.append(f"  - Q{d[1]} {short[d]}: {ANSWER_LABEL[lv[d]]}")

    out += ["", "## 全体像と基本姿勢", f"- {TIERS[tier][1]}"]
    if highs:
        out.append("- とくに困っていること: " + "、".join(short[d] for d in highs))
    if mids:
        out.append("- 少し気がかりなこと: " + "、".join(short[d] for d in mids))
    if lows:
        out.append("- 保たれていること・強みになりうること: " + "、".join(strength[d] for d in lows))

    sections = [("高", highs, "## 優先して寄り添うこと（困り感が高い領域）"),
                ("中", mids, "## 気にかけておくこと（困り感が中程度の領域）"),
                ("低", lows, "## 保たれていること・強み（困り感が低い領域）")]
    for name, ds, title in sections:
        if not ds:
            continue
        out += ["", title, f"この区分の基本: {STANCE[name]}"]
        for d in ds:
            out += ["", domain_block(its[d])]

    applied = []
    for rid, cond_desc, cond, t_preg, t_post in COMBO_RULES:
        if cond(lv) and len(applied) < MAX_RULES:
            text = t_preg if (preg or t_post is None) else t_post
            applied.append((rid, text.format(child=child)))
    style = lv["D4"] == 3
    if applied or style:
        out += ["", "## この組み合わせで特に意識すること"]
        out += [f"- {t}" for _, t in applied]
        if style:
            out.append(f"- {STYLE_RULE[2]}")
    rule_ids = [r for r, _ in applied] + (["S1"] if style else [])

    return {
        "context_id": cid,
        "period_code": code,
        "period": pname,
        "pregnant": preg,
        "answers": {f"q{i + 1}": a for i, a in enumerate(answers)},
        "levels": {f"q{i + 1}": LEVELS[a] for i, a in enumerate(answers)},
        "total_score": total,
        "n_high": len(highs),
        "tier": tier,
        "tier_label": TIERS[tier][0],
        "knowledge_ids": [its[d]["knowledge_id"] for d in DOMAINS],
        "combo_rule_ids": rule_ids,
        "context": "\n".join(out) + "\n",
    }


def build_all(items):
    ctxs = []
    for period in PERIODS:
        for answers in itertools.product((1, 2, 3), repeat=5):
            ctxs.append(build_context(period, answers, items))
    return ctxs


# ---------------------------------------------------------------------------
# 検証
# ---------------------------------------------------------------------------
def validate(items, ctxs):
    from collections import Counter
    assert len(items) == 90
    assert len(ctxs) == 1458, len(ctxs)
    ids = [c["context_id"] for c in ctxs]
    assert len(set(ids)) == 1458
    use = Counter(k for c in ctxs for k in c["knowledge_ids"])
    assert len(use) == 90 and set(use.values()) == {81}, "各ナレッジは81件のコンテキストで使われるはず"
    for c in ctxs:
        t = c["context"]
        assert "None" not in t and "{" not in t and "}" not in t, c["context_id"]
        assert len(c["knowledge_ids"]) == 5
        for kid in c["knowledge_ids"]:
            assert kid.split("-")[1] == c["period_code"]
        if c["pregnant"]:
            assert "お子さんのお世話" not in t.split("## 全体像")[0], c["context_id"]
    for it in items.values():
        for bad in ("をが", "くだいね", "休めてして", "大変はな", "ないしょうか", "　"):
            assert bad not in it["source_message"] + it["source_advice"], (it["knowledge_id"], bad)
        assert it["summary"] and it["state"] and it["approach"]
    return use


# ---------------------------------------------------------------------------
# 書き出し
# ---------------------------------------------------------------------------
def write_json(items, ctxs):
    out = os.path.join(ROOT, "output")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "knowledge_90.json"), "w", encoding="utf-8") as f:
        json.dump(list(items.values()), f, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "contexts_1458.jsonl"), "w", encoding="utf-8") as f:
        for c in ctxs:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")


def write_xlsx(items, ctxs, fix_log):
    from collections import Counter
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    FONT = "Yu Gothic"
    base = Font(name=FONT, size=10)
    bold = Font(name=FONT, size=10, bold=True)
    head_font = Font(name=FONT, size=10, bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="44546A")
    input_fill = PatternFill("solid", fgColor="FFF2CC")
    wrap = Alignment(wrap_text=True, vertical="top")

    def sheet(wb, title, headers, rows, widths, input_cols=(), first=False):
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
        return ws

    out = os.path.join(ROOT, "output")

    # ---- 監修用ワークブック ------------------------------------------------
    wb = Workbook()
    ws = wb.active
    ws.title = "はじめに"
    intro = [
        ("CPRA チャットbot用 AIナレッジ90件（監修用）", True),
        ("", False),
        ("このファイルについて", True),
        ("メッセージ対応表（6時期 × 5ドメイン × 3群 = 90行）の message / advice を、チャットbot（AI）が読んで使うための記述に書き直したものです。", False),
        ("利用者は5つの質問に1〜3で答えます。時期（6通り）と回答（3の5乗 = 243通り）の組み合わせごとに、該当する5件のナレッジを組み合わせて、1,458通りの個人化コンテキストを作っています。", False),
        ("", False),
        ("シートの内容", True),
        ("・AIナレッジ90件 … 1行が1件。「要約案」「状態像」「関わり方」「相談先・資源」が今回の起案です。右側に元の文章を並べています。", False),
        ("・原文修正ログ … 元の文章の誤字・脱字・列ずれを直した箇所の一覧です。内容は変えていません。", False),
        ("・全体像の区分 … 5問の回答全体から決まる、会話の基本姿勢です（対応表にない新規の起案）。", False),
        ("・組み合わせルール … 特定の回答の組み合わせで追加される注意書きです（対応表にない新規の起案）。", False),
        ("・確認事項 … 監修の際に見ていただきたい点です。", False),
        ("", False),
        ("ご記入いただく欄", True),
        ("黄色の列（「判定」「修正文・コメント」）だけにご記入ください。それ以外の列は生成スクリプトが上書きします。", False),
        ("記入例 … 判定:「修正」 ／ 修正文・コメント:「関わり方の2つ目を『〜と伝える』から『〜と一緒に確かめる』に変更」", False),
        ("判定は「OK」「修正」「削除」のいずれかでお願いします。「要約案」は対応表の「要約（華井先生記入）」欄の下書きです。", False),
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

    rows = []
    for it in items.values():
        rows.append([
            it["knowledge_id"], it["period"], it["domain"], f"Q{it['question_no']} {it['question']}", it["group"], it["answer"],
            it["summary"], it["state"], "\n".join("・" + a for a in it["approach"]), "、".join(it["resources"]),
            it["source_message"], it["source_advice"], None, None,
        ])
    sheet(wb, "AIナレッジ90件",
          ["ナレッジID", "時期", "ドメイン", "対応する質問", "群", "回答値", "要約案", "状態像（AI向け）", "関わり方（AI向け）",
           "相談先・資源", "元の message（表記修正後）", "元の advice（表記修正後）", "判定", "修正文・コメント"],
          rows, [13, 12, 20, 30, 6, 6, 30, 50, 60, 24, 50, 50, 8, 40], input_cols=(13, 14))

    rows = []
    for key, col, old, new, why in fix_log:
        it = items[key]
        rows.append([it["knowledge_id"], it["period"], it["domain"], it["group"], col, old, new, why, None, None])
    sheet(wb, "原文修正ログ",
          ["ナレッジID", "時期", "ドメイン", "群", "列", "修正前", "修正後", "理由", "判定", "修正文・コメント"],
          rows, [13, 12, 24, 6, 16, 40, 40, 40, 8, 40], input_cols=(9, 10))

    tier_n = Counter(c["tier"] for c in ctxs)
    tier_cond = {"T0": "3がなく、合計6以下", "T1": "3がなく、合計7以上", "T2": "3が1つ", "T3": "3が2〜3つ", "T4": "3が4つ以上"}
    rows = [[t, TIERS[t][0], tier_cond[t], tier_n[t], TIERS[t][1], None, None] for t in TIERS]
    rows += [["（領域の区分ごと）", f"困り感 {k}", "各領域の見出しの下に表示", None, v, None, None] for k, v in STANCE.items()]
    sheet(wb, "全体像の区分",
          ["区分", "名称", "条件（5問の回答）", "該当コンテキスト数", "基本姿勢の本文（AI起案）", "判定", "修正文・コメント"],
          rows, [16, 30, 24, 12, 90, 8, 40], input_cols=(6, 7))

    rule_n = Counter(r for c in ctxs for r in c["combo_rule_ids"])
    rows = []
    for rid, cond_desc, _, t_preg, t_post in COMBO_RULES:
        rows.append([rid, cond_desc, rule_n[rid], t_preg.format(child="赤ちゃん／お子さん") if t_post is None else t_preg,
                     "（妊娠期と同じ）" if t_post is None else t_post.format(child="赤ちゃん／お子さん"), None, None])
    rows.append([STYLE_RULE[0], STYLE_RULE[1], rule_n["S1"], STYLE_RULE[2], "（妊娠期と同じ）", None, None])
    sheet(wb, "組み合わせルール",
          ["ルールID", "条件", "該当コンテキスト数", "本文・妊娠期（AI起案）", "本文・産後（AI起案）", "判定", "修正文・コメント"],
          rows, [9, 40, 12, 70, 70, 8, 40], input_cols=(6, 7))
    ws = wb["組み合わせルール"]
    n = ws.max_row + 2
    ws.cell(row=n, column=1, value=f"※ 上から優先度の高い順。1つのコンテキストに適用するのは最大{MAX_RULES}つ（S1は別枠）。該当数は適用後の件数。").font = base

    rows = [[a, b, c, None] for a, b, c in REVIEW_NOTES]
    sheet(wb, "確認事項", ["種別", "対象", "内容", "ご回答"], rows, [10, 40, 110, 50], input_cols=(4,))
    wb.save(os.path.join(out, "監修用_AIナレッジ90件.xlsx"))

    # ---- コンテキスト一覧 --------------------------------------------------
    wb = Workbook()
    rows = []
    for c in ctxs:
        a = c["answers"]
        rows.append([c["context_id"], c["period"], a["q1"], a["q2"], a["q3"], a["q4"], a["q5"], c["total_score"], c["n_high"],
                     c["tier_label"], "、".join(c["knowledge_ids"]), "、".join(c["combo_rule_ids"]), len(c["context"]), c["context"]])
    ws = sheet(wb, "個人化コンテキスト1458件",
               ["コンテキストID", "時期", "Q1", "Q2", "Q3", "Q4", "Q5", "合計", "3の数", "全体像の区分",
                "使用ナレッジ", "組み合わせルール", "文字数", "コンテキスト本文（システムプロンプトに入れる文章）"],
               rows, [14, 12, 5, 5, 5, 5, 5, 6, 6, 28, 40, 12, 8, 120], first=True)
    for r in range(2, ws.max_row + 1):
        ws.row_dimensions[r].height = 60
    wb.save(os.path.join(out, "contexts_1458.xlsx"))


def main():
    src, names = load_source()
    fixed, fix_log = apply_fixes(src)
    items = build_knowledge(src, fixed, names)
    ctxs = build_all(items)
    validate(items, ctxs)
    write_json(items, ctxs)
    write_xlsx(items, ctxs, fix_log)
    from collections import Counter
    lens = [len(c["context"]) for c in ctxs]
    print(f"ナレッジ {len(items)} 件 / コンテキスト {len(ctxs)} 件")
    print(f"コンテキスト文字数: 最小 {min(lens)} / 平均 {sum(lens) // len(lens)} / 最大 {max(lens)}")
    print("全体像の区分:", dict(sorted(Counter(c['tier'] for c in ctxs).items())))
    print("組み合わせルール:", dict(sorted(Counter(r for c in ctxs for r in c['combo_rule_ids']).items())))
    print(f"原文の表記修正: {len(fix_log)} 箇所")


if __name__ == "__main__":
    main()
