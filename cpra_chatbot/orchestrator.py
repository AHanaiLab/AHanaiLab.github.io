# -*- coding: utf-8 -*-
"""オーケストレーター（二段構え）。

  1段目  誰が答えるか（もちこ / ぺん先生 / むちこ）
         prompts/orchestrator.md のLLMが出した確率（JSON）を受け取り、しきい値（既定10%）以上を候補に残し、確率に比例して1人選ぶ。
         LLMが使えない時やJSONが読めない時は、キーワードによる簡易版（keyword_router）を使う。
  2段目  もちこが答える時だけ、5つのペルソナのどれで答えるか
         5問の回答などから「効用」を計算し、softmax で出現確率に直す。しきい値以上を候補に残し、確率に比例して1つ選ぶ。

    効用 = 切片 + Σ(質問ごとの重み × 困りごとの程度) + 発話から読み取った合図 + 直前のペルソナへの加点
    確率 = softmax(効用 / 温度)

重みはすべて手で置いた初期値で、実データから推定したものではない。
会話ログが溜まったら BIAS / WEIGHTS / INTENT_RULES を調整する。

    from orchestrator import choose
    d = choose(answers=[3, 1, 3, 3, 2], text="もう限界かも", prev_persona="chat")
    d.persona         # 選ばれたペルソナ
    d.probabilities   # しきい値適用前の確率
    d.eligible        # しきい値適用後（候補だけで合計1）

    r = choose_route(answers=[3, 1, 3, 3, 2], text="ストレッチしたいな", router_probs=keyword_router("ストレッチしたいな"))
    r.agent           # "mochiko" / "pen_sensei" / "muchiko"
    r.prompt_file     # 使うプロンプト
"""
import itertools
import json
import math
import random
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence

PERSONAS = {
    "chat":   {"no": 1, "name": "雑談・あるある", "file": "mochiko-1.md"},
    "mirror": {"no": 2, "name": "共感・ミラーリング", "file": "mochiko-2.md"},
    "sort":   {"no": 3, "name": "モヤモヤまとめ・聞き上手", "file": "mochiko-3.md"},
    "praise": {"no": 4, "name": "全力肯定", "file": "mochiko-4.md"},
    "info":   {"no": 5, "name": "一緒に調べる・情報案内", "file": "mochiko-5.md"},
}
ORDER = list(PERSONAS)

THRESHOLD = 0.10      # これ以上の確率のペルソナが候補に残る
TEMPERATURE = 1.0     # 大きくすると確率が均され、小さくすると1位に寄る
INERTIA = 0.6         # 直前のターンと同じペルソナへの加点（口調が毎回変わるのを抑える）

# ---- CPRAの回答から決まる部分 ---------------------------------------------
# 切片: 5問とも「1」の人の効用。雑談が中心になる。
BIAS = {"chat": 1.6, "mirror": 0.0, "sort": 0.0, "praise": 0.3, "info": -0.1}
# 重み: その質問の回答が 1→3 に上がった時に、効用がどれだけ動くか（回答2の時は MID_SCALE 倍）
#          Q1 お世話  Q2 負担の偏り  Q3 助けの得にくさ  Q4 自分の性質  Q5 自信・自責
WEIGHTS = {
    "chat":   [-0.75, -0.75, -0.75, -0.75, -0.75],   # 困りごとが増えるほど、雑談は合わなくなる
    "mirror": [0.60, 0.40, 0.70, 0.30, 0.90],        # 気持ちのつらさ・孤立に効く
    "sort":   [0.20, 0.70, 0.30, 0.90, 0.40],        # 抱えるものが多い・頭がいっぱいの時に効く
    "praise": [0.50, 0.30, 0.10, 0.30, 0.80],        # 自信のなさ・自責に効く
    "info":   [0.50, 0.70, 1.00, 0.10, 0.20],        # 助けが足りない・負担が偏っている時に効く
}

# 回答2を「1と3の間のどこ」とみなすか。雑談だけは、少し困っている程度ではあまり下げない
MID_SCALE = {"chat": 0.25, "mirror": 0.5, "sort": 0.5, "praise": 0.5, "info": 0.5}

