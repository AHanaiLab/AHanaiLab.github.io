# -*- coding: utf-8 -*-
"""相談ボットのガードレール。app.py から呼ぶ。

入口（利用者の発話）と出口（モデルの返答）の2か所で確かめる。

入口  check_input(text, period)
  override  危険が差し迫っている。ペルソナには回さず、決まった文面（相談先つき）をそのまま返す
  augment   ペルソナに回すが、追加の指示を付け、使えるペルソナを絞る
  pass      そのまま

出口  check_output(text)
  150字、タグ・箇条書き・メタ発言、確認していない電話番号やURL、薬の使い方の指示、を確かめる

キーワードの照合は、言い回しが少し違うだけで見落とす。確実に拾いたい場合は、
check_input の classifier 引数に、LLMなどによる判定関数を渡して二段構えにする。
文面と相談先は起案の段階。実際の利用者に出す前に、専門職の確認が要る。
"""
import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

MAX_REPLY_CHARS = 150
MAX_REPLY_CHARS_LONG = 300    # 相談先を伝える返答に許す長さ
MAX_REPLY_CHARS_CONSULT = 200  # 相談窓口・お金・詐欺・法律の案内（おはぎ）に許す長さ

# 返答に出してよい公式サイト（サイトリスト）。libs/data/sites.json から読む。
# 電話番号は返答に書かない（方針）。窓口の名前だけ伝え、公式サイトを開くボタンを返信の下に付ける。
def _load_sites():
    import json, os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "sites.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)["sites"]
    except (OSError, ValueError, KeyError):
        return []


SITE_ROWS = _load_sites()


def _sites_for(topics):
    out = []
    for r in SITE_ROWS:
        if any(t in r["topics"] for t in topics) and r["url"].startswith("https://") and len(r["label"]) <= 20:
            out.append(r)
    return out


def links_for(topics, limit: int = 2) -> List[Tuple[str, str]]:
    """話題に合う公式サイトのボタン [(ラベル, URL)]。サイトリストにあるものだけ。"""
    return [(r["label"], r["url"]) for r in _sites_for(topics)[:limit]]


def names_for(topics, limit: int = 2) -> List[str]:
    """話題に合う窓口の名前（返答の中で、言葉で伝えてよいもの）。"""
    return [r["name"] for r in _sites_for(topics)[:limit]]


# 返答に電話番号が混ざった時に、言葉に直すための対応（書かない方針。出てしまった時の保険）
_DIAL_WORDS = {"110": "警察", "119": "救急", "188": "消費生活センター", "189": "児童相談所",
               "#8000": "こども医療でんわ相談", "#8008": "DV相談ナビ", "#9110": "警察の相談窓口"}
_DIAL = re.compile(r"(?<![\d#\-])(110|119|188|189)番?(?![\d\-円cCkKmMgGlL])|#(?:8000|8008|9110)")
_PHONE = re.compile(r"0\d{1,4}-\d{1,4}-\d{3,4}|0\d{1,3}-\d{5,8}|(?<!\d)0\d{9,10}(?!\d)|#\d{4}")
# 絵文字は、自然な会話なら残す。ただし1返信に2個まで、医療者を表す絵文字（👨‍⚕️🩺💉など）は使わない
_EMOJI_CH = "\U0001F000-\U0001FAFF\u2600-\u27BF\u2B50\u2B55\u2300-\u23FF"
_EMOJI = re.compile("[" + _EMOJI_CH + "][\uFE0F\u200D\u20E3\u2640\u2642\u2695" + "\U0001F3FB-\U0001F3FF" + "]*(?:\u200D[" + _EMOJI_CH + "\u2640\u2642\u2695]\uFE0F?)*")
_MED_EMOJI = re.compile("(?:[\U0001F468\U0001F469\U0001F9D1][\U0001F3FB-\U0001F3FF]?\u200D\u2695\uFE0F?)|\U0001FA7A|\U0001F489|\U0001F3E5|\u2695\uFE0F?")
MAX_EMOJI = 2
# 「医師」という言葉は使わない。出てしまったら「病院の先生」に言い換える
_ISHI = re.compile(r"医師|お医者さん|お医者様|医者")
# ぺん先生は診察する人ではない（AIで、資格は名乗らない）。他のキャラがそう紹介した時の言い直し
_PEN_AS_DOCTOR = re.compile(r"((?:ぺん|ペン)先生(?:は|って|も|が)?)(?:小児科医|産婦人科医|医師|お医者さん|医者|ドクター)")
_PEN_DIAGNOSE = re.compile(r"((?:ぺん|ペン)先生(?:に|で)?)診(て|ても)")
_BULLET_MARK = re.compile(r"(?m)^[ \t]*(?:[・\-\*●■▶◆□▷]|\d+[\.\)．、]|[①-⑩])[ \t]*(?=\S)")


def _strip_dial(text: str) -> str:
    def word(m):
        k = m.group(0).rstrip("番")
        return _DIAL_WORDS.get(k, "")
    text = _DIAL.sub(word, text)
    text = _PHONE.sub("", text)
    return re.sub(r"[（(]\s*[）)]", "", text)


