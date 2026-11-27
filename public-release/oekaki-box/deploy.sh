#!/usr/bin/env bash
# お絵描きボックス 一括デプロイ:
#   sam build && sam deploy → フロントの API_BASE 差し込み → S3 同期 → CloudFront invalidation
# 使い方:
#   ./deploy.sh
#   OPEN_FROM=2026-04-01T00:00:00+09:00 OPEN_UNTIL=2026-04-30T23:59:59+09:00 \
#   NOTIFY_EMAIL=you@example.com TRIPO_API_KEY=tsk_xxx ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"
: "${OPEN_FROM:?OPEN_FROM を指定してください (例: 2026-04-01T00:00:00+09:00)}"
: "${OPEN_UNTIL:?OPEN_UNTIL を指定してください (例: 2026-04-30T23:59:59+09:00)}"

for _py in /opt/homebrew/opt/python@3.12/bin /usr/local/opt/python@3.12/bin; do
  [ -d "${_py}" ] && PATH="${_py}:${PATH}"
done
export PATH

MISSING=0
for c in sam aws python3.12; do
  if ! command -v "$c" >/dev/null 2>&1; then
    echo "エラー: $c が見つかりません (saqra-portal/deploy.sh と同じ前提です。brew install aws-sam-cli awscli python@3.12)" >&2
    MISSING=1
  fi
done
[ "${MISSING}" -eq 1 ] && exit 1

if ! aws sts get-caller-identity >/dev/null 2>&1; then
  echo "エラー: AWS 認証情報が未設定または無効です。'aws configure' を実行してください (region: ap-northeast-1)" >&2
  exit 1
fi

# メールアドレスを指定したときは、形が正しいか確かめる(説明用の文字をそのまま入れて、デプロイが途中で失敗するのを防ぐ)
if [ -n "${NOTIFY_EMAIL:-}" ]; then
  if ! [[ "${NOTIFY_EMAIL}" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$ ]]; then
    echo "エラー: NOTIFY_EMAIL が正しいメールアドレスではありません: ${NOTIFY_EMAIL}" >&2
    exit 1
  fi
fi

# Tripo のキーを指定したときは、デプロイの前に有効か確かめる(間違ったキーのままデプロイして、3Dが全部失敗するのを防ぐ)
if [ -n "${TRIPO_API_KEY:-}" ]; then
  case "${TRIPO_API_KEY}" in
    tsk_*) ;;
    *) echo "エラー: TRIPO_API_KEY が 'tsk_' で始まっていません。'tcli_' は client_id で、使えません。シークレットキー(tsk_...)を指定してください" >&2; exit 1 ;;
  esac
  CHECK_BASE="${TRIPO_API_BASE:-https://openapi.tripo3d.ai/v3}"
  CHECK="$(curl -s -m 20 -H "Authorization: Bearer ${TRIPO_API_KEY}" "${CHECK_BASE}/account/balance" || true)"
  case "${CHECK}" in
    *'"code":0'*) echo "==> Tripo キーを確認しました (${CHECK_BASE})" ;;
    *) echo "エラー: Tripo のキーが ${CHECK_BASE} で認められませんでした: ${CHECK}" >&2; exit 1 ;;
  esac
fi

STACK_NAME="${STACK_NAME:-oekaki-box}"
REGION="${AWS_REGION:-ap-northeast-1}"

PARAM_OVERRIDES=()
[ -n "${OPEN_FROM:-}" ] && PARAM_OVERRIDES+=("OpenFrom=${OPEN_FROM}")
[ -n "${OPEN_UNTIL:-}" ] && PARAM_OVERRIDES+=("OpenUntil=${OPEN_UNTIL}")
[ -n "${NOTIFY_EMAIL:-}" ] && PARAM_OVERRIDES+=("NotifyEmail=${NOTIFY_EMAIL}")
[ -n "${TRIPO_API_KEY:-}" ] && PARAM_OVERRIDES+=("TripoApiKey=${TRIPO_API_KEY}")
[ -n "${TRIPO_API_BASE:-}" ] && PARAM_OVERRIDES+=("TripoV3Base=${TRIPO_API_BASE}")
[ -n "${TRIPO_GEN_PARAMS:-}" ] && PARAM_OVERRIDES+=("TripoGenParams=${TRIPO_GEN_PARAMS}")
[ -n "${MIN_CREDITS:-}" ] && PARAM_OVERRIDES+=("MinCredits=${MIN_CREDITS}")
[ -n "${DAILY_MODEL_LIMIT:-}" ] && PARAM_OVERRIDES+=("DailyModelLimit=${DAILY_MODEL_LIMIT}")
[ -n "${RETENTION_DAYS:-}" ] && PARAM_OVERRIDES+=("RetentionDays=${RETENTION_DAYS}")

echo "==> sam build"
sam build

echo "==> sam deploy (stack: ${STACK_NAME}, region: ${REGION})"
DEPLOY_ARGS=(--stack-name "${STACK_NAME}" --region "${REGION}")
if [ "${#PARAM_OVERRIDES[@]}" -gt 0 ]; then
  DEPLOY_ARGS+=(--parameter-overrides "${PARAM_OVERRIDES[@]}")
fi
sam deploy "${DEPLOY_ARGS[@]}"

outputs() {
  aws cloudformation describe-stacks --stack-name "${STACK_NAME}" --region "${REGION}" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}
API_URL="$(outputs ApiUrl)"
BUCKET="$(outputs FrontendBucketName)"
DIST_ID="$(outputs DistributionId)"
FRONTEND_URL="$(outputs FrontendUrl)"

echo "==> フロントエンドに API_BASE を差し込み (${API_URL}/api)"
BUILD_DIR="$(mktemp -d)"
trap 'rm -rf "${BUILD_DIR}"' EXIT
for f in frontend/*.html; do
  sed "s|__API_BASE__|${API_URL}/api|g" "$f" > "${BUILD_DIR}/$(basename "$f")"
done
for f in frontend/*.js; do   # config.js など
  [ -e "$f" ] && cp "$f" "${BUILD_DIR}/$(basename "$f")"
done

echo "==> S3 へ同期 (s3://${BUCKET})"
aws s3 sync "${BUILD_DIR}/" "s3://${BUCKET}/" --delete --region "${REGION}"

echo "==> CloudFront キャッシュ削除 (${DIST_ID})"
aws cloudfront create-invalidation --distribution-id "${DIST_ID}" --paths "/*" >/dev/null

echo ""
echo "================ デプロイ完了 ================"
echo "公開URL        : ${FRONTEND_URL}"
echo "受付状況の確認 : curl ${API_URL}/api/status"
echo "届いた絵の取得 : ./fetch.sh"
echo "=============================================="
