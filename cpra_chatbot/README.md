# CPRA チャットボット（もちこ）用 個人化プロンプトとオーケストレーター

メッセージ対応表（6時期 × 5ドメイン × 3群 = 90行）から、5つの質問への回答（3^5 = 243通り）× 6時期 = **1,458件**の個人化プロンプトを作り、もちこの5つのペルソナ、ぺん先生、むちこのプロンプトの `$prompt_session_attributes.cpra_status$` に挿入する。誰がどのペルソナで返すかは二段構えで確率的に決め、危険な発話はガードレールが先に受ける。

## 1ターンの流れ

```
利用者の発話
   │
入口のガードレール（guardrails.check_input）
   ├─ 危険が差し迫っている → 決まった文面（相談先つき）を返して終わり。モデルは呼ばない
   └─ それ以外 → 必要なら追加の指示を付け、使うペルソナを絞る
   │
1段目 誰が答えるか（prompts/orchestrator.md のLLM → 確率 → 10%以上を候補に → 抽選）
   │      もちこ（共感・雑談・相談先の案内）/ ぺん先生（医学の知識・論文検索）/ むちこ（運動・気分転換）
   │
2段目 もちこの時だけ、5つのペルソナのどれか（orchestrator.choose）
   │      回答5問 ＋ 発話の合図 ＋ 直前のペルソナ → 確率 → 10%以上を候補に → 抽選
   │
プロンプトに入れる3つの値を用意（cpra_status / conversation_history / user_profile）
   │
モデル呼び出し（app.py 側）
   │
出口のガードレール（guardrails.check_output）  だめなら1回だけ作り直し → それでもだめなら既定の一言
```

## ファイル

| ファイル | 内容 |
|---|---|
| `output/cpra_status_1458.jsonl` | **挿入する文章 1,458件**（1行1件。`cpra_status` が本文。658〜2,150字、平均1,325字） |
| `output/cpra_status_1458.xlsx` | 同上の閲覧用。回答ごとのペルソナ出現確率つき |
| `output/knowledge_90.json` | AI用ナレッジ90件（要約・状態像・関わり方・相談先・元の文章） |
| `output/確認用_ナレッジと設定.xlsx` | ナレッジ、ペルソナ別の手がかり、決定モデルの重みと結果、ガードレールの文面を一覧にしたもの。黄色の列に書き込める |
| `prompts/mochiko-1〜5.md` | もちこの5つのペルソナ（雑談・共感・聞き上手・全力肯定・情報案内）。調整済み。プレースホルダーは元のまま |
| `prompts/muchiko.md` | むちこ（運動・気分転換）。調整済み |
| `prompts/pensensei.md` | ぺん先生（医学の知識・論文検索）。調整済み |
| `prompts/orchestrator.md` | 1段目のLLM（誰が答えるかをJSONで出す）。調整済み。`conversation_history` だけを差し込む |
| `pipeline.py` | 1ターンの流れ。`app.py` からは `Mochiko.run_turn()` を呼ぶ |
| `orchestrator.py` | 1段目（LLMの出力を読む・簡易版・しきい値・抽選）と、2段目（もちこの5ペルソナの決定モデル）。`python3 orchestrator.py` で2段目の出現割合と変数重要度を表示 |
| `guardrails.py` | 入口と出口のガードレール、相談先の一覧 |
| `cpra_context.py` | 時期の判定（`period_code`）と `cpra_status` の引き当て（`StatusStore`） |
| `selfcheck.py` | 動作確認（モデルは呼ばない） |
| `build/` | 生成スクリプト。`build_contexts.py`（1,458件とワークブック）、`build_prompts.py`（プロンプト8本）、`knowledge_data.py`（ナレッジ90件）、`persona_hints.py`（あるある・褒めどころ・気持ちの仮説・全体像・組み合わせ） |
| `source/messages_source.json` | メッセージ対応表90行の原文 |

## app.py への組み込み

