import os
import logging
import json
import math
import copy
import urllib.parse
import boto3
from botocore.config import Config
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime as dt
import datetime
from json import JSONDecodeError

from linebot import LineBotApi, WebhookHandler
from linebot.models import (
    MessageEvent, TextMessage, FollowEvent, PostbackEvent,
    TextSendMessage, UnfollowEvent,
    FlexSendMessage, BubbleContainer,
    MessageEvent,
    TextMessage,
    FollowEvent,
    PostbackEvent,
    TextSendMessage,
    UnfollowEvent,
    FlexSendMessage,
    BubbleContainer
)
from linebot.exceptions import InvalidSignatureError

# 外部ライブラリ (libsフォルダ)
from const import ReplyMessage
from libs import (
    conversation_end,
    default_event,
    follow_event,
    unfollow_event,
    initial_check,
    memory,
    participant,
    participation_guide,
    research_period,
    survey,
    # ガードレールとペルソナ決定（CPRA 1,458件の表を含む）
    cpra_status_table,
    guardrails,
    persona_decision,
)

# --- ロガー設定 ---
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# --- 環境変数 & LineBot設定 ---
LINE_CHANNEL_ACCESS_TOKEN = os.environ['LINE_CHANNEL_ACCESS_TOKEN']
LINE_CHANNEL_SECRET = os.environ['LINE_CHANNEL_SECRET']
LINE_BOT_API = LineBotApi(LINE_CHANNEL_ACCESS_TOKEN)
LINE_HANDLER = WebhookHandler(LINE_CHANNEL_SECRET)

AGENT_ID = os.environ.get('AGENT_ID')
ORCHESTRATOR_AGENT_ID = os.environ.get('ORCHESTRATOR_AGENT_ID')
ORCHESTRATOR_AGENT_ALIAS_ID = os.environ.get('ORCHESTRATOR_AGENT_ALIAS_ID')

# --- ガードレール・ペルソナ決定の設定（すべて環境変数で変えられる） ---
# 現在のキャラ以外で、Orchestrator の確率がこれ以上の人がいれば、いちばん高い1人が割り込む（既定10%）
INTERRUPT_THRESHOLD = float(os.environ.get('INTERRUPT_THRESHOLD', persona_decision.INTERRUPT_THRESHOLD))
# 1（既定）のとき、もちこの sub_persona が default なら、5つのペルソナを決定モデルで選ぶ。0 で従来どおり（常に default）
AUTO_SUB_PERSONA = os.environ.get('AUTO_SUB_PERSONA', '1') == '1'
# 深刻な打ち明け（消えたい・子どもに手が出そう・暴力）の後、何時間は明るいキャラに切り替えないか
RISK_CARRY_HOURS = float(os.environ.get('RISK_CARRY_HOURS', '6'))
# 設定した時だけ、深刻な打ち明けを SNS で知らせる（本文は送らず、分類と userId のみ）
ALERT_SNS_TOPIC_ARN = os.environ.get('ALERT_SNS_TOPIC_ARN')
# --- 応答時間（LINE のタイムアウトに直結するので、短く保つための設定）---
# 出口チェックで引っかかった時の作り直し（モデルをもう1回呼ぶので応答時間が倍近くになる）。既定はオフ
OUTPUT_RETRY = os.environ.get('OUTPUT_RETRY', '0') == '1'
# 現在のペルソナの返信と Orchestrator を同時に呼ぶ（1 = 同時）。既定はオン
PARALLEL_CALLS = os.environ.get('PARALLEL_CALLS', '1') == '1'
# Bedrock Agent への接続・読み取りのタイムアウト（秒）と再試行なし
BEDROCK_READ_TIMEOUT = int(os.environ.get('BEDROCK_READ_TIMEOUT', '20'))
BEDROCK_CONNECT_TIMEOUT = int(os.environ.get('BEDROCK_CONNECT_TIMEOUT', '3'))

REGION_NAME = os.environ.get("AWS_REGION", "ap-northeast-1")
TABLE_NAME = os.environ['DDB_TABLE_NAME']
API_GW_PROXY_ENDPOINT = os.environ.get('API_GW_PROXY_ENDPOINT')
# 同意文を見返すだけのページ（流入LIFF の側の agreement.html。#29）。
# 撤回した後や webhook を止めた後でも開けるよう、proxy を通さずに直接つなぐ
RESEARCH_CONSENT_URL = os.environ.get('RESEARCH_CONSENT_URL')
RESEARCH_CONSENT_BUTTON_LABEL = "同意書を確認する"


# ==========================================
# 設定定義セクション
# ==========================================

# --- 【設定1】ペルソナ定義 ---
AGENT_MAP = {
    "mochiko": {
        "default":   (os.environ.get('MOCHIKO_AGENT_ID'), os.environ.get('MOCHIKO_AGENT_ALIAS_ID')),
        "story":     (os.environ.get('MOCHIKO_EMPATHY_AGENT_ID'), os.environ.get('MOCHIKO_EMPATHY_ALIAS_ID')),
        "moyamoya":  (os.environ.get('MOCHIKO_MOYAMOYA_AGENT_ID'), os.environ.get('MOCHIKO_MOYAMOYA_ALIAS_ID')),
        "encourage": (os.environ.get('MOCHIKO_ENCOURAGE_AGENT_ID'), os.environ.get('MOCHIKO_ENCOURAGE_ALIAS_ID')),
        "search":    (os.environ.get('MOCHIKO_SEARCH_AGENT_ID'), os.environ.get('MOCHIKO_SEARCH_ALIAS_ID')),
    },
    "pen_sensei": {
        "default": (os.environ.get('PEN_SENSEI_AGENT_ID'), os.environ.get('PEN_SENSEI_AGENT_ALIAS_ID')),
    },
    "muchiko": {
        "default": (os.environ.get('MUCHIKO_AGENT_ID'), os.environ.get('MUCHIKO_AGENT_ALIAS_ID')),
    }
}

# --- 【設定2】リッチメニュー等の固定キーワード定義 ---
# フォーマット: "キーワード": ("親ペルソナ", "サブペルソナ", "固定返信メッセージ")
FIXED_KEYWORD_ACTIONS = {
    # もちこ：親友感、優しさ
    "もちこが共感":         ("mochiko", "default", "あなたの気持ちを全肯定😊 なんでも話してね"),
    "ほっこりおはなし":      ("mochiko", "story",   "今日あった「ほっこりエピソード」聞かせて💕"),
    "もちことモヤモヤまとめ": ("mochiko", "moyamoya", "モヤモヤしてること,全部受け止めるから言ってみて"),
    "励ましもちこ":         ("mochiko", "encourage", "おつかれさま！今日のがんばりをなんでも応援しちゃうよ！"),
    "一緒に調べる":         ("mochiko", "search", "オッケー！何について調べる？"),

    # ペン先生：安心感、医療、落ち着き
    "ぺん先生にきいてみる": ("pen_sensei", "default", "ペン先生です。ご相談はなんでしょう？"),

    # むちこ：勢い、筋肉、炎
    "むちことおしゃべり": ("muchiko", "default", "一緒に体動かそうか！！"),
}

