"""用一个只有场景和界面的项目，复查两局能否对应到同一笔修改。"""
import csv
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/redflag_mcp"))
import asset_changes
import creation_reviews
from playtest import append_event, begin, run_folder, write_json


class PlaytestReview(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve()
        assets = self.project / "assets"
        (assets / "playtests").mkdir(parents=True)
        (assets / "scenes").mkdir()
        self.scene = "assets/scenes/Room.redflag"
        self.hud = "assets/hud.yaml"
        (self.project / self.scene).write_text("Speed: 1\n", encoding="utf8")
        (self.project / self.hud).write_text("Value: 12\n", encoding="utf8")
        write_json(assets / "playtests/check.json", {"actor": "4", "checks": {"required_channels": ["image"]}})

        # 场景放在第二项，避免把界面文件的快照当作场景。
        change = asset_changes.propose(self.project, "调整移动和文字", [
            dict(asset=self.hud, field=["Value"], before=12, after=20),
            dict(asset=self.scene, field=["Speed"], before=1, after=2),
        ])
        before = self.record_run(False)
        asset_changes.apply(self.project, change["id"])
        after = self.record_run(True)
        self.request = dict(change=change["id"], baseline=before, session=after, profile="check.json")

    def record_run(self, with_picture):
        session = begin(self.project, self.scene, "走到门前", launch=False)["session"]
        folder = run_folder(self.project, session)
        append_event(folder / "frames.jsonl", dict(seq=1, seconds=0, frame_ms=16, events=[], inputs=[],
                                                   actors=[dict(id="4", name="操作员", position=[0, 0, 0])]))
        if with_picture:
            Image.new("L", (8, 8), 128).save(folder / "room.png")
            append_event(folder / "media.jsonl", dict(seq=1, image="room.png"))
        write_json(folder / "status.json", {"state": "stopped"})
        return session

    def publish(self, **edits):
        return creation_reviews.publish(self.project, "walk", {"playtest": {**self.request, **edits}})

    def loaded(self, session, name):
        folder = run_folder(self.project, session)
        digest = hashlib.sha256((self.project / name).read_bytes()).hexdigest()
        append_event(folder / "loaded-assets.jsonl", {"asset": name, "sha256": digest})
        return digest

    def resize_hud(self, change_scene=False, load_after=True):
        # 接着上一局，只把提示字号从 20 调到 26。两局应当使用同一个场景。
        before = self.request["session"]
        self.loaded(before, self.scene)
        old = self.loaded(before, self.hud)
        change = asset_changes.propose(self.project, "放大提示", [
            dict(asset=self.hud, field=["Value"], before=20, after=26),
        ])
        asset_changes.apply(self.project, change["id"])
        if change_scene:
            (self.project / self.scene).write_text("Speed: 3\n", encoding="utf8")

        after = self.record_run(True)
        self.loaded(after, self.scene)
        new = self.loaded(after, self.hud) if load_after else None
        self.request.update(change=change["id"], baseline=before, session=after)
        return old, new

    def test_hud_only(self):
        old, new = self.resize_hud()
        self.loaded(self.request["session"], self.hud)  # 同一版本再次加载
        with self.assertRaises(ValueError):
            self.publish(session=self.request["baseline"], baseline=self.request["session"])

        self.publish()
        record = creation_reviews.read(self.project, "walk")
        self.assertIn("加载", record["systems"][0]["change"])
        self.assertIn("操作员（4）", record["steps"][0]["expect"])
        folder = creation_reviews.directory(self.project, "walk")
        for key, expected in (("baseline", old), ("session", new)):
            receipt = json.loads((folder / f"{key}.json").read_bytes())
            self.assertEqual(receipt["loaded_assets"][self.hud], expected)

    def test_hud_not_loaded_after_change(self):
        self.resize_hud(load_after=False)
        with self.assertRaises(ValueError):
            self.publish()

    def test_hud_with_different_scene_versions(self):
        self.resize_hud(change_scene=True)
        with self.assertRaises(ValueError):
            self.publish()

    def test_scene_replaced_during_startup(self):
        self.resize_hud()
        after = run_folder(self.project, self.request["session"])
        metadata = json.loads((after / "session.json").read_bytes())
        metadata["scene_sha256"] = "0" * 64
        write_json(after / "session.json", metadata)
        with self.assertRaisesRegex(ValueError, "启动前"):
            self.publish()

    def test_hud_reloaded_with_different_contents(self):
        self.resize_hud()
        self.loaded(self.request["baseline"], self.hud)
        asset_changes.apply(self.project, self.request["change"], undo=True)
        self.loaded(self.request["baseline"], self.hud)
        asset_changes.apply(self.project, self.request["change"])
        with self.assertRaises(ValueError):
            self.publish()

    def test_keep_the_smallest_prompt(self):
        write_json(self.project / "assets/playtests/check.json",
                   {"actor": "4", "checks": {"hud_min_height_px": {"prompt": 4}}})
        folder = run_folder(self.project, self.request["session"])
        picture = Image.new("L", (8, 8), 128)
        picture.putpixel((3, 3), 255)
        picture.save(folder / "room.png")
        append_event(folder / "hud.jsonl", dict(seq=1, size=[8, 8], text=[["prompt", 1, 2, 6, 6]]))
        # 最后一张截图没有提示，审查仍应附上第一帧的文字。
        append_event(folder / "hud.jsonl", dict(seq=2, size=[8, 8], text=[]))
        Image.new("L", (8, 8), 220).save(folder / "later.png")
        append_event(folder / "media.jsonl", dict(seq=2, image="later.png"))
        self.publish()
        case = creation_reviews.directory(self.project, "walk")
        with Image.open(case / "session-hud-1-detail.png") as part:
            self.assertEqual(part.getextrema(), (128, 255))
        with Image.open(case / "session.png") as last:
            self.assertEqual(last.getextrema(), (220, 220))

    def test_scene_matches_but_hud_does_not(self):
        # 两局都读到了修改后的界面。场景快照匹配也不能证明界面改动生效。
        asset_changes.apply(self.project, self.request["change"], undo=True)
        self.loaded(self.request["baseline"], self.scene)
        asset_changes.apply(self.project, self.request["change"])
        self.loaded(self.request["session"], self.scene)
        for key in ("baseline", "session"):
            self.loaded(self.request[key], self.hud)
        with self.assertRaises(ValueError):
            self.publish()

    def test_wrong_scene_or_missing_last_frame(self):
        run = run_folder(self.project, self.request["session"])
        for status in ({"scene": "assets/scenes/Other.redflag"}, {"seq": 2}):
            with self.subTest(status=status):
                write_json(run / "status.json", {"state": "stopped", **status})
                with self.assertRaises(ValueError):
                    self.publish()
        self.assertEqual(creation_reviews.cases(self.project), [])

    def test_route_evidence(self):
        route = dict(actor="8", start_xz=[.5, 0], end_xz=[1.5, 0], half_width_m=.2,
                     max_step_m=1.1, speed_mps=1, tolerance_mps=.05)
        write_json(self.project / "assets/playtests/check.json", {"actor": "4", "checks": {"route": route}})
        for key in ("baseline", "session"):
            folder = run_folder(self.project, self.request[key])
            for seq in range(2, 7):
                actor = dict(id="8", name="访客", position=[seq - 2, 0, 0])
                append_event(folder / "frames.jsonl", dict(seq=seq, seconds=seq, game_seconds=seq, frame_ms=16,
                                                           actors=[actor], events=[], inputs=[]))
        # 只有修改后的第 3 帧拍到这段路。第 1 帧和第 6 帧都不能代替它。
        for seq in (3, 6):
            name = f"{seq}.png"
            Image.new("L", (8, 8), seq).save(folder / name)
            append_event(folder / "media.jsonl", dict(seq=seq, image=name))
        append_event(folder / "media.jsonl", dict(seq=5, kind="audio", event="failed"))
        self.publish()
        record = creation_reviews.read(self.project, "walk")
        self.assertIn("访客（8）", record["steps"][1]["expect"])
        self.assertIn("语音请求失败", record["steps"][1]["expect"])
        saved = creation_reviews.directory(self.project, "walk")
        self.assertFalse((saved / "baseline.png").exists())
        self.assertEqual((saved / "session.png").read_bytes(), (folder / "3.png").read_bytes())
        with (saved / "session.csv").open(encoding="utf8") as file:
            self.assertEqual([(row["seq"], row["id"]) for row in csv.DictReader(file)],
                             [("2", "8"), ("3", "8"), ("4", "8")])

    def test_publish_and_undo(self):
        first = self.publish()
        self.assertEqual(first, self.publish())
        self.assertEqual(first["evidence"], 3)
        record = creation_reviews.read(self.project, "walk")
        folder = creation_reviews.directory(self.project, "walk")
        for key, verdict in (("baseline", "findings"), ("session", "met_checks")):
            receipt = json.loads((folder / f"{key}.json").read_bytes())
            self.assertEqual(receipt["assessment"]["session"], self.request[key])
            self.assertEqual(receipt["assessment"]["verdict"], verdict)

        # 作者给同一局补充了反馈，旧案例应可继续回看。
        current = run_folder(self.project, self.request["session"])
        append_event(current / "feedback.jsonl", {"seq": 1, "text": "门太窄"})
        with self.assertRaisesRegex(ValueError, "已有其他内容"):
            self.publish()
        asset_changes.apply(self.project, self.request["change"], undo=True)
        self.assertEqual(creation_reviews.read(self.project, "walk"), record)
        with self.assertRaisesRegex(ValueError, "已应用"):
            self.publish()

    def test_reject_unrelated_or_running_sessions(self):
        with self.assertRaisesRegex(ValueError, "先后顺序"):
            self.publish(session=self.request["baseline"], baseline=self.request["session"])
        with self.assertRaisesRegex(ValueError, "不同的试玩"):
            self.publish(session=self.request["baseline"])
        run = run_folder(self.project, self.request["session"])
        write_json(run / "status.json", {"state": "running"})
        with self.assertRaisesRegex(ValueError, "仍在记录"):
            self.publish()
        self.assertEqual(creation_reviews.cases(self.project), [])


if __name__ == "__main__":
    unittest.main()
