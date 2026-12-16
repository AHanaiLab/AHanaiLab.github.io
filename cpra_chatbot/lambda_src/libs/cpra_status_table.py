# -*- coding: utf-8 -*-
"""cpra_status（ペルソナのプロンプトに入れる背景メモ）1,458件の引き当て。

    from libs import cpra_status_table

    period, answers = cpra_status_table.locate(check, initial_state, today, research_period)   # どちらも、分からなければ None
    text = cpra_status_table.status_text(period, answers)                                      # 分からなければ None（従来の処理に戻す）

時期は「日付セグメント対応」シートのとおりに決める（period_code）。
本文は libs/data/cpra_status_1458.jsonl（build/build_contexts.py が作る）。
"""
import json
import os
from datetime import date, datetime
from datetime import date
from typing import Optional, Sequence

PERIOD_LABELS = {
    "P1": "妊娠初期中期",
    "P2": "妊娠後期",
    "P3": "産後2Mまで",
    "P4": "産後3-10M",
    "P5": "産後1Yごろ",
    "P6": "産後2Yごろ",
}


def period_code(today: date, due_date: Optional[date] = None, birth_date: Optional[date] = None) -> Optional[str]:
    """「日付セグメント対応」シートのとおりに時期を決める。対象外の期間は None を返す。

    出産日が登録されていれば出産日を、なければ出産予定日を使う。
      出産予定日の64日前まで      -> P1 妊娠初期中期
      出産予定日の63〜31日前      -> P2 妊娠後期
      出産予定日の30日前〜        -> 対象外
      産後0〜30日                 -> 対象外
      産後31〜60日                -> P3 / 61〜300日 -> P4 / 301〜694日 -> P5 / 695日〜 -> P6
    """
    if birth_date is not None:
        days = (today - birth_date).days
        if days < 0:
            raise ValueError("出産日が今日より後になっています")
        if days <= 30:
            return None
        if days <= 60:
            return "P3"
        if days <= 300:
            return "P4"
        if days <= 694:
            return "P5"
        return "P6"
    if due_date is None:
        raise ValueError("出産予定日か出産日のどちらかが必要です")
    days_to_due = (due_date - today).days
    if days_to_due >= 64:
        return "P1"
    if days_to_due >= 31:
        return "P2"
    return None


def context_id(period: str, answers: Sequence[int]) -> str:
    """時期コードと Q1〜Q5 の回答から コンテキストID（例: "P4-31332"）を作る。"""
    if period not in PERIOD_LABELS:
        raise ValueError(f"時期コードが不正です: {period!r}")
    answers = [int(a) for a in answers]
    if len(answers) != 5 or any(a not in (1, 2, 3) for a in answers):
        raise ValueError("回答は Q1〜Q5 の5つ、それぞれ 1〜3 で指定してください")
    return f"{period}-{''.join(str(a) for a in answers)}"


# 対象外の時期（出産予定日の30日前〜産後30日）や、5問にまだ答えていない時に入れる文面
FALLBACK_STATUS = (
    "（5つの質問への回答がまだない、または出産前後で質問の対象外の時期。時期も困りごとも分かっていない）\n"
    "■現在の時期: 不明（出産の前後かもしれない）\n"
    "■全体像: 分からない。妊娠中か産後か、何に困っているかを決めつけず、本人が話すことから知る。\n"
    "■避けたいこと: 状況を決めつけた話／パートナーや実家に頼れる前提の話\n"
    "■案内できる相談先: かかりつけの産院（医師・助産師）、地域の保健センター（保健師）"
)
DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "cpra_status_1458.jsonl")


class StatusStore:
    """cpra_status_1458.jsonl を読み込み、時期と回答で引けるようにする。"""

    def __init__(self, path: str = DEFAULT_PATH):
        self._by_id = {}
        with open(path, encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                self._by_id[rec["context_id"]] = rec

    def __len__(self) -> int:
        return len(self._by_id)

    def record(self, period: str, answers: Sequence[int]) -> dict:
        """本文に加え、全体像・使用ナレッジID・ペルソナの出現確率などを含む1件分を返す。"""
        return self._by_id[context_id(period, answers)]

    def get(self, period: Optional[str], answers: Optional[Sequence[int]]) -> str:
        """$prompt_session_attributes.cpra_status$ に入れる文章を返す。"""
        if period is None or answers is None:
            return FALLBACK_STATUS
        return self.record(period, answers)["cpra_status"]


_STORE = None


def get_store() -> "StatusStore":
    """Lambda の起動後、最初に使う時に1回だけ読み込む。"""
    global _STORE
    if _STORE is None:
        _STORE = StatusStore()
    return _STORE


def status_text(period: Optional[str], answers: Optional[Sequence[int]]) -> Optional[str]:
    """時期と回答が分かっていれば本文を返す。分からなければ None。"""
    if period is None or answers is None:
        return None
    return get_store().get(period, answers)


# ---- app.py の側のデータから、時期と回答を探す -------------------------------
# libs/initial_check.py と libs/research_period.py の中身を見ずに書いたので、よくある形を順に試す。
# 見つからなければ (None, None) を返し、app.py は従来の initial_check.build_cpra_status に戻る。
def _get(obj, name):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _answers_from(value) -> Optional[list]:
    try:
        if isinstance(value, dict):
            for keys in (["q1", "q2", "q3", "q4", "q5"], ["Q1", "Q2", "Q3", "Q4", "Q5"], ["1", "2", "3", "4", "5"], [1, 2, 3, 4, 5]):
                if all(k in value for k in keys):
                    value = [value[k] for k in keys]
                    break
            else:
                return None
        vals = [int(x) for x in value]
    except (TypeError, ValueError):
        return None
    return vals if len(vals) == 5 and all(v in (1, 2, 3) for v in vals) else None


def find_answers(initial_state) -> Optional[list]:
    """はじめの質問の回答 Q1〜Q5（1〜3）を探す。"""
    for name in ("answers", "cpra_answers", "cpra_scores", "scores", "cpra", "responses", "values"):
        got = _answers_from(_get(initial_state, name))
        if got:
            return got
    return _answers_from({f"q{i}": _get(initial_state, f"q{i}") for i in range(1, 6)})


def _date_of(value) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def find_period(check, today, research_period=None) -> Optional[str]:
    """時期コード P1〜P6 を探す。対象外の期間や、分からない時は None。"""
    if research_period is not None:      # period_of が (時期コードか時期名, 表示用の文字列) を返す形なら、それを使う
        try:
            seg = research_period.period_of(check, today)[0]
        except Exception:
            seg = None
        if isinstance(seg, str):
            if seg in PERIOD_LABELS:
                return seg
            for code, label in PERIOD_LABELS.items():
                if seg == label:
                    return code
    due = birth = None
    for name in ("due_date", "expected_date", "edd", "expected_delivery_date"):
        due = due or _date_of(_get(check, name))
    for name in ("birth_date", "delivery_date", "birthday", "child_birth_date"):
        birth = birth or _date_of(_get(check, name))
    if due is None and birth is None:
        return None
    try:
        return period_code(_date_of(today), due_date=due, birth_date=birth)
    except ValueError:
        return None


def locate(check, initial_state, today, research_period=None):
    """(時期コード, 回答) を返す。どちらも、分からなければ None。"""
    return find_period(check, today, research_period), find_answers(initial_state)
