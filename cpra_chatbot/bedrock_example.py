# -*- coding: utf-8 -*-
"""Amazon Bedrock 上の Claude に、共通プロンプト＋個人化コンテキストを入れて会話する最小例。

    pip install "anthropic[bedrock]"
    AWS_REGION=<Claudeを有効にしたリージョン> python3 bedrock_example.py

AWSの認証情報は通常の方法（環境変数、プロファイル、IAMロール）で渡す。
このファイルは構成を示すための例で、AWS環境での動作確認はしていない。
"""
import os
from datetime import date

from anthropic import AnthropicBedrockMantle

from cpra_context import ContextStore, period_code

MODEL = "anthropic.claude-opus-5-5"   # Bedrock のモデルID。利用するモデルに合わせて変える
HERE = os.path.dirname(os.path.abspath(__file__))

client = AnthropicBedrockMantle(aws_region=os.environ["AWS_REGION"])
store = ContextStore(os.path.join(HERE, "output", "contexts_1458.jsonl"))
BASE_PROMPT = open(os.path.join(HERE, "system_prompt_base.md"), encoding="utf-8").read()

# モデルが応答を控えた時に利用者へ返す文
FALLBACK_REPLY = "うまくお返事できませんでした。お急ぎの時や心配な時は、かかりつけの産院・小児科や、お住まいの地域の保健センターにご相談ください。"


def build_system(period: str, answers: list[int]) -> list[dict]:
    """共通プロンプトと個人化コンテキストを、別々のブロックとして並べる。

    共通プロンプトは全利用者で同じなので先に置く。cache_control を付けておくと、
    同じ内容の繰り返し分が割引料金で読まれる（短すぎるプロンプトはキャッシュされない）。
    """
    return [
        {"type": "text", "text": BASE_PROMPT, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": store.get(period, answers), "cache_control": {"type": "ephemeral"}},
    ]


def reply(system: list[dict], history: list[dict]) -> str:
    """history は [{"role": "user"|"assistant", "content": "..."}] の会話履歴。"""
    response = client.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=system,
        messages=history,
    )
    if response.stop_reason == "refusal":
        return FALLBACK_REPLY
    return "".join(block.text for block in response.content if block.type == "text")


if __name__ == "__main__":
    # 例: 6か月前に出産、Q1〜Q5 の回答が 3,1,3,3,2 の利用者
    today = date.today()
    period = period_code(today=today, birth_date=date.fromordinal(today.toordinal() - 180))
    if period is None:
        raise SystemExit("この時期は質問票の対象外です（出産予定日の30日前〜産後30日）")
    system = build_system(period, [3, 1, 3, 3, 2])
    history = [{"role": "user", "content": "夜ぜんぜん寝てくれなくて、もう限界かもしれません"}]
    print(reply(system, history))