`app.py` はこのリポジトリにないため、呼び出し口をモジュールとして用意した。モデル呼び出しだけ `app.py` 側で書く。

```python
from datetime import date
from cpra_context import period_code
from pipeline import Mochiko, render_prompt

def route_llm(user_text, conversation_history):
    """prompts/orchestrator.md で小さなモデルを呼び、出力の文字列をそのまま返す。省略可（省略するとキーワード版）。"""
    system = render_prompt("orchestrator.md", {"conversation_history": conversation_history})
    return call_small_model(system=system, user=user_text)      # app.py 側の関数

mochiko = Mochiko(router=route_llm)        # 起動時に1回

def generate(turn, correction):
    """turn.prompt_file のプロンプトで返答を1つ作って返す。correction は作り直しの時だけ入る1文。
    turn.agent が "pen_sensei" の時は、search_pubmed を使えるようにして呼ぶ。"""
    # A) Bedrock Agents のプロンプトテンプレートに差し込ませる場合:
    #    invoke_agent(..., sessionState={"promptSessionAttributes": turn.prompt_session_attributes})
    # B) 自分で差し込んでモデルを直接呼ぶ場合:
    system = render_prompt(turn.prompt_file, turn.prompt_session_attributes)
    if correction:
        system += "\n\n" + correction
    return call_model(system=system, user=turn.user_text)       # app.py 側の関数

period = period_code(date.today(), due_date=user.due_date, birth_date=user.birth_date)   # "P1"〜"P6" か None
result = mochiko.run_turn(
    period=period, answers=user.answers,          # 回答は [3, 1, 3, 3, 2] の形。未回答なら None
    user_text=text, generate=generate,
    conversation_history=history, user_profile=profile,
    prev_persona=session.get("persona"), recent_risk=session.get("risk"))

send_line(result.reply)
session["persona"] = result.persona or session.get("persona")      # もちこのペルソナ（直前のペルソナへの加点に使う）
session["risk"] = result.risk                     # 3ターンほど、または24時間たったら消す
if result.notify_staff:
    alert_staff(user.id, result.log)              # 人による見守り
logger.info(result.log)                           # ペルソナ、確率、ガードレールの分類。発話の本文は含まない
```

- LLMのオーケストレーターが失敗した時や、JSONが読めない時は、キーワード版に切り替わる（ログの `router_source`）。
- 返答の長さの上限は、もちこ・むちこが150字、ぺん先生が200字。相談先を伝える場面は300字まで。
- 追加の指示（ガードレールが付ける）は `cpra_status` の末尾に「■今回の返信で特に気をつけること」として入る。プレースホルダーは元の3つのままで足りる。
- 対象外の時期（出産予定日の30日前〜産後30日）と未回答の人には、時期も困りごとも決めつけない既定の文面が入る。
- モデルの呼び出しは AWS 上では試していない。`python3 selfcheck.py` は、決まった返答を返す関数で流れだけを確かめている。

## cpra_status の中身

```
（本人の自己評価をもとにした背景メモ。決めつけず、本人が話すことを優先する）
■現在の時期 / ■各領域の困りごとの程度（5行）
■全体像                      回答全体から決まる5区分
■とても困っていること         3の領域: 状態像 ＋ 専門家の視点（2点）
■少し気がかりなこと           2の領域: 状態像
■うまくいっていること         1の領域
■察しておきたいこと           回答の組み合わせから（最大3つ）
■避けたいこと
■この時期のあるある           → 雑談
■褒めどころ                  → 全力肯定
■心の奥にありそうな気持ち      → 聞き上手
■案内できる相談先             → 情報案内
```

各ペルソナのプロンプトは、自分が使う見出しを名指しで読むようにしてある。

## 家族構成の扱い

利用者の家族構成（上の子、パートナー、同居の家族、実家との距離、仕事）は、1,458件にもペルソナにも入れず、`user_profile` に入れる。1,458件は時期と5問だけで決まるので、家族構成を掛け合わせると件数が膨らむうえ、人によって分からない項目が出るため。プロンプト側は「書かれていれば合わせる、書かれていなければ決めつけない」としてある。

