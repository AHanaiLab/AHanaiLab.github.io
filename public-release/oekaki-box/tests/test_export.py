import argparse
import csv
import io
import json
import os
import struct
import tempfile
import unittest

try:
    from PIL import Image, ImageDraw
except ImportError:      # Pillow が無い環境では、このテストを飛ばす
    Image = None

import helpers  # noqa: F401  (パスの設定)


def make_glb(path):
    """四角形(三角形2つ)と色の画像だけの、小さな GLB。Tripo の出力と同じ形(1メッシュ・1マテリアル)"""
    pos = [(2, -1, 5), (4, -1, 5), (4, 3, 5), (2, 3, 5)]
    uv = [(0, 1), (1, 1), (1, 0), (0, 0)]
    nor = [(0, 0, 1)] * 4
    idx = [0, 1, 2, 0, 2, 3]
    blob, views, accs = b"", [], []

    def add(data, fmt, ctype, typ, target):
        nonlocal blob
        raw = b"".join(struct.pack("<" + fmt * len(r), *r) if isinstance(r, tuple) else struct.pack("<" + fmt, r) for r in data)
        blob += b"\0" * (-len(blob) % 4)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(raw), "target": target})
        blob += raw
        accs.append({"bufferView": len(views) - 1, "componentType": ctype, "count": len(data), "type": typ})
        return len(accs) - 1

    ap, au, an = add(pos, "f", 5126, "VEC3", 34962), add(uv, "f", 5126, "VEC2", 34962), add(nor, "f", 5126, "VEC3", 34962)
    ai = add(idx, "H", 5123, "SCALAR", 34963)
    img = Image.new("RGB", (64, 64), (255, 120, 0))
    ImageDraw.Draw(img).rectangle((0, 0, 31, 31), fill=(0, 100, 255))
    buf = io.BytesIO(); img.save(buf, "PNG"); raw = buf.getvalue()
    blob += b"\0" * (-len(blob) % 4)
    views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(raw)}); blob += raw
    js = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
          "meshes": [{"primitives": [{"attributes": {"POSITION": ap, "TEXCOORD_0": au, "NORMAL": an}, "indices": ai, "material": 0}]}],
          "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}], "textures": [{"source": 0}],
          "images": [{"bufferView": len(views) - 1, "mimeType": "image/png"}], "bufferViews": views, "accessors": accs,
          "buffers": [{"byteLength": len(blob)}]}
    j = json.dumps(js).encode(); j += b" " * (-len(j) % 4); blob += b"\0" * (-len(blob) % 4)
    total = 12 + 8 + len(j) + 8 + len(blob)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(j), b"JSON") + j + struct.pack("<I4s", len(blob), b"BIN\0") + blob)


@unittest.skipIf(Image is None, "Pillow がありません")
class ExportTest(unittest.TestCase):
    def setUp(self):
        import export_for_unity
        self.x = export_for_unity
        self.tmp = tempfile.TemporaryDirectory()
        self.src, self.out = os.path.join(self.tmp.name, "src"), os.path.join(self.tmp.name, "out")
        os.makedirs(self.src)
        for i, (title, glb) in enumerate([("たいとる", True), ("", False), ("c", True)]):
            sid = f"2026010{i}T000000Z-{i:08d}"
            Image.new("RGB", (900, 700), (255, 255, 255)).save(os.path.join(self.src, sid + ".png"))
            with open(os.path.join(self.src, sid + ".json"), "w", encoding="utf-8") as f:
                json.dump({"id": sid, "submitted_at": f"2026-01-0{i}T00:00:00+00:00", "title": title, "nickname": "n", "message": "こんにちは"}, f, ensure_ascii=False)
            if glb:
                make_glb(os.path.join(self.src, sid + ".glb"))
        self.args = argparse.Namespace(src=self.src, out=self.out, font=None, max_size=1024, frames=3, pedestals=1, model_tex_size=1024, warn_tris=15000)

    def tearDown(self):
        self.tmp.cleanup()

    def test_glb_to_obj_normalizes_size_and_flips_v(self):
        glb = os.path.join(self.src, "2026010-00000000.glb"); make_glb(glb)
        obj, tex = os.path.join(self.tmp.name, "m.obj"), os.path.join(self.tmp.name, "m.jpg")
        self.assertEqual(self.x.glb_to_obj(glb, obj, tex, 1.0, 1024), 2)
        lines = open(obj).read().splitlines()
        v = [tuple(map(float, l.split()[1:])) for l in lines if l.startswith("v ")]
        self.assertEqual((min(p[1] for p in v), max(p[1] for p in v)), (0.0, 1.0))       # 足元が0、高さ1
        self.assertAlmostEqual((min(p[0] for p in v) + max(p[0] for p in v)) / 2, 0.0)   # 中心がそろう
        self.assertIn("vt 0.000000 0.000000", lines)                                     # v が上下反転している
        with Image.open(tex) as im:
            self.assertEqual(im.size, (64, 64))

    def test_capacity_check(self):
        self.x.cmd_curate(self.args)
        with self.assertRaises(SystemExit):          # 3D が2体 > 台座1つ
            self.x.cmd_build(self.args)

    def test_curate_keeps_edits_and_build_outputs(self):
        self.x.cmd_curate(self.args)
        path = os.path.join(self.out, "curation.csv")
        with open(path, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        rows[2]["展示方法"] = "額縁"; rows[1]["額縁の番号"] = "3"; rows[0]["コメント"] = "直した"
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
        self.x.cmd_curate(self.args)                 # もう一度実行しても、直した内容は消えない
        with open(path, encoding="utf-8-sig") as f:
            self.assertIn("直した", f.read())
        self.x.cmd_build(self.args)
        with open(os.path.join(self.out, "works.json"), encoding="utf-8") as f:
            works = json.load(f)["works"]
        self.assertEqual({w["id"][-1]: (w["frame_slot"], w["pedestal_slot"]) for w in works}, {"0": (1, 1), "1": (3, 0), "2": (2, 0)})
        self.assertTrue(os.path.exists(os.path.join(self.out, "Works", works[0]["id"], "model.obj")))
        self.assertEqual(works[1]["title"], "無題")

    def test_slot_conflict_is_reported(self):
        self.x.cmd_curate(self.args)
        path = os.path.join(self.out, "curation.csv")
        with open(path, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        rows[2]["展示方法"] = "額縁"; rows[0]["額縁の番号"] = rows[1]["額縁の番号"] = "2"
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
        with self.assertRaises(SystemExit):
            self.x.cmd_build(self.args)


if __name__ == "__main__":
    unittest.main()