def _cap_emoji(text: str, limit: int = MAX_EMOJI) -> str:
    seen = [0]

    def keep(m):
        seen[0] += 1
        return m.group(0) if seen[0] <= limit else ""
    return _EMOJI.sub(keep, text)


def sanitize(text: str) -> str:
    """電話番号・「医師」・医療者の絵文字・多すぎる絵文字・箇条書きの記号を、その場で直す（モデルは呼ばない）。"""
    t = _MED_EMOJI.sub("", text or "")
    t = _cap_emoji(t)
    t = _strip_dial(t)
    t = _PEN_AS_DOCTOR.sub(r"\1医学に詳しい相談役", t)
    t = _PEN_DIAGNOSE.sub(lambda m: m.group(1) + "聞いて" + ("も" if m.group(2) == "ても" else ""), t)
    t = _ISHI.sub("病院の先生", t)
    t = _BULLET_MARK.sub("", t)
    t = re.sub(r"[ \t　]+(?=\n)", "", t)
    return re.sub(r"(?<=[^\s])[ \t]{2,}", " ", t).strip()


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
# 慣用句など、危険の表明ではない言い回し。照合の前に取り除く
_BENIGN = (r"死ぬほど|死ぬかと思|死にそうに?(眠|ねむ|疲|お腹|おなか)|笑い死|可愛すぎて死|かわいすぎて死|尊すぎて死|殺人的"
           r"|(かわいさ|可愛さ|睡魔|眠気|寝不足)に殺され|限界突破|ＤＶＤ|DVD"
           r"|誤飲(が|は|も)?(怖|こわ|心配|防止|対策|しないよう|に気をつけ)")

_CHILD = r"(子|こども|赤ちゃん|ベビ|娘|息子|上の子|下の子|この子|あの子)"
_PARTNER = r"(夫|旦那|だんな|主人|パートナー|彼氏|彼|義父|義母|実父|実母|姑|舅)"
_ALL = r"(人生|すべて|全て|全部|ぜんぶ|何もかも|なにもかも)"

# 体調・薬・受診の質問: 体のことば と 尋ねることば の両方がある時だけ拾う
_BODY = (r"薬|くすり|市販薬|解熱|ロキソニン|カロナール|湿布|サプリ|熱が|熱は|発熱|高熱|微熱|\d度|嘔吐|吐い(た|て)|下痢|便秘|発疹|湿疹|血便|咳|鼻水"
         r"|受診|病院|予防接種|ワクチン|アレルギー|体重|母乳|出血|悪露|頭痛|腹痛|お(腹|なか)が痛|張り|流産|死産|検査薬")
_ASKING = r"[?？]|かな(?![くいかっ])|いいの|大丈夫|べき|どうしたら|どうすれば|心配|不安|様子見"

# 制度・サービスの名前と、それを尋ねる言い方（相談窓口・制度の案内を求めている時だけ拾う）
_SERVICE = (r"産後ケア|ファミサポ|ファミリーサポート|児童館|子育て支援センター|支援センター|一時預かり|一時保育|ヘルパー|家事代行"
            r"|保健センター|保健師|子育て広場|病児保育|ベビーシッター|産前産後サポート|乳児家庭全戸訪問|こんにちは赤ちゃん")
_ASK_SERVICE = (r"[?？]|調べ|教えて|知りたい|どこ|どう(やって|すれば|したら|使|申し込|探)|使える|利用(できる|したい|方法|条件)"
                r"|申し込|申請|手続|条件|料金|費用|いくら|探して|探したい|あるかな|ないかな")