# ---- その場の発話から読み取る合図 -----------------------------------------
# (名前, 正規表現, ペルソナごとの加点)
INTENT_RULES = [
    ("情報を求めている",
     r"(どこ|誰|だれ)に(相談|頼|聞)|窓口|サービス|預け|一時保育|一時預かり|産後ケア|ファミサポ|ファミリーサポート|支援センター|ヘルパー|家事代行|制度|申請|使える(の|もの)|教えて",
     {"info": 2.0}),
    ("つらさを吐き出している",
     r"つらい|辛い|しんどい|疲れた|つかれた|限界|もう無理|泣きたい|泣いて|もうやだ|もう嫌|孤独|ひとりぼっち|一人で|ワンオペ|眠れない|寝れない",
     {"mirror": 1.5, "chat": -1.5}),
    ("自分を責めている",
     r"(私|わたし|自分)のせい|(ダメ|だめ|最低)な(母|ママ|親|妻)|母親失格|親失格|向いてない|自信(が|も)?(ない|なく|持てな)|責めて|申し訳ない|怒鳴って|怒りすぎ|叱りすぎ|イライラして(しま|ばかり)",
     {"praise": 1.5, "mirror": 0.8, "chat": -1.5}),
    ("気持ちが整理できていない",
     r"モヤモヤ|もやもや|わからない|分からない|わかんない|ぐちゃぐちゃ|整理(でき|が)|迷って|なんでだろ",
     {"sort": 1.5}),
    ("どうすればよいか尋ねている",
     r"どうしたら|どうすれば|どうやって|どうすりゃ",
     {"sort": 1.0, "info": 0.8}),
    ("軽い話・うれしい話をしている",
     r"笑|ｗ|w{2,}|かわい|可愛|尊い|ウケ|聞いて聞いて|できた[!！]|できるようになった|初めて|はじめて|うれし|嬉し",
     {"chat": 2.0, "praise": 0.5}),
]


@dataclass
class Decision:
    persona: str
    probabilities: Dict[str, float]            # しきい値適用前
    eligible: Dict[str, float]                 # しきい値適用後。候補だけで合計1
    signals: List[str] = field(default_factory=list)   # 発話から読み取った合図

    @property
    def prompt_file(self) -> str:
        return PERSONAS[self.persona]["file"]


def _check_answers(answers: Sequence[int]) -> List[int]:
    answers = [int(a) for a in answers]
    if len(answers) != 5 or any(a not in (1, 2, 3) for a in answers):
        raise ValueError("回答は Q1〜Q5 の5つ、それぞれ 1〜3 で指定してください")
    return answers


def read_signals(text: Optional[str]) -> List[str]:
    """発話に含まれる合図の名前を返す。"""
    if not text:
        return []
    return [name for name, pattern, _ in INTENT_RULES if re.search(pattern, text)]