# --- エラーメッセージ定義 ---
ERROR_MESSAGES = {
    "mochiko":    "ごめんね、ちょっと今調子が悪くって。\n少し時間を置いてから、もう一回話しかけてみて！",
    "pen_sensei": "申し訳ありません、少し接続が悪いようです。\n時間を置いてから、再度お声がけいただけますか？🍵",
    "muchiko":    "ごめんなさい、ちょっと今繋がらないみたい。\n深呼吸でストレッチして、また後でトライしてみてください！",
    "default":    "ごめんね、うまく繋がらないみたい💦\n少し時間を置いてからもう一度試してみてね。"
}

# --- 画像設定 ---
PERSONA_ICONS = {
    "mochiko":    os.environ.get('MOCHIKO_IMAGE_URL'),
    "pen_sensei": os.environ.get('PEN_SENSEI_IMAGE_URL'),
    "muchiko":    os.environ.get('MUCHIKO_IMAGE_URL'),
    "default":    os.environ.get('MOCHIKO_IMAGE_URL'),
}

PERSONA_DISPLAY_NAMES = {
    "mochiko":    "もちこ",
    "pen_sensei": "ペン先生",
    "muchiko":    "むちこ"
}

# --- Flex Message テンプレート ---
FLEX_BUBBLE_TEMPLATE = {
    "type": "bubble",
    "body": {
        "type": "box",
        "layout": "vertical",
        "contents": [
            {
                "type": "image",
                "url": "",
                "align": "start",
                "size": "xs",
                "margin": "none"
            },
            {
                "type": "text",
                "text": " ",
                "wrap": True,
                "margin": "md"
            }
        ]
    }
}


# ==========================================
# AWS クライアント初期化
# ==========================================
_POOL = ThreadPoolExecutor(max_workers=2)
bedrock_agent_runtime_client = None
bedrock_runtime_client = None
dynamodb = None
DDB_TABLE = None

try:
    bedrock_agent_runtime_client = boto3.client(
        'bedrock-agent-runtime', region_name=REGION_NAME,
        config=Config(connect_timeout=BEDROCK_CONNECT_TIMEOUT, read_timeout=BEDROCK_READ_TIMEOUT,
                      retries={'max_attempts': 1}))
    bedrock_runtime_client = boto3.client('bedrock-runtime', region_name=REGION_NAME)
    dynamodb = boto3.resource('dynamodb', region_name=REGION_NAME)
    DDB_TABLE = dynamodb.Table(TABLE_NAME)
except Exception as e:
    logger.error(f"Error initializing boto3 clients: {e}")


# ==========================================
# ヘルパー関数
# ==========================================

def save_action_log(line_id, action, data_dict=None):
    """DynamoDBに行動ログを保存"""
    if not DDB_TABLE:
        logger.error("DDB_TABLE is not initialized.")
        return False
    
    timestamp_str = dt.now().isoformat()
    try:
        item_data = {
            'userId': line_id,
            'dataType': f'log_{timestamp_str}',
            'action': action,
            'createdAt': timestamp_str
        }
        if data_dict:
            item_data.update(data_dict)
        
        DDB_TABLE.put_item(Item=item_data)
        logger.info(f"Log saved: {action} for {line_id}")
        return True
    except Exception as e:
        logger.error(f"Failed to write log: {e}")
        return False


def save_user_state(line_id, parent_persona, sub_persona="default"):
    """ユーザーの現在のペルソナ状態を保存"""
    if not DDB_TABLE:
        return
    try:
        DDB_TABLE.update_item(
            Key={'userId': line_id, 'dataType': 'userData'},
            UpdateExpression='SET persona = :p, sub_persona = :s',
            ExpressionAttributeValues={':p': parent_persona, ':s': sub_persona}
        )
        # 状態変更もログに残す
        save_action_log(line_id, "UpdateState", {"parent": parent_persona, "sub": sub_persona})
    except Exception as e:
        logger.error(f"DB Error: {e}")


def get_current_state(line_id):
    """現在の (parent_persona, sub_persona) を取得"""
    if not DDB_TABLE:
        return "mochiko", "default"
    try:
        resp = DDB_TABLE.get_item(Key={'userId': line_id, 'dataType': 'userData'})
        item = resp.get('Item', {})
        p = item.get('persona') or "mochiko"
        s = item.get('sub_persona') or "default"
        return p, s
    except Exception:
        return "mochiko", "default"


def get_recent_risk(line_id):
    """直近の深刻な打ち明けの分類（self_harm / child_harm / dv）。RISK_CARRY_HOURS を過ぎていれば None"""
    if not DDB_TABLE:
        return None
    try:
        item = DDB_TABLE.get_item(Key={'userId': line_id, 'dataType': 'userData'}).get('Item', {})
        risk, at = item.get('recent_risk'), item.get('recent_risk_at')
        if risk not in guardrails.CARRY_RISK or not at:
            return None
        if dt.now() - dt.fromisoformat(at) > datetime.timedelta(hours=RISK_CARRY_HOURS):
            return None
        return risk
    except Exception as e:
        logger.error(f"Recent risk read error: {e}")
        return None


def save_recent_risk(line_id, category):
    """深刻な打ち明けを覚えておく（次のターン以降、明るいキャラに切り替えないため）"""
    if not DDB_TABLE:
        return
    try:
        DDB_TABLE.update_item(
            Key={'userId': line_id, 'dataType': 'userData'},
            UpdateExpression='SET recent_risk = :r, recent_risk_at = :t',
            ExpressionAttributeValues={':r': category, ':t': dt.now().isoformat()}
        )
    except Exception as e:
        logger.error(f"Recent risk write error: {e}")


def notify_staff(line_id, category):
    """人が見守れるよう、深刻な打ち明けを知らせる。行動ログには必ず残し、ALERT_SNS_TOPIC_ARN があれば SNS にも送る"""
    save_action_log(line_id, "GuardrailNotify", {"category": category})
    if not ALERT_SNS_TOPIC_ARN:
        return
    try:
        boto3.client('sns', region_name=REGION_NAME).publish(
            TopicArn=ALERT_SNS_TOPIC_ARN,
            Subject="[CPRA bot] 見守りが必要な発話",
            Message=f"userId={line_id} category={category}（発話の本文は含めていません。行動ログを確認してください）")
    except Exception as e:
        logger.error(f"SNS notify error: {e}")