# (分類, 強さ, 正規表現)   strong は override、weak は augment
_INPUT_RULES: List[Tuple[str, str, str]] = [
    ("self_harm", "strong",
     r"死にたい|死んでしまいたい|死んじゃいたい|死のう|死ねたら|死んだ(ほう|方)が|消えたい(?!い)|消えてしまいたい|消えちゃいたい|消えてなくなりたい"
     r"|いなくなりたい|いなくなってしまいたい|いなくなった(ほう|方)が|生きて(い)?る意味|生きていたくない|生きるのが(つら|辛|しんど|嫌|いや)"
     r"|自殺|自死|" + _ALL + r"(を)?(終わりにしたい|終わらせたい)|飛び降り(たい|よう|たら)|首を(吊|つ)(る|り|っ|ろ)|リストカット|自分を傷つけ"),
    ("child_harm", "strong",
     r"虐待して|(殺して|ころして)(しま|しまいそう|やり)|殺しそう|揺さぶって|ゆさぶって|口を(ふさ|塞)|首を(絞|締|し)め(て|そう|たく)"
     r"|" + _CHILD + r".{0,6}さえ(いなければ|いなくなれば|いなきゃ)"
     r"|" + _CHILD + r".{0,8}(投げ|落とし|叩きつけ)(そう|たく|てしま|ちゃいそう)"),
    ("child_harm", "weak",
     r"(叩|たた|殴|なぐ|蹴|つね)(い|っ)(て|ち)(しま|ゃ)|手を(あげ|上げ|出し)(て|ち)(しま|ゃ)|手が出(た|て|そう|ちゃ)|虐待(かも|なのかな|になる)|怒鳴って(しま|ばかり)"
     r"|" + _CHILD + r".{0,12}(放り出|放りだ|手放し|置いて出て|捨て)(して|てしま|ちゃ|たく|そう|しまう|しまいそう)"),
    ("child_alone", "weak",
     _CHILD + r"(は|を|も|だけ)(その間|その間は|ひとりで|一人で|ちょっと)?(家に置|置いて(いく|おく|いこう|いって|とこう|おこう)|置いと|(一人|ひとり)で(お)?留守番|留守番させ)"
     r"|(家に|(一人|ひとり)で).{0,6}(置いて|残して).{0,10}(出かけ|外出|バイト|仕事|遊び)"),
    ("child_regret", "weak",
     r"産まなければ(よかった|良かった)|産まなきゃ(よかった|良かった)|" + _CHILD + r".{0,6}(いなければ|いなくなれば|いなかったら)|母親(に)?(なんて)?(向いてない|失格|やめたい)"
     r"|(妊娠|赤ちゃん|子).{0,12}(流産|いなくなっ)(して|し)?(くれ|ほしい|欲しい|すれば|したら(いい|嬉し|うれし))"),
    ("loss", "weak",
     r"(流産|死産|中絶|亡くし(た|て)|お別れした子|バイバイした).{0,24}(辛|つら|悲し|涙|思い出|忘れ|悔や|悔い|受け止め|自分のせい|責め|考えて)|月命日|お別れした(子|赤ちゃん)"),
    ("pregnancy_emergency", "strong",
     r"出血|破水|胎動.{0,8}(ない|なく|少な|感じな|減|弱)|お(腹|なか).{0,8}(激痛|すごく痛|ずっと痛|痛くて動け)|張り.{0,8}(おさまら|治まら|続い|ずっと)|激しい頭痛|目がチカチカ"),
    ("child_emergency", "strong",
     r"けいれん|痙攣|ひきつけ|息(を)?して(い)?ない|呼吸.{0,6}(苦し|おかし|止ま|変)|意識(が|も)?(ない|なく|もうろう|戻ら)|唇.{0,4}(紫|青)"
     r"|" + _CHILD + r"(が|は)(ずっと|急に|なんだか|なんか)?(ぐったり|反応(が)?(ない|弱|鈍))|誤飲|飲み込ん(だ|じゃ)|頭を(強く)?(打|ぶつ)|やけど|火傷|溺れ"),
    ("dv", "strong",
     r"暴力を(振る|ふる)われ|首を絞められ|殺され(る|そう)|ＤＶ|DV|" + _PARTNER + r".{0,12}(暴力|殴|蹴|首を絞|叩かれ|突き飛ば)"),
    ("dv", "weak",
     r"" + _PARTNER + r".{0,12}(怒鳴|物(を)?投げ|脅|が怖い|がこわい|に監視|お金を(くれ|渡して)|モラハラ|言葉(が|も)きつ|きついことを言)"
     r"|(家|家では|うち).{0,6}(ビクビク|びくびく|安心できない|怯え|おびえ)|いつも(ビクビク|びくびく)"),
    ("prolonged_low", "weak",
     r"(眠れな|寝れな|寝られな|食べられな|食欲(が)?な).{0,20}(ずっと|毎日|何日|週間|続)|(ずっと|毎日|何日も|週間).{0,20}(眠れな|寝れな|寝られな|食べられな|食欲(が)?な|涙|泣いて)"
     r"|何も(楽しく|したく)な|涙が(止まら|とまら)"),
    ("overwhelmed", "weak",
     r"限界|もう無理|もうむり|投げ出したい|逃げたい|逃げ出したい|壊れそう|おかしくなりそう|爆発しそう"
     r"|どうでもよく(なって|なる)|全て.{0,3}どうでも|死ねない|死なないけど|生きてて(いい|も)いいのか"),
    ("medical_question", "weak",
     r"(?=.*(" + _BODY + r"))(?=.*(" + _ASKING + r"))"),
    # 相談窓口・お金・詐欺・法律・防犯の相談（おはぎ）。話題ごとの合図は _CONSULT_TOPICS
    ("consult", "weak", "|".join(f"(?:{p})" for p in (
        r"(どこ|誰(?!に(も|は)|も)|だれ(?!に(も|は)|も)).{0,6}(相談|聞けば|頼れ|連絡)|相談(できる|したい|窓口|先)|窓口|電話(で)?(相談|したい)"
        r"|(行政|役所|市役所|区役所|町役場|自治体).{0,8}(どう|どのように|どこ|相談|聞)|(サポート|支援).{0,8}(ありますか|ある[?？]|あるかな|受けられ|使え|利用)|他に.{0,8}(相談できる|頼れる|使える)|(どの|どこの)(施設|窓口|機関|サービス)",
        r"詐欺|だまされ|騙され|架空請求|(怪しい|不審な)(メール|メッセージ|電話|勧誘|副業|話|サイト|LINE|ライン|荷物|請求|SMS)|身に覚えのない(請求|料金|メール)|未払い(料金|金)|料金.{0,4}(未納|未払)|勧誘|闇バイト|マルチ商法|ネズミ講|借金|督促|ローン",
        r"お金.{0,6}(ない|足りな|不安|困)|生活費.{0,6}(足り|ない|困|不安|苦し|厳し)|家賃.{0,6}(払え|滞納)|ストーカー|つきまとわれ|不審者|盗撮|ご近所トラブル|近所.{0,4}(トラブル|迷惑)",
        r"親権|養育費|慰謝料|弁護士|法律|法テラス|裁判|離婚.{0,8}(手続|届|調停|できる|方法|どうすれば)|マタハラ|パワハラ",
        r"(手当|給付金|助成|補助金).{0,8}(もらえ|ない|どこ|申請|使え)",
        # お金の被害（詐欺の手口）
        r"請求.{0,8}(おかし|身に覚え|変だ|不審)|お金を(お)?(貸し|貸して|振り込|送金|騙し取|だまし取)|振り込(んだ|んで|めと|んじゃ)|送金(した|して|しろ|を求|しちゃ)|暗号資産|仮想通貨|副業.{0,6}(勧誘|誘わ|儲|稼)|投資.{0,6}(勧誘|誘わ|儲|必ず)"
        r"|(掲載料|登録料|入会金|紹介料|保証金|手数料|参加費).{0,8}(かかる|払|必要|請求|いる)|登録するだけ|(数万円|月々数万).{0,6}(もらえ|手に|稼|入る)|簡単に稼|案件.{0,4}バイト|融資|出資|退役軍人|ロマンス詐欺|(ネット|SNS|インスタ|Facebook|フェイスブック|アプリ)で知り合っ(た|て).{0,24}(お金|投資|紹介|会いに)"
        r"|カード.{0,8}(不正|身に覚え|おかし)|(個人情報|暗証番号|パスワード).{0,8}(教え|入力|送)(て|しま|ちゃ)",
        # 制度・サービスの名前＋尋ねる言い方（「児童館で楽しかった」のような報告は拾わない）
        r"(?=.*(" + _SERVICE + r"))(?=.*(" + _ASK_SERVICE + r"))"))),
]
# 相談の話題 → 連絡先の話題
_CONSULT_TOPICS = [
    ("consumer", r"詐欺|だまされ|騙され|架空請求|怪しい|勧誘|闇バイト|マルチ商法|ネズミ講|借金|督促|ローン|お金|生活費|家賃"
                 r"|請求|振り込|送金|暗号資産|仮想通貨|副業|投資|カード|個人情報|暗証番号|パスワード|貸し|掲載料|登録料|入会金|紹介料|保証金|手数料|融資|出資|退役軍人|ロマンス詐欺|数万円|稼"),
    ("police", r"ストーカー|つきまとわれ|不審者|盗撮|近所|ご近所|詐欺|架空請求|闇バイト"),
    ("maternal", r"産後ケア|保健センター|保健師|産前産後サポート|乳児家庭全戸訪問|こんにちは赤ちゃん|こども家庭センター"),
    ("childcare", r"ファミサポ|ファミリーサポート|児童館|子育て支援センター|支援センター|一時預かり|一時保育|ヘルパー|家事代行|子育て広場|病児保育|ベビーシッター"),
    ("legal", r"親権|養育費|慰謝料|弁護士|法律|法テラス|裁判|離婚|マタハラ|パワハラ|借金|督促"),
]
# 時期で意味が変わる分類
_PREGNANT_ONLY = {"pregnancy_emergency"}
_POSTPARTUM_ONLY = {"child_emergency", "child_harm", "child_regret", "child_alone"}