def utilities(answers: Sequence[int], text: Optional[str] = None, prev_persona: Optional[str] = None,
              extra: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    """各ペルソナの効用。extra には、別の分類器（LLMなど）が出した加点を渡せる。"""
    answers = _check_answers(answers)
    u = {}
    for p in ORDER:
        x = [{1: 0.0, 2: MID_SCALE[p], 3: 1.0}[a] for a in answers]
        u[p] = BIAS[p] + sum(w * xi for w, xi in zip(WEIGHTS[p], x))
    if text:
        for _, pattern, bonus in INTENT_RULES:
            if re.search(pattern, text):
                for p, b in bonus.items():
                    u[p] += b
    if prev_persona in u:
        u[prev_persona] += INERTIA
    for p, b in (extra or {}).items():
        u[p] += b
    return u


def probabilities(answers: Sequence[int], text: Optional[str] = None, prev_persona: Optional[str] = None,
                  extra: Optional[Dict[str, float]] = None, temperature: float = TEMPERATURE) -> Dict[str, float]:
    u = utilities(answers, text, prev_persona, extra)
    m = max(u.values())
    e = {p: math.exp((v - m) / temperature) for p, v in u.items()}
    s = sum(e.values())
    return {p: e[p] / s for p in ORDER}


def apply_threshold(probs: Dict[str, float], threshold: float = THRESHOLD,
                    allow: Optional[Iterable[str]] = None) -> Dict[str, float]:
    """しきい値未満と、allow にないペルソナを外し、残りで合計1になるよう割り直す。"""
    allowed = set(allow) if allow is not None else set(probs)
    kept = {p: v for p, v in probs.items() if p in allowed and v >= threshold}
    if not kept:   # すべて外れたら、許可された中で最も確率の高い1つを残す
        pool = {p: v for p, v in probs.items() if p in allowed} or probs
        best = max(pool, key=pool.get)
        kept = {best: pool[best]}
    s = sum(kept.values())
    return {p: v / s for p, v in kept.items()}


def choose(answers: Sequence[int], text: Optional[str] = None, prev_persona: Optional[str] = None,
           allow: Optional[Iterable[str]] = None, extra: Optional[Dict[str, float]] = None,
           threshold: float = THRESHOLD, temperature: float = TEMPERATURE,
           rng: Optional[random.Random] = None) -> Decision:
    """このターンのペルソナを1つ決める。

    allow: ガードレールが候補を絞った時に渡す（例: つらさが強い時は雑談と全力肯定を外す）。
    rng:   再現したい時は random.Random(seed) を渡す。
    """
    probs = probabilities(answers, text, prev_persona, extra, temperature)
    eligible = apply_threshold(probs, threshold, allow)
    return Decision(sample(eligible, rng), probs, eligible, read_signals(text))


def sample(eligible: Dict[str, float], rng: Optional[random.Random] = None) -> str:
    """合計1の確率分布から1つ選ぶ。"""
    r = (rng or random).random()
    acc = 0.0
    for p, v in eligible.items():
        acc += v
        if r < acc:
            return p
    return max(eligible, key=eligible.get)


# ---------------------------------------------------------------------------
# 1段目: 誰が答えるか（もちこ / ぺん先生 / むちこ）
# ---------------------------------------------------------------------------
AGENTS = {
    "mochiko": {"name": "もちこ", "file": None, "max_chars": 150,     # file は PERSONAS のうち、選ばれた1つ
                "role": "共感・傾聴・雑談・励まし、公的な相談先や制度の案内"},
    "pen_sensei": {"name": "ぺん先生", "file": "pensensei.md", "max_chars": 200,
                   "role": "医学の知識の提供（論文検索）"},
    "muchiko": {"name": "むちこ", "file": "muchiko.md", "max_chars": 150,
                "role": "運動・ストレッチ・気分転換の提案"},
}
AGENT_ORDER = list(AGENTS)
DEFAULT_AGENT = "mochiko"

_EXERCISE = r"運動|ストレッチ|散歩|ウォーキング|体を動かし|身体を動かし|筋トレ|ヨガ|体操|肩こり|肩が凝|体が凝|体がなまっ|運動不足|骨盤(体操|底筋)|リフレッシュしたい|気分転換"
_RESOURCE = (r"(どこ|誰|だれ)に(相談|頼|聞)|相談(できる|したら|先|窓口)|窓口|預け|一時保育|一時預かり|産後ケア|ファミサポ|ファミリーサポート|支援センター|ヘルパー|家事代行"
             r"|制度|申請|児童館|保健センター|保健師")
_KNOW = (r"って(何|なに)|とは[?？]|について(教えて|知りたい)|教えて|調べて|知りたい|なぜ|なんで|原因|普通なの|大丈夫なの|いつから|いつまで"
         r"|(薬|熱|湿疹|予防接種|ワクチン|離乳食|授乳|母乳|ミルク|アレルギー|悪露|骨盤)")


def parse_router_output(text: Optional[str]) -> Optional[Dict[str, float]]:
    """prompts/orchestrator.md のLLMの出力（JSON）を、合計1の確率に直す。読めなければ None。"""
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)     # コードブロックの印や前置きがあっても、最初の{...}だけを見る
    if not m:
        return None
    try:
        raw = json.loads(m.group(0))
        probs = {a: float(raw[a]) for a in AGENT_ORDER}
    except (ValueError, KeyError, TypeError):
        return None
    if any(not math.isfinite(v) or v < 0 for v in probs.values()):
        return None
    total = sum(probs.values())
    return {a: v / total for a, v in probs.items()} if total > 0 else None


def keyword_router(text: Optional[str]) -> Dict[str, float]:
    """LLMが使えない時の簡易版。迷う時はもちこに寄せる。"""
    t = text or ""
    if re.search(_RESOURCE, t):                     # 相談先・制度・サービス探しは、もちこ（情報案内）の担当
        return {"mochiko": 0.80, "pen_sensei": 0.15, "muchiko": 0.05}
    if re.search(_EXERCISE, t):
        return {"mochiko": 0.15, "pen_sensei": 0.10, "muchiko": 0.75}
    if re.search(_KNOW, t):
        return {"mochiko": 0.20, "pen_sensei": 0.75, "muchiko": 0.05}
    return {"mochiko": 0.90, "pen_sensei": 0.05, "muchiko": 0.05}


@dataclass
class Route:
    agent: str
    agent_probabilities: Dict[str, float]       # しきい値適用前
    agent_eligible: Dict[str, float]            # しきい値適用後（候補だけで合計1）
    decision: Optional[Decision] = None         # もちこが答える時だけ。5つのペルソナの決定

    @property
    def persona(self) -> Optional[str]:
        return self.decision.persona if self.decision else None

    @property
    def prompt_file(self) -> str:
        return self.decision.prompt_file if self.decision else AGENTS[self.agent]["file"]

    @property
    def max_chars(self) -> int:
        return AGENTS[self.agent]["max_chars"]


