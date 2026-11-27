import base64
import json
import unittest

from helpers import BASE_ENV, FakeLambda, FakeS3, FakeSNS, load


def png(tag=b"A"):
    return "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + tag * 40).decode()


class BackendTest(unittest.TestCase):
    def setUp(self, env=None):
        self.s3, self.lam, self.sns = FakeS3(), FakeLambda(), FakeSNS()
        self.app = load("app", {**BASE_ENV, "NOTIFY_TOPIC_ARN": "arn:test", **(env or {})}, self.s3, self.lam, self.sns)

    def call(self, route, body=None, path=None):
        event = {"routeKey": route, "body": json.dumps(body) if body is not None else None, "pathParameters": path}
        r = self.app.handler(event, None)
        return r["statusCode"], json.loads(r["body"])

    def keys(self, prefix):
        return sorted(k for k in self.s3.store if k.startswith(prefix))

    def test_status_open(self):
        code, body = self.call("GET /api/status")
        self.assertEqual((code, body["state"]), (200, "open"))

    def test_submit_saves_png_and_metadata(self):
        code, body = self.call("POST /api/submit", {"image": png(), "title": "T" * 99, "nickname": "n", "message": "m"})
        self.assertEqual((code, body["ok"]), (200, True))
        meta = json.loads(self.s3.store[[k for k in self.keys("drawings/") if k.endswith(".json")][0]])
        self.assertEqual((len(meta["title"]), meta["nickname"], meta["has_3d_model"]), (self.app.MAX_TITLE, "n", False))
        self.assertEqual(len(self.keys("drawings/")), 2)       # PNG と JSON
        self.assertEqual(len(self.sns.sent), 1)                 # 通知

    def test_submit_rejected_outside_period(self):
        self.setUp({"OPEN_UNTIL": "2020-01-02T00:00:00+09:00"})
        self.assertEqual(self.call("POST /api/submit", {"image": png()})[0], 403)
        self.assertEqual(self.call("GET /api/status")[1]["state"], "closed")
        self.assertEqual(self.keys("drawings/"), [])

    def test_honeypot_is_silently_dropped(self):
        self.assertEqual(self.call("POST /api/submit", {"image": png(), "website": "x"}), (200, {"ok": True}))
        self.assertEqual(self.keys("drawings/"), [])

    def test_invalid_images(self):
        self.assertEqual(self.call("POST /api/submit", {"image": "x"})[0], 400)
        self.assertEqual(self.call("POST /api/submit", {"image": "data:image/png;base64,AAAA"})[0], 400)   # PNGではない
        big = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * (self.app.MAX_PNG_BYTES + 1)).decode()
        self.assertEqual(self.call("POST /api/submit", {"image": big})[0], 413)

    def test_preview_job_and_daily_limit(self):
        code, body = self.call("POST /api/preview", {"image": png(), "input_image": png(b"C")})
        self.assertEqual(code, 200)
        token = body["token"]
        self.assertEqual(self.keys("previews/"), [f"previews/{token}.input.png", f"previews/{token}.png"])
        self.assertEqual(len(self.lam.calls), 1)
        self.assertEqual(self.call("POST /api/preview", {"image": png()})[0], 200)
        self.assertEqual(self.call("POST /api/preview", {"image": png()})[0], 429)   # 1日の上限(2回)

    def test_preview_disabled_without_key(self):
        self.setUp({"MODELS_ENABLED": "0"})
        self.assertEqual(self.call("POST /api/preview", {"image": png()})[0], 503)

    def test_model_state_and_url(self):
        token = "a" * 32
        self.assertEqual(self.call("GET /api/model/{token}", path={"token": "zz"})[0], 404)
        self.assertEqual(self.call("GET /api/model/{token}", path={"token": token})[0], 404)
        self.s3.store[f"jobs/{token}.json"] = json.dumps({"state": "running", "progress": 40}).encode()
        self.assertEqual(self.call("GET /api/model/{token}", path={"token": token})[1], {"state": "running", "progress": 40})
        self.s3.store[f"jobs/{token}.json"] = json.dumps({"state": "done", "model_key": "previews/x.glb"}).encode()
        state = self.call("GET /api/model/{token}", path={"token": token})[1]
        self.assertEqual(state["state"], "done")
        self.assertTrue(state["url"].endswith("previews/x.glb"))

    def test_3d_attached_only_when_drawing_unchanged(self):
        token = self.call("POST /api/preview", {"image": png("A".encode())})[1]["token"]
        self.s3.store[f"jobs/{token}.json"] = json.dumps({"state": "done", "model_key": f"previews/{token}.glb"}).encode()
        self.s3.store[f"previews/{token}.glb"] = b"glb"
        self.call("POST /api/submit", {"image": png(b"B"), "preview_token": token})      # 違う絵
        self.assertEqual([k for k in self.keys("drawings/") if k.endswith(".glb")], [])
        self.call("POST /api/submit", {"image": png(b"A"), "preview_token": token})      # 同じ絵
        self.assertEqual(len([k for k in self.keys("drawings/") if k.endswith(".glb")]), 1)


if __name__ == "__main__":
    unittest.main()
