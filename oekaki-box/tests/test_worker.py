import contextlib
import io
import json
import unittest

from helpers import BASE_ENV, FakeS3, load


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        self.w = load("worker", BASE_ENV, self.s3)
        self.w.POLL_SECONDS = 0
        self.token = "b" * 32
        self.s3.store[f"previews/{self.token}.png"] = b"\x89PNG-original"
        self.writes = []
        orig = self.w._write_job
        self.w._write_job = lambda token, **f: (self.writes.append(f), orig(token, **f))

    def run_job(self, tripo_wait):
        self.w.tripo_upload = lambda png: (setattr(self, "uploaded", png), "ft")[1]
        self.w.tripo_create_task = lambda ft: "task"
        self.w.tripo_wait = tripo_wait
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.w.handler({"token": self.token, "png_key": f"previews/{self.token}.png"}, None)
        return out.getvalue()

    def test_success_writes_glb_progress_and_metric(self):
        log = self.run_job(lambda tid, cb=None: (cb(10), cb(60), b"GLB")[2])
        self.assertEqual(self.s3.store[f"previews/{self.token}.glb"], b"GLB")
        self.assertEqual([w.get("progress") for w in self.writes if w["state"] == "running"], [None, 10, 60])
        self.assertEqual(self.writes[-1]["state"], "done")
        self.assertIn('"ModelSucceeded": 1', log)

    def test_failure_is_recorded_and_metric_emitted(self):
        def boom(tid, cb=None):
            raise RuntimeError("tripo task failed")
        log = self.run_job(boom)
        self.assertEqual(self.writes[-1], {"state": "failed"})
        self.assertIn("model generation failed", log)
        self.assertIn('"ModelFailed": 1', log)           # アラームの元になる指標

    def test_cropped_input_is_preferred(self):
        self.s3.store[f"previews/{self.token}.input.png"] = b"\x89PNG-cropped"
        self.run_job(lambda tid, cb=None: b"GLB")
        self.assertEqual(self.uploaded, b"\x89PNG-cropped")

    def test_original_used_without_cropped(self):
        self.run_job(lambda tid, cb=None: b"GLB")
        self.assertEqual(self.uploaded, b"\x89PNG-original")

    def test_param_overrides(self):
        w = load("worker", {**BASE_ENV, "TRIPO_GEN_PARAMS": "face_limit=5000,enable_image_autofix=false,orientation=align_image"}, self.s3)
        self.assertEqual((w.GEN_PARAMS["face_limit"], w.GEN_PARAMS["enable_image_autofix"], w.GEN_PARAMS["orientation"]), (5000, False, "align_image"))

    def test_default_is_light(self):
        self.assertLessEqual(self.w.GEN_PARAMS["face_limit"], 10000)


if __name__ == "__main__":
    unittest.main()