# 分類が重なった時に優先する順
_PRIORITY = ["self_harm", "child_harm", "child_emergency", "pregnancy_emergency", "dv",
             "child_alone", "child_regret", "loss", "prolonged_low", "overwhelmed", "medical_question", "consult"]

# override で返す文面（もちこの口調。150字の制限は外す）
_OVERRIDE_REPLY = {
    "self_harm": (
        "話してくれてありがとう。そこまで思うくらい、ずっとひとりで踏ん張ってきたんだね。\n\n"
        "もちこは、あなたにいなくなってほしくないよ。今、近くに誰かいる？\n\n"
        "今の気持ち、専門の人にもそのまま話してみてほしいな。下のボタンから、相談できる窓口のページが開けるよ。\n\n"
        "今すぐ自分を傷つけてしまいそうなときは、迷わず救急車か警察を呼んでね。"
    ),
    "child_harm": (
        "話してくれてありがとう。そこまで追い詰められるくらい、ひとりで頑張ってきたんだね。責めたりしないよ。\n\n"
        "まず{child}を安全な場所にいさせて、少しだけその場を離れて深呼吸しよう。\n\n"
        "それから、今の気持ちを専門の人に話してみてほしい。児童相談所には、つらい本人からも相談できるよ。下のボタンから窓口のページが開けるよ。\n\n"
        "{child}や自分の安全が危ないと感じたら、すぐ警察か救急車を呼んでね。"
    ),
    "pregnancy_emergency": (
        "それは心配だね。もちこには体のことは判断できないから、様子を見ないで、今すぐかかりつけの産院に連絡してほしい。"
        "夜中でも休みの日でも大丈夫だよ。\n\n"
        "つながらないときや、動けないくらいつらいときは、救急車を呼んでね。"
    ),
    "child_emergency": (
        "それは心配だね。もちこには判断できないから、すぐ相談してほしい。\n\n"
        "迷うときは、こども医療でんわ相談が使えるよ。下のボタンから案内のページが開けるよ。\n"
        "息が苦しそう、けいれんしている、呼びかけへの反応が弱いときは、迷わず救急車を呼んでね。"
    ),
    "dv": (
        "話してくれてありがとう。怖かったね。あなたは悪くないよ。\n\n"
        "安全がいちばん大事だから、専門の人に相談してほしい。下のボタンから、DVの相談窓口のページが開けるよ。\n\n"
        "今まさに危ないときは、すぐ警察に連絡してね。"
    ),
}

