"""テスト用の道具: AWS の部品(S3 / Lambda / SNS)の、偽物。AWS に接続せずに、バックエンドを試せる。"""
import importlib
import io
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("backend", "tools"):
    sys.path.insert(0, os.path.join(ROOT, sub))


class NoSuchKey(Exception):
    pass


class FakeS3:
    exceptions = types.SimpleNamespace(NoSuchKey=NoSuchKey)

    def __init__(self):
        self.store = {}

    def put_object(self, **k):
        self.store[k["Key"]] = k["Body"]

    def get_object(self, Bucket, Key):
        if Key not in self.store:
            raise NoSuchKey(Key)
        return {"Body": io.BytesIO(self.store[Key])}

    def copy_object(self, Bucket, Key, CopySource, **k):
        self.store[Key] = self.store[CopySource["Key"]]

    def delete_object(self, Bucket, Key):
        self.store.pop(Key, None)

    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        return {"KeyCount": min(MaxKeys, sum(k.startswith(Prefix) for k in self.store))}

    def generate_presigned_url(self, op, Params, ExpiresIn):
        return "https://example.invalid/signed/" + Params["Key"]


class FakeLambda:
    def __init__(self):
        self.calls = []

    def invoke(self, **k):
        self.calls.append(k)


class FakeSNS:
    def __init__(self):
        self.sent = []

    def publish(self, **k):
        self.sent.append(k)


def load(module, env, s3=None, lam=None, sns=None):
    """環境変数を設定して、バックエンドのモジュールを、偽の AWS 部品で、読み直す"""
    os.environ.update(env)
    clients = {"s3": s3 or FakeS3(), "lambda": lam or FakeLambda(), "sns": sns or FakeSNS()}
    boto3 = types.ModuleType("boto3")
    boto3.client = lambda name, **k: clients[name]
    config = types.ModuleType("botocore.config")
    config.Config = lambda **k: None
    sys.modules.update({"boto3": boto3, "botocore": types.ModuleType("botocore"), "botocore.config": config})
    sys.modules.pop(module, None)
    return importlib.import_module(module)


BASE_ENV = {
    "INBOX_BUCKET": "test-bucket", "NOTIFY_TOPIC_ARN": "", "OPEN_FROM": "2020-01-01T00:00:00+09:00",
    "OPEN_UNTIL": "2099-01-01T00:00:00+09:00", "MODELS_ENABLED": "1", "DAILY_MODEL_LIMIT": "2",
    "WORKER_FUNCTION": "worker", "TRIPO_API_KEY": "tsk_test", "TRIPO_API_BASE": "https://example.invalid/v3",
    "TRIPO_GEN_PARAMS": "",
}
