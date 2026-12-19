"""用独立项目的逐帧输入检查 Forge 单局回看，不启动游戏。"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/redflag_mcp"))
import creation_reviews
from playtest import append_event, begin, run_folder, write_json
from playtest_agent import explore, input_frames


class ProbeReview(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve()
        scene = self.project / "assets/scenes/Room.redflag"
        scene.parent.mkdir(parents=True)
        scene.write_text("Room", encoding="utf8")
        profiles = self.project / "assets/playtests"
        profiles.mkdir()
        write_json(profiles / "check.json", dict(actor="4", actions={"walk": {"key": "W"}, "turn": {"key": "D"}}))

        session = begin(self.project, scene, "私有试玩意图", launch=False)["session"]
        self.request = dict(session=session, profile="check.json")
        self.run = run_folder(self.project, session)
        self.saved = creation_reviews.directory(self.project, "walk")
        write_json(self.run / "status.json", {"state": "stopped"})
        self.frame(1)

    def frame(self, seq, key="", x=0):
        inputs = [dict(id=seq, op="tap", owner="agent", key=key)] if key else []
        actor = dict(id="4", name="访客", position=[x, 0, 0], ready=bool(x))
        events = [dict(kind="valve_open", entity="4", text="已打开")] if x else []
        append_event(self.run / "frames.jsonl", dict(seq=seq, seconds=seq / 60, frame_ms=16,
                                                    actors=[actor], inputs=inputs, events=events))

    def picture(self, seq, end):
        path = self.run / f"{seq}.png"
        Image.new("L", (8, 8), seq).save(path)
        append_event(self.run / "media.jsonl", dict(seq=seq, seq_end=end, image=path.name))

    def publish(self, **edits):
        creation_reviews.publish(self.project, "walk", {"playtest": {**self.request, **edits}})
        return creation_reviews.read(self.project, "walk")

    def test_alternative_and_pictures(self):
        self.frame(2, "W")
        self.frame(3, "W")
        self.frame(4, "D", .5)
        self.frame(5, x=.5)
        self.picture(1, 1)
        self.picture(2, 3)
        self.picture(5, 5)
        append_event(self.run / "feedback.jsonl", dict(seq=2, text="私有批注"))

        record = self.publish()
        step = record["steps"][0]
        self.assertIn("点按 W", step["action"])
        for text in ("改按 D", "0.5 米", "属性有变化", "valve_open"):
            self.assertIn(text, step["expect"])
        self.assertIn("第 2 至 3 帧", record["evidence"][1]["label"])
        self.assertIn("第 5 至 5 帧", record["evidence"][2]["label"])
        for name, seq in (("start", 2), ("end", 5)):
            self.assertEqual((self.saved / f"{name}.png").read_bytes(), (self.run / f"{seq}.png").read_bytes())

        receipt = json.loads((self.saved / "session.json").read_bytes())
        self.assertEqual(receipt["assessment"]["probes"][0]["alternative"]["input"], 4)
        saved = json.dumps([record, receipt], ensure_ascii=False)
        self.assertNotIn("私有", saved)
        self.assertNotIn(self.project.name, saved)
        self.assertEqual(self.publish(), record)

    def test_one_picture_no_alternative(self):
        self.frame(2, "W")
        self.frame(3, "W")
        self.picture(2, 3)
        record = self.publish()
        self.assertIn("没有换键", record["steps"][0]["expect"])
        self.assertEqual(len(record["evidence"]), 2)

    def test_no_repeat_or_image(self):
        record = self.publish()
        self.assertIn("没有找到", record["steps"][0]["expect"])
        self.assertEqual([item["file"] for item in record["evidence"]], ["session.json"])

    def test_return_after_arrival(self):
        path = self.project / "assets/playtests/check.json"
        profile = json.loads(path.read_bytes())
        profile["checks"] = dict(movement=dict(walk=dict(min_m=.15, until_event="valve_open")))
        write_json(path, profile)

        # 第三帧仍在原地。第五帧已经离开，再按 W 没能前进。
        self.frame(2, "W", 1)
        self.frame(3, "W", 1)
        self.frame(4, "D", 0)
        self.frame(5, "W", 0)
        self.frame(6, "D", 1)
        self.picture(3, 3)
        self.picture(5, 5)
        self.picture(6, 6)
        record = self.publish()
        self.assertIn("0.15 米", record["systems"][0]["change"])
        self.assertIn("W", record["steps"][0]["action"])
        self.assertEqual([item["file"] for item in record["evidence"]], ["session.json", "repeat.png", "move.png"])
        self.assertEqual((self.saved / "move.png").read_bytes(), (self.run / "5.png").read_bytes())
        result = json.loads((self.saved / "session.json").read_bytes())["assessment"]
        self.assertEqual(result["measured_moves_m"], [1, 0, 0])
        self.assertEqual(result["redundant_inputs"], [{"action": "walk", "from": 2, "to": 3}])
        self.assertEqual(result["findings"][0]["end"], 5)

    def test_script_read_error_stops_revision(self):
        from playtest_metrics import assess
        from playtest_workflow import stop_reason

        event = dict(kind="script_asset_error", entity="", text="Asset resolves outside assets: private.json")
        append_event(self.run / "frames.jsonl", dict(seq=2, seconds=.2, frame_ms=16,
                                                     actors=[], inputs=[], events=[event]))
        result = assess(self.run, {"actor": "4"})
        self.assertEqual(result["verdict"], "observed")
        self.assertEqual(result["asset_errors"], [dict(seq=2, message=event["text"])])
        self.assertEqual(stop_reason(result), "script_asset_error")
        self.assertIn("第 2 帧", self.publish()["systems"][0]["change"])
        self.assertNotIn("private.json", (self.saved / "session.json").read_text(encoding="utf8"))

    def test_partial_position_record(self):
        path = self.project / "assets/playtests/check.json"
        profile = json.loads(path.read_bytes())
        write_json(path, dict(profile, checks=dict(movement=dict(walk=.15))))
        for seq, op in ((2, "hold"), (3, None), (4, "release")):
            inputs = [dict(id=seq, op=op, key="W", owner="agent")] if op else []
            actors = [dict(id="4", position=[seq, 0, 0])] if op else []
            append_event(self.run / "frames.jsonl", dict(seq=seq, seconds=seq/60, frame_ms=16,
                         inputs=inputs, actors=actors, events=[]))
        record = self.publish()
        self.assertIn("位置记录不完整", record["title"])
        self.assertIn("第 1 至 4 帧", record["steps"][0]["expect"])

    def test_rejected_command(self):
        write_json(self.run / "receipts/000009.json", dict(id=9, seq=1, ok=False, generation=2,
                   reason="stale_generation", detail="private-command-detail"))
        record = self.publish()
        self.assertIn("拒绝", record["title"])
        self.assertIn("编号 9", record["steps"][0]["expect"])
        saved = (self.saved / "session.json").read_text("utf8")
        self.assertNotIn("private-command-detail", saved)
        result = json.loads(saved)["assessment"]
        self.assertEqual(result["verdict"], "findings")
        self.assertEqual(result["rejected_inputs"][0]["reason"], "stale_generation")

    def test_release_receipt_precedes_frame(self):
        # 现场复现时，松键回执已是第 443 帧，逐帧记录只写到第 442 帧。
        write_json(self.run / "receipts/000006.json", dict(id=6, seq=443, ok=True))
        self.frame(442)
        before, last = input_frames(self.run, {"id": 6}, lambda: False)
        self.assertIsNone(before)
        self.assertEqual(last["seq"], 442)

        def advance(_):
            self.frame(443)
            self.frame(444)

        with patch("playtest_agent.time.sleep", side_effect=advance):
            before, end = input_frames(self.run, {"id": 6}, lambda: True)
        self.assertEqual((before["seq"], end["seq"]), (442, 443))

    def test_new_observation_while_model_thinks(self):
        write_json(self.run / "status.json", {"state": "running"})
        controls = dict(walk=dict(key="W", seconds=.1, description="向前"),
                        turn=dict(key="D", seconds=.1, description="向右"))
        write_json(self.project / "assets/playtests/check.json", dict(actor="4", actions=controls))
        self.frame(2, "W")
        self.frame(3, "W")
        self.picture(1, 1)
        offered = []

        def answer(endpoint, request, active):
            # 最后一张实拍还在按键之前。宁可只给状态，也不能把旧图当作操作结果。
            self.assertNotIn("images", request)
            offered.append([item["id"] for item in request["candidates"]])
            if len(offered) == 1:
                self.frame(4, x=.5)
                return "turn"
            return None

        with patch("playtest_agent.ask_model", side_effect=answer):
            result = explore(self.project, self.run, "check.json", 1)
        self.assertEqual(offered, [["turn"], ["walk", "turn"]])
        self.assertFalse(result["steps"])
        self.assertFalse(any((self.run / "commands").iterdir()))

    def test_invalid_requests_and_incomplete_frames(self):
        for request in (dict(change="x"), dict(baseline="x"), dict(attempt=1), dict(profile="")):
            with self.assertRaises(ValueError):
                self.publish(**request)
        write_json(self.run / "status.json", {"state": "running"})
        with self.assertRaisesRegex(ValueError, "仍在记录"):
            self.publish()
        write_json(self.run / "status.json", {"state": "stopped", "seq": 3})
        with self.assertRaisesRegex(ValueError, "最后一帧"):
            self.publish()
        self.frame(3, "W")
        with self.assertRaisesRegex(ValueError, "不连续"):
            self.publish()
        self.assertFalse(self.saved.exists())


if __name__ == "__main__":
    unittest.main()