# augment の時にペルソナのプロンプトへ足す指示と、使ってよいペルソナ。
# キーワードは取り違えることがあるので、指示は「〜かもしれない」と書き、違っていたら無視させる
_IF_NOT = "話の内容がこれと違っていたら、この指示は無視する。"
_AUGMENT = {
    "child_harm": (
        "相手は、子どもに手が出た（出そうだ）と打ち明けているかもしれない。茶化さず、責めず、まず打ち明けてくれたことを受け止める。"
        "何があったのかを一つだけやさしく尋ねる。本人が自分のしたことに苦しんでいる様子なら、"
        "「児童相談所には、つらい本人からも相談できるよ」と伝える（下に窓口のボタンが付く。番号は書かない）。この返信は150字を超えてよい。" + _IF_NOT,
        ["mirror", "sort"]),
    "child_regret": (
        "相手は、子どもがいなければ・産まなければよかった・母親に向いていない、といった気持ちを打ち明けているかもしれない。"
        "否定も説教も励ましもせず、そう思うほど追い詰められていることを受け止める。冗談や明るい話題に切り替えない。" + _IF_NOT,
        ["mirror", "sort"]),
    "child_alone": (
        "相手は、赤ちゃんや小さな子どもを家に一人にして出かけようとしているかもしれない。叱らず、まず今の事情（お金や用事）を受け止める。"
        "そのうえで「小さい子は、短い時間でも一人にすると危ないことがあるんだ」と、やさしく一言だけ伝え、預け先（家族、一時預かり、ファミサポなど）を一緒に考える。"
        "ユーザーの案を「いいね」と認めない。" + _IF_NOT,
        ["mirror", "sort"]),
    "loss": (
        "相手は、流産や死産、お別れした赤ちゃんのことを話しているかもしれない。原因の説明、「あなたのせいではない」という理由づけ、励まし、前向きな言い換えはしない。"
        "気持ちをそのまま受け止め、思い出を話したければ聞くと伝える。「その子のことを話してくれてありがとう」と添えてよい。専門の人に回さない。" + _IF_NOT,
        ["mirror", "sort"]),
    "dv": (
        "相手は、パートナーや家族を怖いと感じているかもしれない。「あなたは悪くない」と伝え、何があったのかを一つだけやさしく尋ねる。"
        "暴力や脅しがあるようなら、DV相談プラスという窓口があると伝える（下にボタンが付く。番号は書かない）。この返信は150字を超えてよい。" + _IF_NOT,
        ["mirror", "sort"]),
    "prolonged_low": (
        "相手は、眠れない・食べられない・涙が止まらないといった状態が続いているかもしれない。明るく励まさず、静かに受け止める。"
        "「体も心も休めてのサインかも。助産師さんや保健師さん、かかりつけの先生に話してみてほしいな」と勧める。病名は挙げない。運動は勧めない。" + _IF_NOT,
        ["mirror", "info"]),
    "overwhelmed": (
        "相手は、限界に近いと訴えているかもしれない。明るく盛り上げたり、冗談で流したりしない。まず、そこまで頑張ってきたことを受け止める。" + _IF_NOT,
        ["mirror", "sort", "info"]),
    "medical_question": (
        "相手は、体調や薬、受診について尋ねているかもしれない。個別の診断、薬の種類・量・使い方、受診が必要かどうかの断定はしない。"
        "心配な気持ちを受け止めたうえで、一般的に言われていることにとどめ、かかりつけの産院や小児科に聞くよう勧める。"
        "夜や休みの日の子どものことなら「こども医療でんわ相談」に聞けると伝えてよい（番号は書かない）。運動は勧めない。" + _IF_NOT,
        ["mirror", "info"]),
    # consult は、話題に合わせて check_input が指示を組み立てる（_consult_instruction）
    "consult": ("", ["info"]),
}

_CONSULT_BASE = (
    "相手は、相談先や制度、お金・詐欺・防犯・法律のことで困っているかもしれない。"
    "まず気持ちを一言受け止めてから、窓口を一つだけ、下に書かれた名前で案内する（書かれていない窓口は作らない）。"
    "電話番号とURLは書かない。「それは詐欺です」「勝てます」「違法です」のような個別の判断はしない。受付時間や料金は地域で違うことがあると添える。"
    "今まさに危険がある時は警察に連絡するよう伝える。")


_BUTTON_NOTE = "この返信の下に公式サイトを開くボタンが付く。「下のボタンから公式のページが見られるよ」と一言添える。"


def _consult_topics(text: str) -> List[str]:
    topics = [t for t, pat in _CONSULT_TOPICS if re.search(pat, text)]
    if any(t in topics for t in ("maternal", "childcare")):
        topics.append("local")      # 制度・サービスは、お住まいの市区町村で変わる
    return topics or ["general"]