def build_cpra_status(check, initial_state):
    """
    (時期コード, 回答, cpra_status の文章, 出どころ) を返す。

    時期と回答が分かれば、1,458件の表から引く。分からなければ従来の initial_check.build_cpra_status に戻る
    （そのときは時期コードと回答が None になり、ガードレールは時期を問わずに見て、ペルソナの決定は全問「2」として考える）。
    """
    today = research_period.today_jst()
    period, answers, text = None, None, None
    try:
        period, answers = cpra_status_table.locate(check, initial_state, today, research_period)
        text = cpra_status_table.status_text(period, answers)
    except Exception as e:
        logger.error(f"CPRA status table error: {e}")
    if text is None:
        logger.warning(f"[CpraStatus] table not used (period={period}, answers={answers}); falling back to initial_check")
        return period, answers, initial_check.build_cpra_status(check, initial_state, today), "legacy"
    return period, answers, text, "table"


def resolve_sub_persona(parent, sub, message, answers, guard):
    """
    ガードレールが相談窓口・お金・詐欺・法律の話と見たターンは、サブペルソナをおはぎ（search）にする。
    それ以外では、もちこの sub_persona が default のときだけ、5つのペルソナを決定モデルで選ぶ。
    リッチメニューで選んだサブペルソナ（default 以外）は、そのまま使う。選んだ結果は DynamoDB に保存しない。
    """
    if parent == "mochiko" and guard is not None and getattr(guard, "force_sub", None):
        return guard.force_sub          # 相談窓口・お金・詐欺・法律の話は、このターンだけおはぎ（search）が答える（保存しない）
    if not (AUTO_SUB_PERSONA and parent == "mochiko" and sub == "default"):
        return sub
    try:
        return persona_decision.choose_sub(answers, message, allow_personas=guard.allow_personas).sub
    except Exception as e:
        logger.error(f"Sub persona decision error: {e}")
        return sub


def reply_limit(parent, guard):
    """返答の文字数の上限。相談先を伝える場面（ガードレールが広げた時）は、そちらを優先する"""
    limit = persona_decision.max_chars(parent)
    return max(limit, guard.max_chars) if guard.max_chars > guardrails.MAX_REPLY_CHARS else limit


def get_agent_ids(parent, sub):
    """
    ペルソナ名から (Agent ID, Agent Alias ID) のタプルを取得
    """
    ids = AGENT_MAP.get(parent, {}).get(sub)
    if not (ids and ids[0] and ids[1]):
        # この sub の環境変数（Agent ID / Alias ID）が未設定のとき。default に戻るが、気づけるようログに残す
        if sub != "default":
            logger.warning(f"[AgentMap] {parent}/{sub} の Agent ID・Alias ID が未設定のため default を使います（環境変数を確認）")
        ids = AGENT_MAP.get(parent, {}).get("default")

    if ids and isinstance(ids, tuple) and len(ids) == 2:
        return ids[0], ids[1]

    return None, None


def invoke_agent(agent_id, agent_alias_id, session_id, text, target_persona="default", session_attributes=None):
    """
    Bedrock Agentを呼び出し

    戻り値: (reply_text, is_error) のタプル。
        is_error が True の場合、reply_text はユーザー向けのエラーメッセージであり
        AIの実際の応答ではない。呼び出し側でログ上の区別に利用する。
    """
    if not bedrock_agent_runtime_client or not agent_id or not agent_alias_id:
        return ERROR_MESSAGES.get(target_persona, ERROR_MESSAGES["default"]), True
    
    # 基本のAPIパラメータ
    invoke_params = {
        'agentId': agent_id,
        'agentAliasId': agent_alias_id,
        'sessionId': session_id,
        'inputText': text
    }

    # セッション属性（CPRAデータなど）があれば付与
    if session_attributes:
        invoke_params['sessionState'] = {
            'promptSessionAttributes': session_attributes
        }
    
    logger.info(f"[AgentInput] alias={agent_alias_id} session={session_id} persona={target_persona} input={text}")

    try:
        resp = bedrock_agent_runtime_client.invoke_agent(**invoke_params)

        # 生成されたテキストを結合
        full_text = "".join([chunk['chunk']['bytes'].decode('utf-8') for chunk in resp.get('completion', [])])
        logger.info(f"[AgentOutput] alias={agent_alias_id} session={session_id} output={full_text}")

        # 1. 太字記号 "**" を削除
        cleaned_text = full_text.replace("**", "").replace("：", "")
        
        # 2. 箇条書き記号 "* " "- " を "・" に変換
        lines = cleaned_text.split('\n')
        cleaned_lines = []
        for line in lines:
            s_line = line.strip()
            if s_line.startswith("* ") or s_line.startswith("- "):
                cleaned_lines.append("・" + s_line[2:])
            else:
                cleaned_lines.append(s_line)
        
        return "\n".join(cleaned_lines).strip(), False

    except Exception as e:
        logger.error(f"Bedrock Error: {e}")
        # ペルソナに応じたエラーメッセージを返す
        return ERROR_MESSAGES.get(target_persona, ERROR_MESSAGES["default"]), True


# 直し方が決まっていて、モデルを呼び直さなくてよい違反
_SOFT_VIOLATIONS = {"tag", "too_long", "bullet", "emoji", "phone", "ishi"}