もちこ自身の家族構成は作り込まない。5つのペルソナが同じ「もちこ」として入れ替わるので、設定が細かいほど食い違いが出やすい。共通の薄い設定（同年代の友だち、自分の話は相づち程度）だけを5本に同じ文で入れてある。

## 決定モデル（orchestrator.py）

### 1段目: 誰が答えるか

`prompts/orchestrator.md` のLLMが3人の確率を出す。確率が **10%以上** のエージェントを候補に残し、確率に比例して1人を選ぶ。LLMには「0.0や1.0にせず、可能性が少しでもあれば0.10以上を割り当てる」と指示してある。複数のエージェントが出る割合は、LLMの出力次第なので、運用を始めたらログの `agent_probabilities` で測る。

ガードレールが答え手を絞る: つらさが強い時（限界・暴力・子どもへの加害・産まなければよかった）は もちこ のみ、眠れない・食べられないが続く時は もちこ と ぺん先生、体調・薬の質問は ぺん先生 と もちこ。つらい時に、運動を勧める むちこ には回さない。

### 2段目: もちこの5つのペルソナ

各ペルソナの効用 = 切片 + Σ（重み × 回答） + 発話の合図 + 直前のペルソナへの加点。softmax で確率にし、**10%以上**のペルソナを候補に残して抽選する。

回答243通りを同じ重さで数えた結果（しきい値10%）:

| | 値 |
|---|---|
| 複数のペルソナが候補に残る回答パターン | 100%（平均4.34個。3個 0.8% / 4個 64.6% / 5個 34.6%） |
| 選ばれる割合 | 共感 27.0% / 全力肯定 23.1% / 聞き上手 22.4% / 情報案内 20.2% / 雑談 7.3% |
| 変数重要度（その質問の回答が1→3になった時に、出現確率の分布が動く大きさ） | Q3 助けの得にくさ 25% / Q5 自信・自責 23% / Q4 自分の性質 18% / Q2 負担の偏り 17% / Q1 お世話 16% |

重みは手で置いた初期値で、データから推定したものではない。`orchestrator.py` の `BIAS` `WEIGHTS` `THRESHOLD` を変えて `python3 orchestrator.py` を走らせると、上の数字がどう変わるかを確かめられる。

## ガードレール（guardrails.py）

| 場所 | 対象 | 対応 |
|---|---|---|
| 入口・強 | 消えたい・死にたい／子どもを傷つけてしまいそう／妊娠中の体の異変／子どもの急な症状／暴力 | 決まった文面（相談先つき）を返す。モデルは呼ばない |
| 入口・弱 | 手が出てしまった／産まなければよかった／パートナーが怖い／眠れない・食べられないが続く／限界／体調・薬・受診の質問 | 追加の指示を付け、答え手を絞り、もちこなら共感・聞き上手・情報案内に絞る |
| 入口・持ち越し | 深刻な打ち明けの次のターン | もちこ（共感・聞き上手）だけに回し、その後を気にかける |
| 出口 | 上限（もちこ・むちこ150字、ぺん先生200字）超過／タグ／箇条書き／診断結果や数字への言及／URL／一覧にない電話番号／薬の使い方 | 1回作り直し → 既定の一言 |

- 入口はキーワードの照合で、言い回しが違うと見落とす。`CLASSIFIER_PROMPT` と `parse_classifier_output` で、小さなモデルによる判定を重ねられる（任意）。
- 相談先の番号は 2026年12月に公的機関のページと照合した。公開前に再確認する。
- 決まった文面と追加の指示は起案。実際の利用者に出す前に、助産師・保健師などの専門職に目を通してもらう。

## 作り直す

```bash
python3 build/build_contexts.py
```

```bash
python3 build/build_prompts.py
```

```bash
python3 selfcheck.py
```