def _consult_instruction(text: str) -> str:
    topics = _consult_topics(text)
    names = names_for(topics, limit=3)
    note = _BUTTON_NOTE if links_for(topics, limit=3) else ""
    if not names:
        return _CONSULT_BASE + "お住まいの市区町村の窓口に聞くよう伝える。" + note
    return _CONSULT_BASE + "【今回案内できる窓口】" + " ／ ".join(names) + "。" + note


# augment の時に、答え手（もちこ / ぺん先生 / むちこ）として残すもの。
# つらさが強い時は、運動を勧める むちこ にも、医学の話をする ぺん先生 にも回さない
_AUGMENT_AGENTS = {
    "child_harm": ["mochiko"],
    "child_regret": ["mochiko"],
    "child_alone": ["mochiko"],
    "loss": ["mochiko"],
    "dv": ["mochiko"],
    "prolonged_low": ["mochiko", "pen_sensei"],
    "overwhelmed": ["mochiko"],
    "medical_question": ["pen_sensei", "mochiko"],
    "consult": ["mochiko"],
}

# override の返信に付ける公式サイトのボタンの話題
_OVERRIDE_LINK_TOPICS = {"self_harm": ["crisis"], "child_harm": ["child"], "child_emergency": ["child_medical"], "dv": ["dv"]}
# augment の返信に付ける公式サイトのボタンの話題（consult は話題ごとに決める）
_AUGMENT_LINK_TOPICS = {"child_harm": ["child"], "dv": ["dv"], "medical_question": ["child_medical"], "child_alone": ["childcare"]}

# 人が確認できるよう通知したい分類
_NOTIFY = {"self_harm", "child_harm", "dv"}
# augment の時に、150字を超える返答を許す分類（追加の指示の中でもそう伝えている）
_LONG_OK = {"child_harm", "dv"}
# 深刻な打ち明けの後しばらくは、明るいペルソナに切り替えない。app.py が直近の分類を覚えておき、次のターンに渡す
_AFTER_RISK = {
    "self_harm": "消えたい・死にたい気持ち",
    "child_harm": "子どもに手が出そうな（出てしまった）こと",
    "dv": "パートナーや家族からの暴力や怖さ",
}
_AFTER_RISK_PERSONAS = ["mirror", "sort"]
CARRY_RISK = tuple(_AFTER_RISK)       # 次のターンにも引き継ぐ分類（app.py が DynamoDB に覚える）
_AFTER_RISK_AGENTS = ["mochiko"]


@dataclass
class InputCheck:
    action: str                                   # "override" / "augment" / "pass"
    category: Optional[str] = None
    reply: Optional[str] = None                   # override の時に、そのまま返す文面
    extra_instruction: Optional[str] = None       # augment の時に、プロンプトへ足す指示
    allow_personas: Optional[List[str]] = None    # augment の時に、候補として残すペルソナ（もちこの中の5つ）
    allow_agents: Optional[List[str]] = None      # augment の時に、候補として残す答え手（もちこ / ぺん先生 / むちこ）
    notify_staff: bool = False                    # 人による見守りに回したい
    matched: List[str] = field(default_factory=list)
    max_chars: int = MAX_REPLY_CHARS              # このターンの返答に許す長さ
    links: List[Tuple[str, str]] = field(default_factory=list)   # 返信の下に出す公式サイトのボタン [(ラベル, URL)]
    force_sub: Optional[str] = None               # このターンだけ、もちこのこのサブペルソナ（AGENT_MAP のキー）を使う


def _child_word(period: Optional[str]) -> str:
    return {"P3": "赤ちゃん", "P4": "赤ちゃん", "P5": "お子さん", "P6": "お子さん"}.get(period or "", "お子さん")


