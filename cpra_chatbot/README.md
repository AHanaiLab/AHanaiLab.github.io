# CPRA チャットボット（もちこ・ぺん先生・むちこ）用 個人化プロンプトと、app.py への組み込み

メッセージ対応表（6時期 × 5ドメイン × 3群 = 90行）から、5つの質問への回答（3^5 = 243通り）× 6時期 = **1,458件**の個人化文章（`cpra_status`）を作る。これを、既存の Lambda（`app.py`）が Bedrock Agent に渡す `promptSessionAttributes.cpra_status` に入れる。`app.py` の作りは変えていない（LINE → 現在のペルソナが返信 → Orchestrator が他の人の割り込みを判定、という流れのまま）。

## 先に確認してほしいこと

1. **もちこの5つのAgentと、プロンプトの対応**（メニューの文言から推測。違っていれば入れ替える）

   | app.py の `sub_persona` | 環境変数 | 入れるプロンプト |
   |---|---|---|
   | `default`（もちこが共感） | `MOCHIKO_AGENT_ID` | `prompts/mochiko-2.md`（共感・ミラーリング） |
   | `story`（ほっこりおはなし） | `MOCHIKO_EMPATHY_AGENT_ID`（名前が紛らわしい） | `prompts/mochiko-1.md`（雑談） |
   | `moyamoya` | `MOCHIKO_MOYAMOYA_AGENT_ID` | `prompts/mochiko-3.md`（聞き上手） |
   | `encourage` | `MOCHIKO_ENCOURAGE_AGENT_ID` | `prompts/mochiko-4.md`（全力肯定） |
   | `search` | `MOCHIKO_SEARCH_AGENT_ID` | `prompts/mochiko-5.md`（情報案内） |
   | ぺん先生 | `PEN_SENSEI_AGENT_ID` | `prompts/pensensei.md` |
   | むちこ | `MUCHIKO_AGENT_ID` | `prompts/muchiko.md` |
   | Orchestrator | `ORCHESTRATOR_AGENT_ID` | `prompts/orchestrator.md` |

2. **回答と時期の取り出し方**: `libs/` の中身（`initial_check` `research_period` など）は見られなかったので、`libs/cpra_status_table.py` の `locate()` が、時期と5問の回答を推測して取り出す。取り出せない時は従来の `initial_check.build_cpra_status` に戻る。ログの `cpraStatusSource` が `table` なら新しい文章、`legacy` なら従来のまま。`legacy` が続くなら、`app.py` の `build_cpra_status()` で回答と時期を直接渡す形に1か所だけ書き換える。
3. 「もちこが共感」は `sub_persona = default` でもあるため、5ペルソナの自動選択の対象になる（メニューで他の4つを選んだ時は、その選択を尊重する）。「共感だけに固定したい」なら、環境変数 `AUTO_SUB_PERSONA=0`。

## 役割の分け方

- **医学・健康（症状・薬・授乳・予防接種・発達など）は、ぺん先生だけ**が担当する。ぺん先生は AI であり**医師とは名乗らない**。「私はAIですので、診断の代わりにはなりませんが」は、診断・治療・薬に関わる回答にだけ添える（それ以外では毎回言わない）。固定メッセージも「ペン先生です。ご相談はなんでしょう？」に変えてある。
- **法律・制度（育休・手当・離婚・親権・養育費・職場のトラブルなど）は、3人のだれが答えてもよい**。一般的な仕組みを、それぞれの口調で伝える。個別の事案の法的判断は断定せず、市区町村の窓口や法テラスなど専門の相談先を勧める。ガードレールは法律の質問を止めない（`selfcheck.py` に確認例あり）。Orchestrator には、法律の質問だけを理由にぺん先生へ回さないよう書いてある。
- **もちことむちこは別のキャラクター**で、名前はそのまま。プロンプトにも「別のキャラクター」と明記してある。

## app.py の変更（最小差分）

元の `app.py` からの差分は `lambda_src/app.py.diff`、変更後の全体は `lambda_src/app.py`。変えた点:

| 場所 | 内容 |
|---|---|
| import・環境設定 | `cpra_status_table` `guardrails` `persona_decision` を追加。`INTERRUPT_THRESHOLD`（既定 0.10）`AUTO_SUB_PERSONA`（既定 1）`RISK_CARRY_HOURS`（既定 6）`ALERT_SNS_TOPIC_ARN`（任意）を追加 |
| 補助関数 | `build_cpra_status` `get_recent_risk` `save_recent_risk` `notify_staff` `resolve_sub_persona` `reply_limit` `guarded_invoke` |
| `on_message` の手順5 | 1,458件から `cpra_status` を引く → 入口のガードレール → 危険なら決まった文面を返して終わり（Agentは呼ばない）→ 必要なら答え手を絞る → 追加の指示を `cpra_status` の末尾に足す |
| 割り込みの選び方 | 元は「最大スコアが現在と違えば割り込み」。変更後は「現在以外で確率が `INTERRUPT_THRESHOLD`（10%）以上の中で最大の1人」が割り込む。**しきい値を下げた分、割り込みは増える**。多すぎれば環境変数を 0.20 などに上げる |
| 返信の呼び出し | `invoke_agent` → `guarded_invoke`（出口のチェック → 1回だけ作り直し → だめなら既定の一言。既定の一言は会話記憶に保存しない）。Orchestrator の呼び出しは元のまま |
| 文言 | ぺん先生の固定メッセージから「産婦人科医」を削除 |

DynamoDB の `userData` に `recent_risk` `recent_risk_at` を追加で書く（深刻な打ち明けの次の6時間、もちこの共感・聞き上手だけに回すため）。`ALERT_SNS_TOPIC_ARN` を使う場合は Lambda のロールに `sns:Publish` が必要。通知には発話の本文を入れない。

## Lambda に足すファイル

```
lambda_src/libs/guardrails.py           入口・出口のガードレールと相談先の一覧
lambda_src/libs/persona_decision.py     もちこ5ペルソナの決定モデル、割り込みの選び方
lambda_src/libs/cpra_status_table.py    時期の判定と cpra_status の引き当て
lambda_src/libs/data/cpra_status_1458.jsonl   1,458件（6.5MB）
```

`app.py` は `lambda_src/app.py` に置き換える。Bedrock の各Agentには `prompts/` のプロンプトを貼る（プレースホルダー `$prompt_session_attributes.cpra_status$` などは元のまま）。再試行が入ると応答時間が最大で2倍近くになるので、Lambda のタイムアウトに余裕があるか確認する。

## ファイル一覧

| ファイル | 内容 |
|---|---|
| `lambda_src/` | Lambda に入れるもの（上記） |
| `lambda_src/app.py.diff` | 元の app.py との差分 |
| `prompts/` | Bedrock Agent に貼るプロンプト8本（上の対応表） |
| `output/cpra_status_1458.xlsx` | 1,458件の閲覧用。回答ごとのペルソナ出現確率つき |
| `output/knowledge_90.json` | AI用ナレッジ90件 |
| `output/確認用_ナレッジと設定.xlsx` | ナレッジ、決定モデルの重みと結果、ガードレールの文面の一覧 |
| `selfcheck.py` | 動作確認。AWS・LINEを模した部品の上で、本物の `app.py` を動かす（Bedrock は呼ばない） |
| `build/` | 生成スクリプト（`build_contexts.py` `build_prompts.py` `knowledge_data.py` `persona_hints.py`） |
| `source/messages_source.json` | メッセージ対応表90行の原文 |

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

## 決定モデル（libs/persona_decision.py）

### エージェント間（もちこ / ぺん先生 / むちこ）

現在のペルソナが返信し、Orchestrator が出した確率のうち、**現在以外で10%以上**の最大1人が割り込みメッセージを出す。ガードレールが答え手を絞っている時は、その中からだけ選ぶ。返信の上限は、もちこ・むちこ150字、ぺん先生200字（相談先を伝える場面は300字）。

### もちこの5ペルソナ（`sub_persona = default` の時）

各ペルソナの効用 = 切片 + Σ（重み × 回答） + 発話の合図 + 直前のペルソナへの加点。softmax で確率にし、**10%以上**のペルソナを候補に残して抽選する。

回答243通りを同じ重さで数えた結果（しきい値10%）:

| | 値 |
|---|---|
| 複数のペルソナが候補に残る回答パターン | 100%（平均4.34個。3個 0.8% / 4個 64.6% / 5個 34.6%） |
| 選ばれる割合 | 共感 27.0% / 全力肯定 23.1% / 聞き上手 22.4% / 情報案内 20.2% / 雑談 7.3% |
| 変数重要度（その質問の回答が1→3になった時に、出現確率の分布が動く大きさ） | Q3 助けの得にくさ 25% / Q5 自信・自責 23% / Q4 自分の性質 18% / Q2 負担の偏り 17% / Q1 お世話 16% |

重みは手で置いた初期値で、データから推定したものではない。`persona_decision.py` の `BIAS` `WEIGHTS` `THRESHOLD` を変えて `python3 lambda_src/libs/persona_decision.py` を走らせると、上の数字がどう変わるかを確かめられる。

## ガードレール（libs/guardrails.py）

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