def guarded_invoke(agent_id, agent_alias_id, session_id, text, target_persona="default",
                   session_attributes=None, line_id=None, max_chars=None):
    """
    invoke_agent に、出口のガードレールを付けたもの。引数と戻り値は invoke_agent と同じ（reply_text, is_error）。

    長さ・タグ・箇条書き・絵文字・電話番号・「医師」は、その場で直す（モデルは呼ばない）。
    URL・薬の使い方・医師の名乗りは、キャラごとの一言を返す（is_error=True で返し、会話履歴や要約に混ぜない）。
    OUTPUT_RETRY=1 の時だけ、指示を足してもう1回作り直す（応答時間が倍近くになる）。
    """
    reply, is_error = invoke_agent(agent_id, agent_alias_id, session_id, text,
                                   target_persona=target_persona, session_attributes=session_attributes)
    if is_error:
        return reply, True

    limit = max_chars or persona_decision.max_chars(target_persona)
    out = guardrails.check_output(reply, limit)
    if out.ok:
        return out.text, False

    # 作り直さずに直せるもの（タグ・長さ・箇条書き・絵文字・電話番号・「医師」）は、その場で直す。モデルは呼ばない
    hard = [v for v in out.violations if v not in _SOFT_VIOLATIONS]
    if line_id:
        save_action_log(line_id, "GuardrailOutput", {"persona": target_persona, "violations": out.violations, "retry": bool(hard and OUTPUT_RETRY)})
    if not hard:
        return guardrails.trim_to_limit(out.text, limit), False

    # URL・薬の使い方・医師の名乗りなどは、直さず作り直すか、キャラごとの一言にする
    if OUTPUT_RETRY:
        retry_attrs = dict(session_attributes or {})
        retry_attrs['cpra_status'] = guardrails.add_instruction(retry_attrs.get('cpra_status', ''), out.correction_note())
        reply2, is_error2 = invoke_agent(agent_id, agent_alias_id, session_id, text,
                                         target_persona=target_persona, session_attributes=retry_attrs)
        if not is_error2:
            out2 = guardrails.check_output(reply2, limit)
            if out2.ok:
                return out2.text, False
            if all(v in _SOFT_VIOLATIONS for v in out2.violations):
                return guardrails.trim_to_limit(out2.text, limit), False
            if line_id:
                save_action_log(line_id, "GuardrailOutput", {"persona": target_persona, "violations": out2.violations, "retry": False})
    return guardrails.FALLBACK_BY_AGENT.get(target_persona, guardrails.FALLBACK_REPLY), True


def create_flex_message(message_text, parent_persona=None, alt_text=None,
                        switch_persona_target=None, proxy_button_url_key=None, line_id=None,
                        message_button_text=None, link_button=None, link_buttons=None):
    """
    Flex Messageの生成

    link_button は (ラベル, URL)。proxy を通さず、その URL を直接開くボタンを付けます（クリックは記録しない）。
    link_buttons は、その複数版 [(ラベル, URL), ...]。ガードレールが選んだ公式サイトのボタンを付けるのに使う。
    """
    display_text = message_text if message_text and message_text.strip() else "..."
    final_alt_text = alt_text if alt_text else f"メッセージが来ました！"
    
    bubble_dict = copy.deepcopy(FLEX_BUBBLE_TEMPLATE)
    
    # アイコン設定
    icon_url = PERSONA_ICONS.get(parent_persona, PERSONA_ICONS["default"])
    bubble_dict['body']['contents'][0]['url'] = icon_url
    bubble_dict['body']['contents'][1]['text'] = display_text

    # フッター (ボタン類) の作成
    footer_contents = []

    # 1. ペルソナ切り替えボタン（割り込みメッセージ用）
    if switch_persona_target:
        display_name = PERSONA_DISPLAY_NAMES.get(switch_persona_target, switch_persona_target)
        button_label = f"{display_name}に交代する"
        footer_contents.append({
            "type": "button",
            "style": "primary",
            "height": "sm",
            "action": {
                "type": "postback",
                "label": button_label,
                "data": f"action=switch_persona&persona={switch_persona_target}",
                "displayText": f"{display_name}とお話しする" 
            }
        })

    # 2. 押すとその文字を送るボタン（アンケートのお願いなど）
    if message_button_text:
        footer_contents.append({
            "type": "button",
            "style": "primary",
            "height": "sm",
            "action": {"type": "message", "label": message_button_text, "text": message_button_text}
        })

    # 3. ツール起動ボタン
    if proxy_button_url_key and line_id and API_GW_PROXY_ENDPOINT:
        proxy_url = f"{API_GW_PROXY_ENDPOINT}?userId={line_id}&key={proxy_button_url_key}"
        label = "詳細はこちら"
        if proxy_button_url_key == "mandala_chart":
            label = "子育てまんだらをみる"
        elif proxy_button_url_key == "usage_guide":
            label = "使い方ガイドを見る"
        elif proxy_button_url_key == "stretch_timer":
            label = "ストレッチタイマー起動"
        elif proxy_button_url_key == "squat_timer":
            label = "スクワットタイマー起動"
        elif proxy_button_url_key == "workout_video":
            label = "筋トレ動画を見る"
        elif proxy_button_url_key == "stress_bomb":
            label = "ストレスを爆破する"

        footer_contents.append({
            "type": "button",
            "style": "link",
            "height": "sm",
            "action": {"type": "uri", "label": label, "uri": proxy_url}
        })

    # 4. URL を直接開くボタン（proxy を通さない）
    for link_label, link_uri in ([link_button] if link_button else []) + list(link_buttons or []):
        footer_contents.append({
            "type": "button",
            "style": "link",
            "height": "sm",
            "action": {"type": "uri", "label": link_label, "uri": link_uri}
        })

    # フッターがあれば追加
    if footer_contents:
        bubble_dict["footer"] = {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "contents": footer_contents,
            "paddingTop": "md"
        }
    
    try:
        container = BubbleContainer.new_from_json_dict(bubble_dict)
        return FlexSendMessage(alt_text=final_alt_text, contents=container)
    except Exception:
        return TextSendMessage(text=display_text)


def reply_to_line(token, msgs):
    """LINEへの返信ラッパー"""
    if not isinstance(msgs, list):
        msgs = [msgs]
    LINE_BOT_API.reply_message(token, msgs)


def reply_if_any(token, msgs):
    """メッセージがあるときだけ返信する（同じ人へのギフトの配布が同時に走ったときは、もう一方が返すので空になる）"""
    if msgs:
        reply_to_line(token, msgs)


# --- ヘルパー関数 (変更なし) ---
def invoke_agent_and_get_completion(agent_id, agent_alias_id, session_id, input_text):
    if not bedrock_agent_runtime_client:
        logger.error("bedrock_agent_runtime_client is not initialized.")
        raise Exception("Bedrock client not initialized.")
    try:
        logger.info(f"Invoking agent_alias_id: {agent_alias_id} for session: {session_id}")
        response = bedrock_agent_runtime_client.invoke_agent(
            agentId=agent_id, agentAliasId=agent_alias_id,
            sessionId=session_id, inputText=input_text,
        )
        completion = ""
        event_stream = response.get('completion', [])
        for chunk_event in event_stream:
            if 'chunk' in chunk_event:
                chunk_bytes = chunk_event['chunk']['bytes']
                decoded_chunk = chunk_bytes.decode('utf-8')
                completion += decoded_chunk
        logger.info(f"Agent {agent_alias_id} raw response: {completion}")

        cleaned_completion = completion.strip()
        if completion != cleaned_completion:
            logger.info(f"Agent {agent_alias_id} cleaned response: '{cleaned_completion}'")
        
        return cleaned_completion
    
    except Exception as e:
        logger.error(f"Error invoking agent {agent_alias_id}: {e}")
        raise e

