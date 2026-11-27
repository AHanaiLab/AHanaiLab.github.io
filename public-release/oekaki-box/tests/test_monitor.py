import datetime as dt
import io
import json
import unittest
import urllib.error

from helpers import BASE_ENV, FakeS3, FakeSNS, load


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.s3, self.sns = FakeS3(), FakeSNS()
        self.m = load("monitor", {**BASE_ENV, "NOTIFY_TOPIC_ARN": "arn:test", "API_URL": "https://example.invalid/api/status", "MIN_CREDITS": "500"}, self.s3, None, self.sns)
        self.mode = {"tripo": "ok", "api": "ok"}
        self.m._get = self.fake_get

    def fake_get(self, url, headers=None):
        if "balance" in url:
            if self.mode["tripo"] == "ok":
                return 200, json.dumps({"code": 0, "data": {"balance": 5000}}).encode()
            if self.mode["tripo"] == "low":
                return 200, json.dumps({"code": 0, "data": {"balance": 100}}).encode()
            raise urllib.error.HTTPError(url, 401, "x", {}, io.BytesIO(b""))
        if self.mode["api"] == "500":
            raise urllib.error.HTTPError(url, 500, "x", {}, io.BytesIO(b""))
        return 200, b"{}"

    def run_once(self):
        before = len(self.sns.sent)
        return self.m.handler()["problems"], len(self.sns.sent) - before

    def test_healthy_sends_nothing(self):
        self.assertEqual(self.run_once(), ([], 0))

    def test_invalid_key_alerts_once_then_stays_quiet(self):
        self.mode["tripo"] = "401"
        self.assertEqual(self.run_once()[1], 1)
        self.assertEqual(self.run_once()[1], 0)             # 連発しない

    def test_repeats_after_six_hours(self):
        self.mode["tripo"] = "401"
        self.run_once()
        state = json.loads(self.s3.store[self.m.STATE_KEY]); state["at"] = 0
        self.s3.store[self.m.STATE_KEY] = json.dumps(state).encode()
        self.assertEqual(self.run_once()[1], 1)

    def test_low_credits_and_api_errors(self):
        self.mode["tripo"] = "low"
        self.assertIn("クレジット", self.run_once()[0][0])
        self.mode.update(tripo="ok", api="500")
        self.assertIn("API", self.run_once()[0][0])

    def test_recovery_notice(self):
        self.mode["tripo"] = "401"; self.run_once()
        self.mode["tripo"] = "ok"
        self.assertEqual(self.run_once(), ([], 1))
        self.assertNotIn(self.m.STATE_KEY, self.s3.store)

    def test_stops_after_the_event(self):
        self.m.OPEN_UNTIL = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)
        self.mode["tripo"] = "401"
        self.assertIn("skipped", self.m.handler())


if __name__ == "__main__":
    unittest.main()
