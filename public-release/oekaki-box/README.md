# お絵描きボックス (Oekaki Box)

**匿名で絵を描いて送ってもらい、期間限定で作品を集めるための、小さなサーバーレス Web サービスです。**
参加者は、ログインなしで、ブラウザ(スマホ・タブレットも可)のキャンバスに絵を描いて送信します。
送られた絵は、運営者だけが読める非公開の保存先に入ります。希望すれば、AI で絵を 3D モデルにして、回転表示で確認してから送れます。
集めた作品は、VR ワールド(Unity / Cluster など)の美術館に、タイトル・コメント付きで飾るためのデータに変換できます。

> English summary is at the bottom of this page.

- 画面: HTML 1枚(ライブラリなし)。Canvas で描く。ペン・消しゴム・色・太さ・戻す・やり直す
- 受付: AWS(API Gateway + Lambda)。**受付期間はサーバー側で判定**(期間外は、投稿を断る)
- 保存: 非公開の S3。誰でも読める公開の一覧は、ありません(ギャラリー機能は、ありません)
- 3D(任意): 外部サービス [Tripo](https://www.tripo3d.ai/) の API で、絵を 3D(GLB)にする。送信前に確認でき、2Dだけも送れる
- 運営の道具: 取り込み、集計、監視(メール通知)、展示用の変換(Unity)

小規模で、期間限定のイベント向けに作りました。**大人数向けの本格的な投稿サイトではありません。** 使う前に、下の「安全と運営者の責任」を、お読みください。

## しくみ

```mermaid
flowchart LR
  U["参加者のブラウザ<br/>お絵描き画面"] -->|画面の配信| CF["CloudFront + S3<br/>(画面)"]
  U -->|"POST /api/submit, /api/preview"| API["API Gateway"]
  API --> L1["Lambda: ApiFunction"]
  L1 -->|絵・メタデータ| S3[("S3 受信箱<br/>非公開")]
  L1 -->|投稿の通知| SNS["SNS → メール"]
  L1 -. 非同期 .-> L2["Lambda: ModelWorker"]
  L2 -->|"画像 → 3D"| T["Tripo API<br/>(外部サービス)"]
  L2 -->|GLB| S3
  M["Lambda: Monitor<br/>30分ごと"] --> SNS
  CW["CloudWatch アラーム"] --> SNS
  S3 -->|fetch.sh| PC["運営者のPC"]
  PC -->|"curate / build"| UN["Unity / Cluster<br/>展示"]
```

| 部品 | 役目 |
|---|---|
| `frontend/index.html`, `frontend/config.js` | お絵描き画面。文言は `config.js` で変える |
| `backend/app.py` | 受付(状況、送信、3D の依頼・進み具合) |
| `backend/worker.py` | 絵 → Tripo → GLB。進み具合を保存し、失敗を指標(メトリクス)に出す |
| `backend/monitor.py` | 30分ごとの自己点検(Tripo のキー・クレジット・API) |
| `template.yaml` | AWS SAM のテンプレート(S3、CloudFront、Lambda、API、アラームなど、すべて) |
| `deploy.sh` | ビルド → デプロイ → 画面の公開 → キャッシュ削除 |
| `fetch.sh`, `tools/autofetch.sh` | 届いた作品を、手元(Google ドライブの同期フォルダなど)に取り込む |
| `tools/usage_report.py` | 3D 生成の回数・失敗を、日付ごとに集計 |
| `tools/tripo_try.py` | 同じ絵を、複数の設定で 3D 化して、見た目・重さ・時間を比べる |
| `tools/export_for_unity.py`, `unity/` | 展示する作品を選ぶ表 → Unity 用のデータ(額縁・説明板・3D) |

## 必要なもの

- **AWS アカウント**と、[AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)(認証済み)
- [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html)
- Python 3.12(Lambda の実行環境に合わせたビルドに使う。`sam build --use-container` でも可)
- (3D を使うなら)Tripo のアカウントと API のシークレットキー(`tsk_` で始まるもの)
- (展示するなら)Pillow(`pip3 install pillow`)、Unity、展示先のワールドの制作環境

## クイックスタート

```bash
git clone <このリポジトリのURL> oekaki-box
cd oekaki-box

# 3D なしで、まず動かす(受付期間は、必ず指定する)
OPEN_FROM=2026-04-01T00:00:00+09:00 \
OPEN_UNTIL=2026-04-30T23:59:59+09:00 \
./deploy.sh
```

最後に、公開URL(CloudFront)が表示されます。開くと、お絵描き画面が出ます。

```bash
# 受付の状態(open / before / closed)
curl https://<表示されたAPIのURL>/api/status

# 届いた作品を取り込む(./inbox/、または Google ドライブの同期フォルダ)
./fetch.sh
```

### 通知メールと 3D も使う

```bash
read -s "K?Tripo secret key: "    # zsh。bash なら: read -s -p "Tripo secret key: " K
NOTIFY_EMAIL=you@example.com \
OPEN_FROM=2026-04-01T00:00:00+09:00 OPEN_UNTIL=2026-04-30T23:59:59+09:00 \
TRIPO_API_KEY="$K" ./deploy.sh
```

- `NOTIFY_EMAIL` を指定すると、AWS から確認メールが届きます。**メール内のリンクを押して、承認してください**(押さないと、通知が届きません)。
- 通知は、投稿のお知らせと、**監視の警告(キー無効、クレジット不足、エラーなど)**が、同じアドレスに届きます。
- `deploy.sh` は、デプロイの前に、Tripo のキーが `tsk_` で始まるか、実際に使えるかを確認します。メールアドレスの形も確認します。

## 設定(デプロイのときの環境変数)

| 変数 | 内容 | 既定 |
|---|---|---|
| `OPEN_FROM` / `OPEN_UNTIL` | **受付の期間**(ISO 8601。必須)。期間外は、サーバーが投稿を断る | (必須) |
| `NOTIFY_EMAIL` | 通知を受け取るメールアドレス | なし |
| `TRIPO_API_KEY` | Tripo のシークレットキー。空なら、3D 機能は無効(絵だけ受け付ける) | なし |
| `TRIPO_API_BASE` | Tripo API の URL。**キーを発行したサイトに合わせる**(国際版は `.ai`、中国版は `.com`) | `https://openapi.tripo3d.ai/v3` |
| `TRIPO_GEN_PARAMS` | 3D 生成の設定の上書き。例: `face_limit=5000,enable_image_autofix=true` | 空 |
| `DAILY_MODEL_LIMIT` | 1日(JST)に3Dを作る回数の上限。超えたら、絵だけ受け付ける | 100 |
| `MIN_CREDITS` | Tripo のクレジット残高が、これを下回ったら、メールで警告 | 500 |
| `RETENTION_DAYS` | 受信箱の保存日数。過ぎたら、自動で削除 | 90 |
| `STACK_NAME`, `AWS_REGION` | CloudFormation のスタック名、リージョン | `oekaki-box`, `ap-northeast-1` |

期間を変えるときは、値を変えて、`./deploy.sh` をもう一度実行します。

## 画面の文言を変える

`frontend/config.js` を書き換えて、`./deploy.sh` を実行します。タイトル、冒頭の説明、展示の説明、送信後のお礼を、変えられます。
そのほかの文言は、小学校高学年が読める言葉で、`frontend/index.html` に書かれています。

## 3D 生成と軽量化

参加者は、絵を描いたあとに「3Dにしてみる」を押すと、絵が Tripo に送られて、3D モデルが作られます(1〜3分)。回転表示で確認して、「3Dもいっしょに送信」か「2Dの絵だけ送信」を選べます。

- 3D にする前に、絵の部分を切り抜いて、白背景の正方形(1024px)にして渡します。小さい絵や余白が多い絵は、崩れやすいためです。
- 送信のとき、サーバーが「プレビューで見た絵と同じか」を照合します。**絵を変えていたら、古い3Dは付けません**。
- 3D の失敗は、運営者にメールで知らせます。

### 3D を軽くする

VR ワールドなどに、たくさん並べると、モデルが重くなります。**重さのほとんどは、三角形(ポリゴン)の数と、色の画像の大きさ**です。

| 設定 | 三角形の上限 | 目安 |
|---|---|---|
| 標準(以前の既定) | 30,000 | 10体並べると、重くなりやすい |
| **軽量(いまの既定)** | **10,000** | 多くの用途で、足りる |
| 超軽量 | 5,000 | かなり軽い。形は、粗くなる |
| 低ポリ | `smart_low_poly=true` と `face_limit=8000` | すっきりした形。複雑な絵では、失敗することがある |

変えるには、デプロイのときに、`TRIPO_GEN_PARAMS="face_limit=5000"` を指定します。
**見た目と重さは、絵で変わります。** 本番の前に、`tools/tripo_try.py` で、同じ絵を複数の設定で作って、比べてください。

```bash
read -s "K?Tripo secret key: "; export TRIPO_API_KEY="$K"
python3 tools/tripo_try.py ~/my-drawing.png --crop     # 絵の大きさ・時間・GLB のファイルサイズが出る
```

展示用の変換(`tools/export_for_unity.py`)では、3D の三角形の数を、作品ごとに表示します。`--warn-tris` を超えると、警告します。色の画像は、`--model-tex-size`(既定 1024)で小さくできます。

## 運営

| やりたいこと | コマンド |
|---|---|
| 届いた作品を取り込む | `./fetch.sh`(取り込み済みは、再ダウンロードしない) |
| 10分おきに、自動で取り込む(Mac) | `./tools/autofetch.sh install` |
| 3D 生成の回数・失敗を、日付ごとに見る | `python3 tools/usage_report.py 30` |
| 受付の状態 | `curl <API>/api/status` |

### 監視

`NOTIFY_EMAIL` を指定すると、問題があれば、メールが届きます。
- **30分ごとの自己点検**: Tripo のキーが有効か、クレジットが `MIN_CREDITS` 以上か、受付 API が 5xx を返していないか。同じ問題は、6時間に1回まで。直ったら、知らせる。受付終了の1日後からは、動かない。
- **5分以内のアラーム**: 3D 生成の失敗、受付処理のエラー、3D 生成の異常終了(時間切れなど)、API の 5xx。

## 展示する(Unity / Cluster など)

1. `python3 tools/export_for_unity.py curate` で、**展示する作品を選ぶ表(CSV)**を作る。
   各作品の「展示方法」(額縁 / 3D / 両方 / 飾らない)、飾る場所の番号、タイトル・ニックネーム・コメントの誤字を、直せる。
   **不適切な内容や個人情報は、ここで外す。**
2. `python3 tools/export_for_unity.py build` で、絵、説明板(文字を画像にしたもの)、3D(OBJ + 画像)、`works.json` を作る。
   枠の数(額縁・台座)を超えると、エラーで教える。
3. `unity/README.md` に従って、Unity に取り込む(額縁・台座を並べるエディタ用スクリプトつき)。

> **確認の状況**: GLB を glTFast で Unity(6000.2.6f2)に取り込み、Cluster Creator Kit で Cluster にアップロードする流れは、作者が確認しています。
> このリポジトリの Unity 用スクリプト(額縁・台座の自動配置)は、実際の Unity では、まだ十分に確かめていません。最初は、テスト用のワールドで試してください。
> 展示先(Cluster など)の、容量・ポリゴン数・使えるシェーダーの上限は、各サービスの案内で確認してください。

## データの置き場所

受信箱(S3)の中身です。

```
drawings/<日付(UTC)>/<id>.png    絵
drawings/<日付(UTC)>/<id>.json   {"id","submitted_at","title","nickname","message","has_3d_model"}
drawings/<日付(UTC)>/<id>.glb    3D(3D 付きで送信したときだけ)
previews/<token>.*               3D のプレビュー用(送信されなかった分は、7日で自動削除)
jobs/<token>.json                3D 生成の状態(pending / running / done / failed)
quota/<日付(JST)>/<token>        1日の3D生成の回数の数え上げ
monitor/last_alert.json          監視の重複通知を防ぐ記録
```

上限: 絵は 3MB まで、タイトル 30 文字、ニックネーム 40 文字、コメント 500 文字。

## 安全と運営者の責任

**匿名で、誰でも使える作りです。公開する前に、次を確認してください。**

- **個人情報**: 匿名でも、絵やコメントに、名前や連絡先が書かれることがあります。展示や公開の前に、必ず人が確認してください(`curate` の表が、そのための場所です)。
- **参加者への説明**: 作品・ニックネーム・コメントを、どこで、誰に見せるか、いつまで保存するかを、先に伝えてください。
  3D にするときは、**絵が外部サービス(Tripo)に送られる**ことを、明らかにしてください(画面には、送る前の確認が出ますが、説明の文は、運営者が用意します)。
- **子どもが参加する場合**: 保護者の同意、学校や施設のルールに従ってください。このプロジェクトは、法的な助言をしません。
- **荒らし対策**: ログインがないので、荒らしや大量投稿を、完全には防げません。入っているのは、呼び出し回数の制限、見えない入力欄(ボット対策)、PNG の検査、サイズ・文字数の制限、3D の1日の上限です。公開の範囲が広いときは、AWS WAF や CAPTCHA などを、足してください。
- **キーの扱い**: Tripo のキーは、**リポジトリに入れないでください**。デプロイのときの環境変数で渡します。いまの作りでは、Lambda の環境変数に保存されます(Lambda の設定を読める人には、見えます)。より安全にするなら、AWS Secrets Manager への変更を、検討してください。
- **公開範囲**: 受信箱は、非公開です。3D のプレビューは、投稿者だけが知る推測できない鍵(128bit)と、15分で切れる署名つきURLで、見せています。CORS は、`*` です(画面を別のドメインから使うなら、絞ってください)。
- **外部サービスの規約と費用**: AWS と Tripo の、利用規約と料金を、確認してください。Tripo の費用は、3D を作るたびに、クレジットを消費します(1回の消費量は、設定と絵で変わります)。

## 既知の制限

- 受付期間の判定は、サーバーが正確に行いますが、画面を開いたまま期間が終わると、送信のときに、エラーになります。
- 3D は、線画のような平らな絵だと、目や口が飛び出すなど、思いどおりにならないことがあります。絵の描き方のコツ(1つのものを大きく、正面から、線は太く、べたぬり)で、だいぶ良くなります。
- Tripo の API の仕様は、変わることがあります。呼び出しは、`backend/worker.py` の `tripo_*` の3つの関数に、まとめてあります。
- 画面の文言は、日本語のみです。

## 開発とテスト

```bash
pip install pillow cfn-lint
python -m unittest discover -s tests -v    # AWS に接続せず、偽の部品で試す
cfn-lint template.yaml
```

テストは、受付・3D の依頼・進み具合・失敗の記録・監視・展示用の変換を、確かめます。GitHub Actions(`.github/workflows/ci.yml`)でも、同じことを実行します。

## 片付け

```bash
# 受信箱に、作品が残っているなら、先に ./fetch.sh で回収する。バケットは、空にしてから削除する
aws s3 rm s3://<受信箱のバケット名> --recursive
aws cloudformation delete-stack --stack-name oekaki-box
```

バケット名は、`aws cloudformation describe-stacks --stack-name oekaki-box` の出力(`InboxBucketName`)に、あります。

## ライセンスと免責

**研究・教育のための、非営利の利用に限り、無償で使えます(商用利用は、できません)。** 詳しくは `LICENSE`(英語が正式な文です)を、お読みください。
**これは、オープンソースライセンスではありません。**

- できること: 研究や教育のイベントで動かす、手元で改変する。
- できないこと: 販売、有料のサービスにする、広告や収益のために使う、商用の製品に組み込む。
- 再配布は、研究利用の人に限り、同じライセンスの文を付けた場合だけです。
- 研究機関に所属する方は、所属機関の知的財産・研究倫理のルールも、確認してください。

AWS、Tripo、Cluster、Unity は、それぞれの会社の製品・サービスで、このプロジェクトは、どの会社とも関係がありません。それらの利用規約と料金は、利用者の責任で、確認してください。
現状のまま提供します。本番で使う前に、運営者の責任で、安全性・費用・法令への適合を、確認してください。

## 問い合わせについて

**Issues は、受け付けていません。** 個別の質問や、不具合の対応は、行っていません。

---

## English summary

**Oekaki Box** is a small serverless web app (AWS SAM) for collecting anonymous drawings for a limited time.
Participants draw on a canvas (works on phones and tablets, no login) and submit; submissions go to a private S3 bucket that only the organizer can read.
Optionally, a drawing can be turned into a 3D model (GLB) through the third-party image-to-3D API [Tripo](https://www.tripo3d.ai/); the participant previews the model before submitting and can always submit the 2D drawing only.
Organizer tools: sync to a local/Drive folder, usage report, email monitoring (key/credits/API checks and CloudWatch alarms), and an export pipeline that turns selected works into Unity assets (framed pictures, caption plates, light-weight OBJ models) for a VR gallery.

Quick start: `OPEN_FROM=... OPEN_UNTIL=... ./deploy.sh` (see the Japanese sections above; UI strings are in `frontend/config.js`).
**Models are generated light by default (10,000 triangles); tune with `TRIPO_GEN_PARAMS="face_limit=5000"`.**
Read the "安全と運営者の責任" (safety and organizer responsibility) section before running it publicly: the service is anonymous and unauthenticated, content must be reviewed by a human before display, and 3D generation sends drawings to an external service.
Licensed for **non-commercial research and education use only** (see `LICENSE`; this is not an open-source license). Issues are not accepted. Not affiliated with AWS, Tripo, Unity or Cluster. The Unity editor script is not fully verified in a real Unity project yet.