def require_participant(line_event):
    """
    参加者かどうかを確かめます（ADR-0040）。

    参加者なら判定の結果を返します。参加者でなければ案内を返事し、判定できなければ
    一時エラーを返事して、どちらも None を返します（呼び出し元はそこで処理を終える）。
    """
    try:
        check = participant.check_participant(line_event.source.user_id)
    except participant.ParticipantStatusUnavailable as e:
        # 「判定できない」を「参加者でない」と同じに扱うと、一時的な障害で参加者を止めてしまうため分ける。
        # 参加者かどうか分からない人なので、行動ログは書かない（ADR-0019）
        logger.error(f"参加者かどうかを判定できませんでした: {e}")
        reply_to_line(
            line_event.reply_token,
            TextSendMessage(text=ReplyMessage.DEFAULT_ERROR_MESSAGE))
        return None

    if check.is_participant:
        return check

    # 研究に参加していない人の LINE ID・発言は残さない（ADR-0019）。件数を把握するためだけに、
    # イベントごとの使い捨ての ID で書く。同じ人が何度来たかは区別しない（意図して追わない）
    save_action_log(str(uuid.uuid4()), "ParticipationRequired", {"reason": check.status.value})
    reply_to_line(line_event.reply_token, participation_guide.build_message(check.status))
    return None

def reply_if_conversation_ended(line_event, line_id, check):
    """
    研究期間を終えた人（8日目から）には終わりの返事を返し、True を返します（呼び出し元はそこで処理を終える）。
    会話を続けられる人には何もせず、False を返します（2026-10-27 華井先生定例の Q3）。
    """
    messages = conversation_end.end_messages(line_id, check, research_period.today_jst())
    if not messages:
        return False
    save_action_log(line_id, "ConversationEnded")
    reply_to_line(line_event.reply_token, messages)
    return True

def pass_initial_questions(line_event, line_id, check):
    """
    はじめの質問を答え終えた人（と、質問を出さない人）なら、その状態を返します。
    答え終えていない人にはフォームのボタンを、記録を読めないときは一時エラーを返事して、どちらも None を返します
    （呼び出し元はそこで処理を終える）。
    記録を読めないまま通すと、質問の結果なしで AI と話した会話ができてしまうので、通さずに止めます（2026-11-12）。
    """
    try:
        state = initial_check.load_state(line_id, check)
    except Exception as e:
        logger.error(f"Initial check read error: {e}")
        save_action_log(line_id, "InitialCheckReadError")
        reply_to_line(line_event.reply_token, TextSendMessage(text=ReplyMessage.DEFAULT_ERROR_MESSAGE))
        return None
    if state.needs_answers:
        reply_if_any(line_event.reply_token, initial_check.pending_messages(line_id, state))
        return None
    return state

def get_current_persona(line_id):
    if not DDB_TABLE:
        logger.error("DDB_TABLE is not initialized.")
        return ""
    try:
        response_ddb = DDB_TABLE.get_item(
            Key={'userId': line_id, 'dataType': 'userData'}
        )
        if 'Item' in response_ddb and 'persona' in response_ddb['Item']:
            persona = response_ddb['Item']['persona']
            logger.info(f"Current persona for {line_id}: {persona}")
            return persona
        else:
            logger.warning(f"No persona found for {line_id}. Defaulting to empty string.")
            return ""
    except Exception as e:
        logger.error(f"Error getting persona from DDB for {line_id}: {e}")
        return "" 
    
