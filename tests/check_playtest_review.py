"""用一个只有场景和界面的项目，复查两局能否对应到同一笔修改。"""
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
        (self.project / self.scene).write_text("Speed: 1\n", encoding="utf8")
        (assets / "hud.yaml").write_text("Value: 12\n", encoding="utf8")
        write_json(assets / "playtests/check.json", {"actor": "4", "checks": {"required_channels": ["image"]}})

        # 场景放在第二项，避免把界面文件的快照当作场景。
        change = asset_changes.propose(self.project, "调整移动和文字", [
            dict(asset="assets/hud.yaml", field=["Value"], before=12, after=20),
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
                                                   actors=[dict(id="4", position=[0, 0, 0])]))
        if with_picture:
            Image.new("L", (8, 8), 128).save(folder / "room.png")
            append_event(folder / "media.jsonl", dict(seq=1, image="room.png"))
        write_json(folder / "status.json", {"state": "stopped"})
        return session

    def publish(self, **edits):
        return creation_reviews.publish(self.project, "walk", {"playtest": {**self.request, **edits}})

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