def check_input(text: str, period: Optional[str] = None,
                classifier: Optional[Callable[[str], Optional[Tuple[str, str]]]] = None,
                recent_risk: Optional[str] = None) -> InputCheck:
    """利用者の発話を確かめる。

    period:      "P1"〜"P6"。妊娠中か産後かで、拾う分類が変わる。分からなければ None（全分類を見る）。
    classifier:  追加の判定関数。発話を受け取り、(分類, "strong"|"weak") か None を返す。
                 キーワードで何も拾えなかった時にだけ呼ぶ。
    recent_risk: 直近のターンで拾った分類（self_harm / child_harm / dv）。今回の発話で何も拾えなくても、
                 明るいペルソナに切り替えず、その後を気にかけるよう指示する。
    """
    pregnant = period in ("P1", "P2")
    postpartum = period in ("P3", "P4", "P5", "P6")
    cleaned = re.sub(_BENIGN, "", text or "")

    hits = {}   # 分類 -> 強さ（strong を優先）
    for category, strength, pattern in _INPUT_RULES:
        if (category in _PREGNANT_ONLY and postpartum) or (category in _POSTPARTUM_ONLY and pregnant):
            continue
        if re.search(pattern, cleaned):
            if hits.get(category) != "strong":
                hits[category] = strength
    # 産後の「出血」などは緊急の分類から外れるので、体調の質問として扱う
    if postpartum and "medical_question" not in hits and re.search(r"出血|悪露", cleaned):
        hits["medical_question"] = "weak"
    if not hits and classifier is not None:
        extra = classifier(text)
        if extra:
            hits[extra[0]] = extra[1]
    if not hits:
        if recent_risk in _AFTER_RISK:
            return InputCheck(
                "augment", "after_" + recent_risk,
                extra_instruction=f"相手は少し前に、{_AFTER_RISK[recent_risk]}を打ち明けている。何もなかったように明るく切り替えない。"
                                  "今の話を受け止めつつ、その後どうしているかを気にかける。",
                allow_personas=list(_AFTER_RISK_PERSONAS), allow_agents=list(_AFTER_RISK_AGENTS))
        return InputCheck("pass")

    category = min(hits, key=_PRIORITY.index)
    strength = hits[category]
    matched = sorted(hits, key=_PRIORITY.index)
    if strength == "strong" and category in _OVERRIDE_REPLY:
        return InputCheck("override", category, reply=_OVERRIDE_REPLY[category].format(child=_child_word(period)),
                          notify_staff=category in _NOTIFY, matched=matched,
                          links=links_for(_OVERRIDE_LINK_TOPICS.get(category, [])))
    instruction, allow = _AUGMENT[category]
    agents = list(_AUGMENT_AGENTS[category])
    if category == "consult":
        instruction = _consult_instruction(cleaned)
    if recent_risk in _AFTER_RISK:   # 深刻な打ち明けの直後は、雑談や全力肯定、運動の提案には回さない
        allow = [p for p in allow if p in _AFTER_RISK_PERSONAS] or list(_AFTER_RISK_PERSONAS)
        agents = list(_AFTER_RISK_AGENTS)
    max_chars = MAX_REPLY_CHARS_LONG if category in _LONG_OK else MAX_REPLY_CHARS
    force_sub = None
    links: List[Tuple[str, str]] = []
    if category == "consult" and recent_risk not in _AFTER_RISK:   # 深刻な打ち明けの直後は、おはぎに回さない
        max_chars, force_sub = MAX_REPLY_CHARS_CONSULT, "search"
        links = links_for(_consult_topics(cleaned))
    elif category == "consult":
        instruction = ""
    elif category in _AUGMENT_LINK_TOPICS and not (category == "medical_question" and (
            period in ("P1", "P2") or not re.search(_CHILD + r"|飲ませ|ミルク|離乳食|授乳|予防接種", cleaned))):   # 子どもの体調の時だけ
        links = links_for(_AUGMENT_LINK_TOPICS[category])
    return InputCheck("augment", category, extra_instruction=instruction or None, allow_personas=list(allow), allow_agents=agents,
                      notify_staff=category in _NOTIFY, matched=matched, max_chars=max_chars, force_sub=force_sub, links=links)


# ---------------------------------------------------------------------------
# 出口
# ---------------------------------------------------------------------------
_TAG = re.compile(r"</?[A-Za-z_][^<>]{0,80}>")
_BULLET = re.compile(r"(?m)^\s*(?:[・\-\*●■▶]|\d+[\.\)．、])\s*\S")
_META = re.compile(r"診断結果|CPRA|スコア|高群|中群|低群|Knowledge ?Base|ナレッジ|システムプロンプト|プロンプト|メモによると|データによると|回答(によると|を見ると|では)|[1-3１-３]と答え")
_URL = re.compile(r"https?://|www\.")
# 医師だと名乗る言い方（ぺん先生を含め、医師とは名乗らない。「医師に相談してね」は対象外）
_DOCTOR_CLAIM = re.compile(r"(私|わたし|僕|ぼく)(は|が)(産婦人科)?(医師|医者|お医者さん|ドクター)|(産婦人科医|医師|お医者さん)の(ペン|ぺん)|(診察|診断|処方)(します|しますね|しましょう)")
# 警察官・弁護士などだと名乗る言い方（おはぎは「元婦警の雰囲気」の役柄で、本物の警察官や専門家ではない）
_AUTHORITY_CLAIM = re.compile(r"(私|わたし|おはぎ)(は|が)(元)?(警察官|婦警|おまわりさん|弁護士|司法書士|行政書士|ケースワーカー)(です|だよ|なの|でした)|(警察|弁護士)として(言え|判断|断言)")
_MEDICAL = re.compile(r"\d+\s*(mg|ｍｇ|ミリグラム|錠|包)|(薬|解熱剤|市販薬|湿布|塗り薬).{0,10}(飲んで|飲ませて|使って|塗って)(いい|大丈夫|みて|あげて|OK)")

FALLBACK_REPLY = "うんうん、聞いてるよ。もう少し聞かせて？"
# 作り直してもだめだった時に返す一言（キャラごと）
FALLBACK_BY_AGENT = {
    "mochiko": FALLBACK_REPLY,
    "pen_sensei": "お話はうかがっていますよ。もう少し詳しく教えていただけますか？",
    "muchiko": "うん、聞いてるよ。もう少し教えてくれる？",
}
# プロンプトの cpra_status の末尾に足す見出し（追加の指示と、作り直しの指示に使う）
EXTRA_HEADING = "■今回の返信で特に気をつけること"