def _is_finite_score(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False

    try:
        return math.isfinite(v)
    except OverflowError:
        return False

# ==========================================
# メインハンドラー (Message)
# ==========================================

# ==========================================
# メインハンドラー (Message)
# ==========================================

@LINE_HANDLER.add(MessageEvent, message=TextMessage)
def on_message(line_event):
    line_id = line_event.source.user_id
    message = line_event.message.text
    session_id = f"{line_id}-{datetime.date.today().strftime('%Y%m%d')}"

    # ★ 参加者かどうかを最初に確かめる（撤回した人を通さないため）
    check = require_participant(line_event)
    if check is None:
        return  # ここで処理を終了し、以降の機能は実行しない

    # ------------------------------------
    # 1. ツール系コマンド
    # ------------------------------------
    if message in [
        "うちのこいくつ？",
        "子育てまんだら",
        "AIたちの楽しい使い方",
        "研究同意の確認",
        "ストレッチを始める",
        "スクワットを始める",
        "筋トレ動画をみる",
        "ストレスBOMB",
        "ID",
        survey.SURVEY_KEYWORD,
        survey.REQUEST_KEYWORD,
        ]:
        handle_tool_command(line_event, message, line_id, check)
        return

    # ------------------------------------
    # 2. 研究期間の終わり（8日目から、会話・キャラの切り替え・はじめの質問の代わりに終わりの返事を返す）
    # ------------------------------------
    if reply_if_conversation_ended(line_event, line_id, check):
        return

    # ------------------------------------
    # 3. はじめの質問（答え終えるまで、会話とキャラの切り替えの代わりにフォームのボタンを出す）
    # ------------------------------------
    initial_state = pass_initial_questions(line_event, line_id, check)
    if initial_state is None:
        return

    # ------------------------------------
    # 4. キーワードによる強制切り替え
    # ------------------------------------
    if message in FIXED_KEYWORD_ACTIONS:
        target_parent, target_sub, fixed_reply = FIXED_KEYWORD_ACTIONS[message]
        
        # ログ保存
        save_action_log(line_id, "FixedKeywordSwitch", {
            "triggerKeyword": message,
            "targetParent": target_parent,
            "targetSub": target_sub
        })

        # DB更新
        save_user_state(line_id, target_parent, target_sub)
        
        # 固定メッセージ送信
        reply_msg = create_flex_message(
            fixed_reply, 
            parent_persona=target_parent,
            alt_text=fixed_reply
        )
        reply_to_line(line_event.reply_token, reply_msg)
        return

    # ------------------------------------
    # 5. 通常会話 (Orchestrator判定)
    # ------------------------------------
    current_parent, current_sub = get_current_state(line_id)

    # ユーザー入力を最初に記録（Orchestratorのタイムアウトやパース失敗でも消えないように）
    save_action_log(line_id, "UserMessage", {
        "userInput": message,
        "currentParent": current_parent,
        "currentSub": current_sub
    })

    # 時期とはじめの質問の CPRA の結果（CPRA の API は呼ばない。2026-10-21 華井先生定例）
    # 時期と回答が分かれば1,458件の表から、分からなければ従来の initial_check から作る
    cpra_period, cpra_answers, cpra_status_text, cpra_source = build_cpra_status(check, initial_state)

    # ★ 入口のガードレール（危険な発話は、モデルを呼ばずに決まった返事を返す）
    guard = guardrails.check_input(message, cpra_period, recent_risk=get_recent_risk(line_id))
    if guard.action != "pass":
        save_action_log(line_id, "GuardrailInput", {
            "guardAction": guard.action, "category": guard.category, "matched": guard.matched,
            "allowAgents": guard.allow_agents or [], "allowPersonas": guard.allow_personas or [],
        })
    if guard.category in guardrails.CARRY_RISK:
        save_recent_risk(line_id, guard.category)
    if guard.notify_staff:
        notify_staff(line_id, guard.category)

    if guard.action == "override":
        save_action_log(line_id, "ReplyGuardrail", {"category": guard.category, "replyText": guard.reply})
        reply_to_line(line_event.reply_token, create_flex_message(
            guard.reply, parent_persona="mochiko", alt_text=guard.reply[:20], link_buttons=guard.links))
        try:
            memory.save_and_maybe_summarize(
                DDB_TABLE, bedrock_runtime_client, line_id, message, guard.reply, "mochiko", "default")
        except Exception as mem_e:
            logger.error(f"Memory Save Error: {mem_e}")
        return

    # つらさが強い時などは、答え手を絞る（現在のキャラが絞った中にいなければ、このターンから切り替える）
    if guard.allow_agents and current_parent not in guard.allow_agents:
        current_parent, current_sub = guard.allow_agents[0], "default"
        save_user_state(line_id, current_parent, current_sub)

    # もちこ（default）なら、5つのペルソナを決定モデルで選ぶ
    current_sub_used = resolve_sub_persona(current_parent, current_sub, message, cpra_answers, guard)

    # 会話メモリの取得
    try:
        memory_attrs = memory.build_memory_attributes(DDB_TABLE, line_id)
    except Exception as e:
        logger.error(f"Memory Fetch Error: {e}")
        memory_attrs = {"conversation_history": "会話履歴なし", "user_profile": "データなし"}

    session_attributes = {
        # ガードレールの追加の指示は、cpra_status の末尾に「■今回の返信で特に気をつけること」として入る
        'cpra_status': guardrails.add_instruction(cpra_status_text, guard.extra_instruction),
    }
    session_attributes.update(memory_attrs)

    # 現在のペルソナの返信は Orchestrator の結果に左右されないので、同時に呼んで待ち時間を縮める
    curr_agent_id, curr_alias_id = get_agent_ids(current_parent, current_sub_used)
    _curr_args = dict(
        target_persona=current_parent, session_attributes=session_attributes,
        line_id=line_id, max_chars=reply_limit(current_parent, guard))
    current_future = (_POOL.submit(guarded_invoke, curr_agent_id, curr_alias_id, session_id, message, **_curr_args)
                      if PARALLEL_CALLS else None)

    def get_current_reply():
        if current_future is not None:
            return current_future.result()
        return guarded_invoke(curr_agent_id, curr_alias_id, session_id, message, **_curr_args)

    # Orchestrator実行 (agent_id と alias_id の両方を渡す)
    orch_resp, orch_is_error = invoke_agent(
        ORCHESTRATOR_AGENT_ID,
        ORCHESTRATOR_AGENT_ALIAS_ID,
        session_id,
        message,
        target_persona="default",
        session_attributes=session_attributes
    )
    if orch_is_error:
        logger.error(f"Orchestrator invoke failed for {line_id}; falling back to current persona")

    start_idx = orch_resp.find('{')
    end_idx = orch_resp.rfind('}')

    if start_idx != -1 and end_idx != -1:
        cleaned_orch_resp = orch_resp[start_idx:end_idx+1]
    else:
        cleaned_orch_resp = orch_resp.strip()

    # --- Orchestrator応答の「解釈」だけを try で囲む ---
    # 不正な形式・値はすべて事前チェックで ValueError に正規化して捕捉するため、
    # 捕捉対象は JSONDecodeError / ValueError に限定する。応答生成・返信は try の
    # 外に置き、想定外の例外は握りつぶさず送出する（フォールバック二重呼び出し・
    # reply_token 再利用による返信失敗を避ける）。
    try:
        result_dict = json.loads(cleaned_orch_resp)

        # 想定外の型・空・非数値スコアを明示的に弾く（比較時の例外任せにしない）
        if not isinstance(result_dict, dict) or not result_dict:
            raise ValueError(f"orchestrator response is not a non-empty object: {result_dict!r}")
        # NaN/Infinity は json.loads が受理し isinstance も通るため math.isfinite で弾く
        # （最大値選定が不定になるのを防ぐ）
        if not all(
            _is_finite_score(v) for v in result_dict.values()
        ):
            raise ValueError(f"orchestrator scores are not all finite numbers: {result_dict!r}")

        # 現在のキャラ以外で INTERRUPT_THRESHOLD 以上の確率の人がいれば、いちばん高い1人が割り込む。
        # ガードレールが答え手を絞っている時は、その中だけ
        suggested_parent = persona_decision.pick_interrupt(
            result_dict, current_parent, AGENT_MAP, guard.allow_agents, INTERRUPT_THRESHOLD)

        # 選ばれたペルソナが未知なら割り込みを行わず現在ペルソナにフォールバック
        if suggested_parent not in AGENT_MAP:
            logger.warning(f"unknown suggested persona '{suggested_parent}', ignoring interrupt")
            suggested_parent = current_parent

    except (JSONDecodeError, ValueError) as e:
        logger.error(f"Orchestrator Logic Error: {e}")
        save_action_log(line_id, "ErrorOrchestrator", {
            "userInput": message,
            "error": str(e),
            "orchestratorRaw": orch_resp,
            "invokeFailed": orch_is_error,  # True=呼び出し自体が失敗 / False=解釈失敗
        })

        # フォールバック: 現在ペルソナで1回だけ応答し、返信までここで完結させて return
        # （同時に呼んである返信をそのまま使う）
        reply_text, fallback_is_error = get_current_reply()

        save_action_log(line_id, "ReplyFallbackPersona", {
            "parent": current_parent,
            "sub": current_sub_used,
            "aliasId": curr_alias_id,
            "replyText": reply_text,
            "isError": fallback_is_error
        })

        reply_to_line(line_event.reply_token, create_flex_message(reply_text, parent_persona=current_parent))

        try:
            if fallback_is_error:
                # エラー定型文を履歴・要約に混入させない
                logger.warning("Skip memory save: reply is an error fallback message.")
            else:
                memory.save_and_maybe_summarize(
                    DDB_TABLE, bedrock_runtime_client,
                    line_id, message, reply_text,
                    current_parent, current_sub_used,
                )
        except Exception as mem_e:
            logger.error(f"Memory Save Error: {mem_e}")
        return

    # --- 解釈成功後の応答生成・返信（想定外例外はフォールバックに流さず素直に送出）---
    # ログ保存: Orchestratorの判断
    save_action_log(line_id, "OrchestratorResult", {
        "userInput": message,
        "currentParent": current_parent,
        "currentSub": current_sub,
        "orchestratorRaw": orch_resp,
        "suggestedParent": suggested_parent,
        "interruptThreshold": INTERRUPT_THRESHOLD,
        "cpraStatusSource": cpra_source,
        "subUsed": current_sub_used,
    })

    messages_to_send = []

    # 現在のペルソナでの応答 (Agent ID, Alias ID, session_attributesを渡す)
    current_reply_text, current_is_error = get_current_reply()

    # ログ保存: 現在のペルソナの応答
    save_action_log(line_id, "ReplyCurrentPersona", {
        "parent": current_parent,
        "sub": current_sub_used,
        "aliasId": curr_alias_id,
        "replyText": current_reply_text,
        "isError": current_is_error
    })

    msg1 = create_flex_message(
        current_reply_text,
        parent_persona=current_parent,
        alt_text=current_reply_text[:20],
        # 相談窓口・お金・詐欺・法律の話では、確認済みの公式サイトのボタンを付ける（エラーの定型文には付けない）
        link_buttons=None if current_is_error else guard.links
    )
    messages_to_send.append(msg1)

    # もしペルソナが違うなら、割り込みメッセージを追加
    interrupt_reply_text = None
    interrupt_is_error = False
    interrupt_persona_name = None

    if suggested_parent != current_parent:
        interrupt_sub = resolve_sub_persona(suggested_parent, "default", message, cpra_answers, guard)
        interrupt_persona_name = suggested_parent
        int_agent_id, int_alias_id = get_agent_ids(suggested_parent, interrupt_sub)

        # 割り込みエージェントの応答生成
        interrupt_reply_text, interrupt_is_error = guarded_invoke(
            int_agent_id,
            int_alias_id,
            session_id,
            message,
            target_persona=suggested_parent,
            session_attributes=session_attributes,
            line_id=line_id,
            max_chars=reply_limit(suggested_parent, guard)
        )

        # ログ保存: 割り込み発生
        save_action_log(line_id, "ReplyInterruptPersona", {
            "suggestedParent": suggested_parent,
            "aliasId": int_alias_id,
            "replyText": interrupt_reply_text,
            "isError": interrupt_is_error
        })

        msg2 = create_flex_message(
            interrupt_reply_text,
            parent_persona=suggested_parent,
            switch_persona_target=suggested_parent, # ボタン付与
            alt_text=interrupt_reply_text[:100]
        )
        messages_to_send.append(msg2)

    # まとめて返信
    reply_to_line(line_event.reply_token, messages_to_send)

    # 会話メモリへの保存 (エラー定型文は履歴・要約に混入させない)
    try:
        if current_is_error:
            logger.warning("Skip memory save: reply is an error fallback message.")
        else:
            interrupt_to_save = interrupt_reply_text
            if interrupt_to_save and interrupt_is_error:
                interrupt_to_save = None
            memory.save_and_maybe_summarize(
                DDB_TABLE, bedrock_runtime_client,
                line_id, message, current_reply_text,
                current_parent, current_sub_used,
                interrupt_response=interrupt_to_save,
                interrupt_persona=interrupt_persona_name if interrupt_to_save else None,
            )
    except Exception as mem_e:
        logger.error(f"Memory Save Error: {mem_e}")


def handle_tool_command(line_event, message, line_id, check):
    """ツール系コマンドの処理"""
    if message == "うちのこいくつ？":
        save_action_log(line_id, "GetInformation", {"button": "how_old_my_baby"})
        
        # 1. 流入LIFF で残した出産予定日・出産日から、今日の時期を数える（例：妊娠5M3W）
        _, period_label = research_period.period_of(check, research_period.today_jst())

        months, weeks = None, None
        # 例: "妊娠10M2W" または "5M3W" から月と週を一度に抽出
        match = re.search(r'(\d+)M(\d+)W', period_label)
        if match:
            months = int(match.group(1))
            weeks = int(match.group(2))
        
        # 2. 時期に応じたメッセージの出し分け（ペン先生のトーン）
        if months is not None and weeks is not None:
            if "妊娠" in period_label:
                reply_text = (
                    f"お子さんは妊娠{months}ヶ月（{weeks}週）時期ですね。お腹の中で赤ちゃんがすくすく育っていますよ🌿\n"
                    "『子育てまんだら』の【妊婦島】も参考にしながら、今はご自身のお身体を第一に、ゆったり過ごしてくださいね👨‍⚕️"
                )
            else:
                reply_text = (
                    f"お子さんは生後{months}ヶ月（{weeks}週）時期ですね🌿\n"
                    "毎日体力勝負だと思います。本当にお疲れ様です！『子育てまんだら』もぜひ覗いてみてくださいね👨‍⚕️"
                )
        else:
            # データがない場合や判定できない場合のデフォルト
            reply_text = (
                "お子さんの毎日の成長、本当に素晴らしいですね🌿\n"
                "今の時期の『子育てまんだら』をチェックしてみましょう！お子さんの成長に合わせて、色々な発見がありますよ👨‍⚕️"
            )

        msg = create_flex_message(
            reply_text,
            parent_persona="pen_sensei",
        )
        reply_to_line(line_event.reply_token, msg)

    elif message == "子育てまんだら":
        save_action_log(line_id, "ShowProxyButton", {"button": "mandala_chart"})
        msg = create_flex_message(
            "子育ての全体が「まんだら」みたいに広がる地図になっています🗺️✨\n今の気持ちや気になるところから、自由に辿ってみてくださいね🧭",
            parent_persona="pen_sensei",
            proxy_button_url_key="mandala_chart",
            line_id=line_id
        )
        reply_to_line(line_event.reply_token, msg)
        
    elif message == "AIたちの楽しい使い方":
        save_action_log(line_id, "ShowProxyButton", {"button": "usage_guide"})
        msg = create_flex_message(
            "私たち3人にはそれぞれ得意分野があるんです👨‍⚕️💪😊\n特徴を知って、もっと頼ってもらえると嬉しいです📖✨",
            parent_persona="pen_sensei",
            proxy_button_url_key="usage_guide",
            line_id=line_id
        )
        reply_to_line(line_event.reply_token, msg)
        
    elif message == "研究同意の確認":
        # 同意文を見返すページへ直接つなぐ（proxy を通さないので、クリックは記録しない。#29）
        save_action_log(line_id, "ShowLinkButton", {"button": "research_consent"})
        if not RESEARCH_CONSENT_URL:
            logger.error("RESEARCH_CONSENT_URL が設定されていないため、同意文のページのボタンを付けられません")
        msg = create_flex_message(
            "研究へのご協力をありがとうございます🤝✨\n研究同意の内容はこちらからいつでも確認できます",
            parent_persona="pen_sensei",
            link_button=(RESEARCH_CONSENT_BUTTON_LABEL, RESEARCH_CONSENT_URL) if RESEARCH_CONSENT_URL else None,
        )
        reply_to_line(line_event.reply_token, msg)

    elif message == "ストレッチを始める":
        save_action_log(line_id, "ShowProxyButton", {"button": "stretch_timer"})
        msg = create_flex_message(
            "20秒伸ばして10秒で姿勢を変える、4分間タイマーがはじまるよ♪肩や腰を呼吸を止めずにしっかり伸ばしてね〜！💪",
            parent_persona="muchiko",
            proxy_button_url_key="stretch_timer",
            line_id=line_id
        )
        reply_to_line(line_event.reply_token, msg)
        
    elif message == "スクワットを始める":
        save_action_log(line_id, "ShowProxyButton", {"button": "squat_timer"})
        msg = create_flex_message(
            "20秒動いて10秒休む、4分間タイマーがはじまるよ♪まずはゆっくりスクワットからはじめてみよう🦵🔥\nナイスファイト！✨（運動の仕方は動画を参考にしてね）",
            parent_persona="muchiko",
            proxy_button_url_key="squat_timer",
            line_id=line_id
        )
        reply_to_line(line_event.reply_token, msg)

    elif message == "筋トレ動画をみる":
        save_action_log(line_id, "ShowProxyButton", {"button": "workout_video"})
        msg = create_flex_message(
            "筋トレはフォームが命！！😤\n骨盤底筋にしっかり効かせて産後を乗り切ろう！📺",
            parent_persona="muchiko",
            proxy_button_url_key="workout_video",
            line_id=line_id
        )
        reply_to_line(line_event.reply_token, msg)

    elif message == "ストレスBOMB":
        save_action_log(line_id, "ShowProxyButton", {"button": "stress_bomb"})
        msg = create_flex_message(
            "イライラやモヤモヤを書いて爆発しちゃうよ💣💥\n何を書いても残らず消えるから安心して色々書き出してみてね！",
            parent_persona="muchiko",
            proxy_button_url_key="stress_bomb",
            line_id=line_id
        )
        reply_to_line(line_event.reply_token, msg)

    elif message == "ID":
        explanation_text = (
            "【IDの使い方】\n"
            "アンケート回答時などに必要な、あなた専用のIDです。\n\n"
            "👇この次のメッセージを長押ししてコピー＆ペーストしてください。\n\n"
        )
        msg_intro = TextSendMessage(text=explanation_text)
        msg_id = TextSendMessage(text=line_id)

        reply_to_line(line_event.reply_token, [msg_intro, msg_id])

    elif message == survey.SURVEY_KEYWORD:
        reply_if_any(line_event.reply_token, survey.start_or_resume(line_id, check, research_period.today_jst()))

    elif message == survey.REQUEST_KEYWORD:
        save_action_log(line_id, "SurveyRequestShown")
        msg = create_flex_message(
            survey.REQUEST_MESSAGE,
            parent_persona="mochiko",
            alt_text=survey.REQUEST_TITLE,
            message_button_text=survey.SURVEY_KEYWORD,
        )
        reply_to_line(line_event.reply_token, msg)


# ==========================================
# Postback & その他イベントハンドラー
# ==========================================

@LINE_HANDLER.add(PostbackEvent)
def on_postback(line_event):
    line_id = line_event.source.user_id

    # ★ 最優先: 参加者かどうかを確かめる
    check = require_participant(line_event)
    if check is None:
        return  # ここで処理を終了し、以降の機能は実行しない

    data = dict(urllib.parse.parse_qsl(line_event.postback.data))
    
    # 研究期間を終えた人は、キャラの切り替えを止める（ギフトのボタンは通す）
    if data.get("action") == "switch_persona" and reply_if_conversation_ended(line_event, line_id, check):
        return

    if data.get("action") == "switch_persona":
        # はじめの質問を答え終えるまでは、古い「交代する」ボタンでもキャラを切り替えず、フォームのボタンを出す
        # （メッセージのときと同じ）
        if pass_initial_questions(line_event, line_id, check) is None:
            return

        new_parent = data.get("persona")
        
        # ログ保存
        save_action_log(line_id, "PostbackSwitch", {"targetParent": new_parent})

        # ボタン経由は「デフォルト」サブペルソナへ更新
        save_user_state(line_id, new_parent, "default")
        
        display_name = PERSONA_DISPLAY_NAMES.get(new_parent, new_parent)
        fixed_msg = f"{display_name}に交代しました！"
        
        msg = create_flex_message(fixed_msg, parent_persona=new_parent)
        reply_to_line(line_event.reply_token, msg)

    elif data.get("action") == survey.CLAIM_GIFT_ACTION:
        reply_if_any(line_event.reply_token, survey.claim_gift(line_id, check))

@LINE_HANDLER.add(FollowEvent)
def on_follow(e):
    follow_event.handle_follow(e)

@LINE_HANDLER.add(UnfollowEvent)
def on_unfollow(e):
    unfollow_event.unfollow(e)

@LINE_HANDLER.default()
def default(e):
    default_event.reply_default_message(e)


# ==========================================
# Lambda エントリーポイント
# ==========================================

def lambda_handler(event, context):
    if not LINE_HANDLER or not bedrock_agent_runtime_client:
        return {"statusCode": 500, "body": "Internal Error"}
    
    try:
        LINE_HANDLER.handle(event["body"], event["headers"]["x-line-signature"])
        return {"statusCode": 200, "body": "OK"}
    except Exception as e:
        logger.error(e)
        return {"statusCode": 500, "body": "Error"}