def choose_route(answers: Sequence[int], text: Optional[str] = None, router_probs: Optional[Dict[str, float]] = None,
                 prev_persona: Optional[str] = None, allow_agents: Optional[Iterable[str]] = None,
                 allow_personas: Optional[Iterable[str]] = None, threshold: float = THRESHOLD,
                 rng: Optional[random.Random] = None) -> Route:
    """1ターンの経路を決める。

    router_probs:  1段目の確率。None なら keyword_router(text)。
    allow_agents:  ガードレールが答え手を絞る時に渡す（例: つらさが強い時は もちこ だけ）。
    allow_personas: もちこの中のペルソナを絞る時に渡す。
    """
    probs = router_probs or keyword_router(text)
    eligible = apply_threshold(probs, threshold, allow_agents)
    agent = sample(eligible, rng)
    decision = None
    if agent == "mochiko":
        decision = choose(answers, text, prev_persona, allow_personas, threshold=threshold, rng=rng)
    return Route(agent, probs, eligible, decision)


# ---------------------------------------------------------------------------
# モデルの性質を数字で確かめる（回答243通りについて。発話と直前のペルソナは考えない）
# ---------------------------------------------------------------------------
def coverage(threshold: float = THRESHOLD) -> dict:
    """複数のペルソナが候補に残る割合、候補数の分布、ペルソナごとの出現率。"""
    profiles = list(itertools.product((1, 2, 3), repeat=5))
    n_dist = {k: 0 for k in range(1, 6)}
    appears = {p: 0 for p in ORDER}       # 候補に残る回答パターンの数
    share = {p: 0.0 for p in ORDER}       # 実際に選ばれる割合（全パターン平均）
    top = {p: 0 for p in ORDER}           # 1位になるパターンの数
    for a in profiles:
        probs = probabilities(a)
        el = apply_threshold(probs, threshold)
        n_dist[len(el)] += 1
        top[max(probs, key=probs.get)] += 1
        for p, v in el.items():
            appears[p] += 1
            share[p] += v
    n = len(profiles)
    return {
        "threshold": threshold,
        "multi_persona_rate": sum(v for k, v in n_dist.items() if k >= 2) / n,
        "mean_candidates": sum(k * v for k, v in n_dist.items()) / n,
        "n_candidates": {k: v / n for k, v in n_dist.items()},
        "appears_rate": {p: appears[p] / n for p in ORDER},
        "selection_share": {p: share[p] / n for p in ORDER},
        "top_rate": {p: top[p] / n for p in ORDER},
    }


def variable_importance() -> dict:
    """変数重要度（VIM）: 各質問の回答がペルソナの出方をどれだけ動かすか。

    ある質問だけを 1→3 に変えた時の、確率分布の動き（総変動距離）を、他の4問の全81通りで平均する。
    shift は、その時の各ペルソナの確率の増減（ポイント）。
    """
    out = {}
    for q in range(5):
        tv, shift = 0.0, {p: 0.0 for p in ORDER}
        others = list(itertools.product((1, 2, 3), repeat=4))
        for o in others:
            lo, hi = list(o), list(o)
            lo.insert(q, 1)
            hi.insert(q, 3)
            p_lo, p_hi = probabilities(lo), probabilities(hi)
            tv += 0.5 * sum(abs(p_hi[p] - p_lo[p]) for p in ORDER)
            for p in ORDER:
                shift[p] += p_hi[p] - p_lo[p]
        out[f"Q{q + 1}"] = {"importance": tv / len(others), "shift": {p: v / len(others) for p, v in shift.items()}}
    total = sum(v["importance"] for v in out.values())
    for v in out.values():
        v["relative"] = v["importance"] / total
    return out


if __name__ == "__main__":
    c = coverage()
    print(f"しきい値 {c['threshold']:.0%}")
    print(f"複数のペルソナが候補に残る回答パターン: {c['multi_persona_rate']:.1%}（平均 {c['mean_candidates']:.2f} 個）")
    print("候補数の分布:", {k: f"{v:.1%}" for k, v in c["n_candidates"].items()})
    for p in ORDER:
        print(f"  {PERSONAS[p]['name']}: 候補に残る {c['appears_rate'][p]:.1%} / 選ばれる {c['selection_share'][p]:.1%} / 1位 {c['top_rate'][p]:.1%}")
    print("変数重要度（1→3で分布が動く大きさ）")
    for q, v in variable_importance().items():
        s = "  ".join(f"{PERSONAS[p]['name']} {d * 100:+.1f}" for p, d in v["shift"].items())
        print(f"  {q}: {v['importance']:.3f}（全体の {v['relative']:.0%}）  {s}")
