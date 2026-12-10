# -*- coding: utf-8 -*-
"""個人化コンテキストの引き当て。

    from datetime import date
    from cpra_context import ContextStore, period_code

    store = ContextStore("output/contexts_1458.jsonl")
    period = period_code(today=date.today(), birth_date=date(2026, 6, 1))   # 例: "P4"
    if period is not None:
        context = store.get(period, [3, 1, 3, 3, 2])     # Q1〜Q5 の回答（1〜3）
"""
import json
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


class ContextStore:
    """contexts_1458.jsonl を読み込み、IDで引けるようにする。"""

    def __init__(self, path: str = "output/contexts_1458.jsonl"):
        self._by_id = {}
        with open(path, encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                self._by_id[rec["context_id"]] = rec

    def __len__(self) -> int:
        return len(self._by_id)

    def record(self, period: str, answers: Sequence[int]) -> dict:
        """コンテキスト本文に加え、使用ナレッジIDなどの付帯情報も含む1件分を返す。"""
        return self._by_id[context_id(period, answers)]

    def get(self, period: str, answers: Sequence[int]) -> str:
        """システムプロンプトに入れるコンテキスト本文を返す。"""
        return self.record(period, answers)["context"]