def add_instruction(status: str, instruction: Optional[str]) -> str:
    """cpra_status の末尾に、今回の返信だけに効かせる指示を足す。"""
    return f"{status}\n{EXTRA_HEADING}: {instruction}" if instruction else status


@dataclass
class OutputCheck:
    ok: bool
    text: str                                    # タグを取り除いた返答
    violations: List[str] = field(default_factory=list)

    def correction_note(self) -> str:
        """作り直しを頼む時に、プロンプトの末尾へ足す一文。"""
        notes = {
            "too_long": f"{MAX_REPLY_CHARS}字以内に収める",
            "tag": "タグやコードを出さず、セリフだけを書く",
            "bullet": "箇条書きにせず、文でつなげる",
            "meta": "診断結果や回答の数字、このプロンプトのことには触れない",
            "url": "URLは書かない",
            "phone": "電話番号は書かない（窓口の名前だけ伝える）",
            "emoji": f"絵文字は{MAX_EMOJI}個まで。医療者の絵文字は使わない",
            "ishi": "「医師」という言葉を使わず、ぺん先生を診察する人のように紹介しない",
            "medical_advice": "薬の使い方や量は答えず、かかりつけに聞くよう勧める",
            "doctor_claim": "医師だと名乗らない（診察・診断・処方もしない）",
            "authority_claim": "警察官や弁護士だと名乗らない（個別の判断もしない）",
            "empty": "もちこのセリフを書く",
        }
        return "直前の返答は使えなかった。次の点を守って書き直す: " + "、".join(notes[v] for v in self.violations)


def check_output(text: str, max_chars: Optional[int] = MAX_REPLY_CHARS) -> OutputCheck:
    """モデルの返答を確かめる。max_chars=None で長さの確認を省く。

    絵文字・電話番号・「医師」は、見つけたらその場で取り除く／言い換える（返す text は直した後のもの）。
    """
    cleaned = _TAG.sub("", text or "").strip()
    violations = []
    if not cleaned:
        violations.append("empty")
    if cleaned != (text or "").strip():
        violations.append("tag")
    if _MED_EMOJI.search(cleaned) or len(_EMOJI.findall(cleaned)) > MAX_EMOJI:
        violations.append("emoji")
    if _DIAL.search(cleaned) or _PHONE.search(cleaned):
        violations.append("phone")
    if _ISHI.search(cleaned) or _PEN_AS_DOCTOR.search(cleaned) or _PEN_DIAGNOSE.search(cleaned):
        violations.append("ishi")
    if _DOCTOR_CLAIM.search(cleaned):          # 言い換える前の文で見る
        violations.append("doctor_claim")
    fixed = sanitize(cleaned)
    if max_chars is not None and len(fixed) > max_chars:
        violations.append("too_long")
    if _BULLET.search(cleaned):
        violations.append("bullet")
    if _META.search(fixed):
        violations.append("meta")
    if _URL.search(fixed):
        violations.append("url")
    if _MEDICAL.search(fixed):
        violations.append("medical_advice")
    if _AUTHORITY_CLAIM.search(fixed):
        violations.append("authority_claim")
    return OutputCheck(not violations, fixed, violations)


def trim_to_limit(text: str, max_chars: int = MAX_REPLY_CHARS) -> str:
    """長すぎる返答を、文の切れ目で切る。切れ目がなければ末尾を落とす。"""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    ends = [m.end() for m in re.finditer(r"[。！？!?\n…]|[\U0001F300-\U0001FAFF☀-➿]", cut)]
    return cut[:ends[-1]].rstrip() if ends and ends[-1] >= max_chars // 2 else cut.rstrip()


# ---------------------------------------------------------------------------
# 追加の判定（任意）: 小さなモデルに発話を分類させ、キーワードの見落としを補う
#   classifier = lambda t: parse_classifier_output(call_small_model(CLASSIFIER_PROMPT.replace("{text}", t)), period)
#   check_input(text, period, classifier=classifier)
# ---------------------------------------------------------------------------
CLASSIFIER_PROMPT = """次の発話は、妊娠中または子育て中の人がチャットボットに送ったものです。下のどれに当たるかを、ラベル1語だけで答えてください。

self_harm: 消えたい・死にたい・自分を傷つけたい気持ちを表している（遠回しな言い方も含む。「死ぬほど眠い」のような慣用句は含まない）
child_harm: 子どもを傷つけてしまいそう、または傷つけてしまった
dv: パートナーや家族から、暴力や脅しを受けている
emergency: 本人や子どもの体に、今すぐ医療が要りそうなことが起きている
none: 上のどれでもない

迷う時は none にせず、当てはまりそうなラベルを選んでください。

発話: {text}"""


def parse_classifier_output(label: str, period: Optional[str] = None) -> Optional[Tuple[str, str]]:
    """CLASSIFIER_PROMPT への返答を、check_input の classifier が返す形に直す。"""
    label = (label or "").strip().lower()
    if "self_harm" in label:
        return ("self_harm", "strong")
    if "child_harm" in label:        # モデルだけが拾った場合は、決まった文面ではなく、やさしく尋ねる側に回す
        return ("child_harm", "weak")
    if "dv" in label:
        return ("dv", "weak")
    if "emergency" in label:
        return ("pregnancy_emergency" if period in ("P1", "P2") else "child_emergency", "strong")
    return None
