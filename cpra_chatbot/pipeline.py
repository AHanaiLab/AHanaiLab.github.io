# -*- coding: utf-8 -*-
"""1ターン分の流れ。app.py からはこのファイルの関数を呼ぶ。

    入口のガードレール ─ 危険が差し迫っている → 決まった文面を返して終わり（モデルは呼ばない）
          │
    1段目 誰が答えるか（prompts/orchestrator.md のLLM。しきい値10%で候補を残し、抽選）
          │      もちこ / ぺん先生（医学の知識）/ むちこ（運動）。ガードレールが候補を絞ることがある
          │
    2段目 もちこの時だけ、5つのペルソナのどれか（決定モデル）
          │
    プロンプトに入れる3つの値を用意（cpra_status / conversation_history / user_profile）
          │
    モデル呼び出し（app.py 側の関数）
          │
    出口のガードレール ─ だめなら1回だけ作り直し → それでもだめなら既定の一言

使い方（app.py）

    from pipeline import Mochiko

    def route_llm(user_text, conversation_history):   # prompts/orchestrator.md で小さなモデルを呼び、出力をそのまま返す（任意）
        ...
        return llm_output_text

    mochiko = Mochiko(router=route_llm)     # 起動時に1回。cpra_status 1,458件を読み込む。router を渡さなければキーワード版

    def generate(turn, correction):         # モデル呼び出しは app.py 側で用意する
        # turn.agent                                "mochiko" / "pen_sensei" / "muchiko"
        # turn.persona                              もちこの時だけ5つのペルソナのどれか（それ以外は None）
        # turn.prompt_file                          使うプロンプト
        # turn.prompt_session_attributes            プロンプトの3つのプレースホルダーに入れる値
        # turn.user_text                            利用者の発話
        # correction                                作り直しの時だけ渡される、守ってほしい点（1文）
        ...
        return reply_text

    result = mochiko.run_turn(
        period="P4", answers=[3, 1, 3, 3, 2], user_text=text,
        conversation_history=history, user_profile=profile,
        prev_persona=session.get("persona"), recent_risk=session.get("risk"),
        generate=generate)

    reply_to_line(result.reply)
    session["persona"] = result.persona or session.get("persona")      # もちこのペルソナ。直前のペルソナへの加点に使う
    session["risk"] = result.risk          # 数ターン後に app.py 側で消す（README を参照）
    if result.notify_staff: ...            # 人による見守りに回す
    log(result.log)                        # 発話の本文は含まない
"""
import os
import random
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Sequence

import guardrails as G
import orchestrator as O
from cpra_context import StatusStore

ROOT = os.path.dirname(os.path.abspath(__file__))
PROMPT_DIR = os.path.join(ROOT, "prompts")
EXTRA_HEADING = "■今回の返信で特に気をつけること"
# 5問にまだ答えていない人や、対象外の時期の人は、すべて「2」として決定モデルにかける
NEUTRAL_ANSWERS = (2, 2, 2, 2, 2)
# 次のターンにも引き継ぐ分類（深刻な打ち明け）
CARRY_RISK = ("self_harm", "child_harm", "dv")


@dataclass
class Turn:
    """モデルを呼ぶ前に決まること。"""
    action: str                                   # "reply"（決まった文面を返す） / "generate"（モデルを呼ぶ）
    user_text: str
    reply: Optional[str] = None                   # action == "reply" の時の文面
    agent: Optional[str] = None                   # "mochiko" / "pen_sensei" / "muchiko"
    persona: Optional[str] = None                 # もちこの時だけ "chat" / "mirror" / "sort" / "praise" / "info"
    prompt_file: Optional[str] = None             # "mochiko-1.md" / "pensensei.md" / "muchiko.md" など
    prompt_session_attributes: Dict[str, str] = field(default_factory=dict)
    max_chars: int = G.MAX_REPLY_CHARS
    check: Optional[G.InputCheck] = None
    route: Optional[O.Route] = None
    router_source: Optional[str] = None           # "llm" / "keyword"


@dataclass
class Result:
    reply: str
    source: str                 # "guardrail" / "model" / "model_retry" / "trimmed" / "fallback"
    persona: Optional[str]      # もちこが答えた時だけ。決まった文面を返した時や、ぺん先生・むちこの時は None
    risk: Optional[str]         # 次のターンに recent_risk として渡す分類。なければ None
    notify_staff: bool
    log: dict
    agent: Optional[str] = None  # 決まった文面を返した時は None


def render_prompt(prompt_file: str, attributes: Dict[str, str]) -> str:
    """プロンプトのプレースホルダーを自分で埋める場合に使う（Bedrock Agents に任せるなら不要）。"""
    with open(os.path.join(PROMPT_DIR, prompt_file), encoding="utf-8") as f:
        text = f.read()
    for key, value in attributes.items():
        text = text.replace(f"$prompt_session_attributes.{key}$", value)
    return text


class Mochiko:
    def __init__(self, store: Optional[StatusStore] = None, threshold: float = O.THRESHOLD,
                 classifier: Optional[Callable] = None, rng: Optional[random.Random] = None,
                 router: Optional[Callable[[str, str], str]] = None):
        """classifier: キーワードで拾えなかった発話を判定する関数（guardrails.check_input を参照）。
        router:     (発話, 会話履歴) を受け取り、prompts/orchestrator.md のLLMの出力（JSON）をそのまま返す関数。
                    None や、失敗・JSONが読めない時は、キーワード版（orchestrator.keyword_router）を使う。
        """
        self.store = store or StatusStore()
        self.threshold = threshold
        self.classifier = classifier
        self.rng = rng
        self.router = router

    def _router_probs(self, user_text: str, conversation_history: str):
        if self.router is not None:
            try:
                probs = O.parse_router_output(self.router(user_text, conversation_history))
            except Exception:
                probs = None
            if probs:
                return probs, "llm"
        return O.keyword_router(user_text), "keyword"

    # ---- モデルを呼ぶ前 ---------------------------------------------------
    def prepare_turn(self, period: Optional[str], answers: Optional[Sequence[int]], user_text: str,
                     conversation_history: str = "", user_profile: str = "",
                     prev_persona: Optional[str] = None, recent_risk: Optional[str] = None) -> Turn:
        check = G.check_input(user_text, period, self.classifier, recent_risk)
        if check.action == "override":
            return Turn("reply", user_text, reply=check.reply, check=check)

        router_probs, router_source = self._router_probs(user_text, conversation_history)
        route = O.choose_route(answers if (answers is not None and period is not None) else NEUTRAL_ANSWERS,
                               text=user_text, router_probs=router_probs, prev_persona=prev_persona,
                               allow_agents=check.allow_agents, allow_personas=check.allow_personas,
                               threshold=self.threshold, rng=self.rng)
        status = self.store.get(period, answers)
        if check.extra_instruction:
            status += f"\n{EXTRA_HEADING}: {check.extra_instruction}"
        attributes = {
            "cpra_status": status,
            "conversation_history": conversation_history or "（まだ会話していない）",
            "user_profile": user_profile or "（まだ分かっていない。家族構成などを決めつけない）",
        }
        # 返答の長さ: 答え手ごとの上限。相談先を伝える場面（追加の指示で長さを広げた時）は、そちらを優先する
        max_chars = max(route.max_chars, check.max_chars) if check.max_chars > G.MAX_REPLY_CHARS else route.max_chars
        return Turn("generate", user_text, agent=route.agent, persona=route.persona, prompt_file=route.prompt_file,
                    prompt_session_attributes=attributes, max_chars=max_chars, check=check, route=route,
                    router_source=router_source)

    # ---- 1ターンを通しで ---------------------------------------------------
    def run_turn(self, period: Optional[str], answers: Optional[Sequence[int]], user_text: str,
                 generate: Callable[[Turn, Optional[str]], str],
                 conversation_history: str = "", user_profile: str = "",
                 prev_persona: Optional[str] = None, recent_risk: Optional[str] = None) -> Result:
        turn = self.prepare_turn(period, answers, user_text, conversation_history, user_profile, prev_persona, recent_risk)
        check = turn.check
        category = check.category
        risk = category if category in CARRY_RISK else (recent_risk if recent_risk in CARRY_RISK else None)
        log = {
            "context_id": f"{period}-{''.join(str(a) for a in answers)}" if (period and answers is not None) else None,
            "guardrail_action": check.action,
            "guardrail_category": category,
            "guardrail_matched": check.matched,
        }
        if turn.action == "reply":
            log.update(source="guardrail", agent=None, persona=None)
            return Result(turn.reply, "guardrail", None, risk, check.notify_staff, log)

        route = turn.route
        log.update(agent=turn.agent, router_source=turn.router_source,
                   agent_probabilities={a: round(v, 3) for a, v in route.agent_probabilities.items()},
                   agent_candidates={a: round(v, 3) for a, v in route.agent_eligible.items()},
                   persona=turn.persona)
        if route.decision:
            log.update(signals=route.decision.signals,
                       probabilities={p: round(v, 3) for p, v in route.decision.probabilities.items()},
                       candidates={p: round(v, 3) for p, v in route.decision.eligible.items()})

        violations = []
        source, reply = "fallback", G.FALLBACK_REPLY
        correction = None
        for attempt in ("model", "model_retry"):
            try:
                raw = generate(turn, correction)
            except Exception as e:          # モデル呼び出しの失敗で会話を止めない
                violations.append([f"error:{type(e).__name__}"])
                continue
            out = G.check_output(raw, turn.max_chars)
            violations.append(out.violations)
            if out.ok:
                source, reply = attempt, out.text
                break
            if out.violations == ["too_long"] and attempt == "model_retry":
                source, reply = "trimmed", G.trim_to_limit(out.text, turn.max_chars)
                break
            correction = out.correction_note()
        log.update(source=source, output_violations=violations)
        return Result(reply, source, turn.persona, risk, check.notify_staff, log, agent=turn.agent)
