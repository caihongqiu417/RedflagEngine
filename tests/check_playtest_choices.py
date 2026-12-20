"""用临时会话核对模型收到的图片、按键回执与 Forge 发布的操作对照。"""
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/redflag_mcp"))
import creation_reviews
from playtest import append_event, begin, read_json, run_folder, write_json
from playtest_agent import explore


class ChoiceReview(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve()
        scene = self.project / "assets/scenes/Room.redflag"
        scene.parent.mkdir(parents=True)
        scene.write_text("Room", encoding="utf8")
        profile = self.project / "assets/playtests/room.json"
        profile.parent.mkdir()
        actions = dict(walk=dict(key="W", seconds=.01, description="前进"),
                       turn=dict(key="D", seconds=.01, description="右转"))
        write_json(profile, dict(actor="4", actions=actions))

        self.session = begin(self.project, scene, "私有试玩意图", launch=False)
        self.run = run_folder(self.project, self.session["session"])
        self.saved = creation_reviews.directory(self.project, "room")
        write_json(self.run / "status.json", {"state": "stopped"})
        for seq in range(1, 5):
            self.frame(seq)
        self.frame(5, dict(id=1, op="hold", key="W", owner="agent"))
        self.frame(6, dict(id=2, op="release", key="W", owner="agent"))

    def frame(self, seq, command=None, owner="agent"):
        # 角色走了半米又返回，松键时的坐标看不出这一步。
        actor = dict(id="4", position=[.5 if seq == 5 else 0, 0, 0])
        events = [dict(kind="footstep", entity="4", text="私有事件内容")] if seq == 5 else []
        append_event(self.run / "frames.jsonl", dict(seq=seq, seconds=seq / 60, frame_ms=16,
                     owner=owner, generation=1 if owner == "agent" else 2, actors=[actor],
                     inputs=[command] if command else [], events=events))

    def picture(self, first, last):
        path = self.run / f"{first}.jpg"
        Image.new("L", (8, 8), first * 20).save(path)
        append_event(self.run / "media.jsonl", dict(seq=first, seq_end=last, image=path.name))
        return path.read_bytes()

    def decision(self, photo=None, legacy=False, **edits):
        seq = 1 if photo else None
        request = dict(seq=2, image_seq=seq, choice="walk", allowed=["walk", "turn"],
                       prompt="私有提问", observations=[dict(id="意见", description="私有批注")])
        if not legacy:
            request.update(input=1, actor="4", generation=1, key="W",
                           image_sha256=hashlib.sha256(photo).hexdigest() if photo else None)
        append_event(self.run / "model-inputs.jsonl", {**request, **edits})
        append_event(self.run / "decisions.jsonl", {"input": 1, "actor": "4", "generation": 1,
                     "from": 4, "to": 6, "choice": "walk", "image_seq": seq})

    def publish(self):
        request = dict(session=self.run.name, profile="room.json")
        creation_reviews.publish(self.project, "room", {"playtest": request})
        return creation_reviews.read(self.project, "room")

    def play_step(self, takeover=False):
        write_json(self.run / "status.json", {"state": "running"})
        write_json(self.run / "next-command.json", 3)
        self.picture(6, 6)
        ticks = iter(range(7, 11))

        # 让每次等待推进一帧。真实写入按键回执，最后一张截图要等松键后的下一帧。
        def advance(seconds):
            seq = next(ticks)
            if seq in (7, 9):
                number = 3 if seq == 7 else 4
                name = f"{number:06}.json"
                command = read_json(self.run / "commands" / name)
                self.assertEqual(command["op"], "hold" if seq == 7 else "release")
                self.frame(seq, dict(command, owner="agent"))
                write_json(self.run / "receipts" / name, dict(id=number, seq=seq, ok=True))
            elif seq == 10 and takeover:
                write_json(self.run / "handoff.json", dict(owner="human", generation=2))
                self.frame(seq, owner="human")
            else:
                self.frame(seq)
            if seq == 9:
                self.picture(8, 9)
            if seq == 10 and not takeover:
                self.picture(10, 10)

        with patch("playtest_agent.time.sleep", side_effect=advance), \
             patch("playtest_agent.ask_model", return_value="walk") as model:
            result = explore(self.project, self.run, "room.json", 2 if takeover else 1, see=True)
        model.assert_called_once()
        self.assertEqual(result["control"]["owner"], "human" if takeover else "agent")
        self.assertEqual([step["input"] for step in result["steps"]], [3])
        write_json(self.run / "status.json", {"state": "stopped"})
        self.publish()
        return creation_reviews.read(self.project, "room", 3)

    def test_wait_for_last_picture(self):
        choice = self.play_step()
        self.assertEqual((choice["seen"]["seq"], choice["release"], choice["result"]["seq"]), (6, 9, 10))
        self.assertEqual(choice["retries"], 0)
        self.assertGreaterEqual(choice["wait_ms"], 0)

    def test_takeover_while_waiting_for_picture(self):
        choice = self.play_step(takeover=True)
        self.assertNotIn("result", choice)
        self.assertFalse((self.run / "commands/000005.json").exists())

    def test_published_text_regions(self):
        # 第 6 帧模型看见提示。按键后提示消失，不能把旧位置复制到结果图。
        append_event(self.run / "hud.jsonl", dict(seq=4, size=[16, 16], text=[["hint", 4, 6, 12, 10]]))
        append_event(self.run / "hud.jsonl", dict(seq=8, size=[16, 16], text=[]))
        choice = self.play_step()
        self.assertEqual(choice["seen"]["hud_text"], {"hint": [1, 2, 6, 4]})
        self.assertEqual(choice["seen"]["hud_seq"], 4)
        self.assertNotIn("hud_text", choice["result"])

    def test_choice_and_original_images(self):
        seen = self.picture(1, 2)
        self.picture(3, 4)  # 更近，但模型没有收到这张图。
        self.picture(5, 6)
        self.frame(7)
        self.frame(8)
        result = self.picture(7, 8)
        self.decision(seen)
        record = self.publish()
        choice = creation_reviews.read(self.project, "room", 1)
        self.assertEqual(choice["session"], self.run.name)
        self.assertEqual(choice["scene_sha256"], self.session["scene_sha256"])
        self.assertEqual((choice["key"], choice["choice"], choice["allowed"]), ("W", "walk", ["walk", "turn"]))
        self.assertEqual((choice["state_seq"], choice["press"], choice["release"]), (2, 5, 6))
        self.assertEqual((choice["peak_m"], choice["events"]), (.5, ["footstep"]))
        for name, data, frames in (("seen", seen, (1, 2)), ("result", result, (7, 8))):
            shot = choice[name]
            self.assertEqual((shot["seq"], shot["seq_end"]), frames)
            self.assertEqual((self.saved / shot["file"]).read_bytes(), data)
        for path in self.saved.glob("*.json"):
            self.assertNotIn("私有", json.dumps(json.loads(path.read_bytes()), ensure_ascii=False))
        self.assertEqual(record, self.publish())

        (self.saved / choice["seen"]["file"]).write_bytes(result)
        with self.assertRaisesRegex(ValueError, "证据已变动"):
            creation_reviews.read(self.project, "room", 1)

    def test_choice_replaced_after_manifest_check(self):
        self.decision()
        self.publish()
        inspect = creation_reviews.inspect_review

        def replace(folder, record, seal):
            checked = inspect(folder, record, seal)
            path = folder / "choices.json"
            actions = read_json(path)
            actions["choices"][0]["key"] = "S"
            write_json(path, actions)
            return checked

        with patch.object(creation_reviews, "inspect_review", replace):
            with self.assertRaisesRegex(ValueError, "证据已变动：choices.json"):
                creation_reviews.read(self.project, "room", 1)

    def test_next_key_during_capture(self):
        self.decision()
        self.frame(7)
        self.frame(8, dict(id=3, op="tap", key="D", owner="agent"))
        self.picture(7, 8)
        self.publish()
        self.assertNotIn("result", creation_reviews.read(self.project, "room", 1))

    def test_human_takeover_without_input(self):
        self.decision()
        self.frame(7, owner="human")
        self.picture(7, 7)
        self.publish()
        self.assertNotIn("result", creation_reviews.read(self.project, "room", 1))

    def test_text_only(self):
        self.picture(1, 2)
        self.decision()
        self.publish()
        choice = creation_reviews.read(self.project, "room", 1)
        self.assertNotIn("seen", choice)
        self.assertNotIn("result", choice)
        self.assertNotIn("wait_ms", choice)

    def test_cannot_publish_text_as_a_wait_time(self):
        self.decision(wait_ms="不应公开的内容")
        with self.assertRaisesRegex(ValueError, "等待时间"):
            self.publish()
        self.assertFalse(self.saved.exists())

    def test_replaced_original(self):
        self.decision(self.picture(1, 2))
        (self.run / "1.jpg").write_bytes(self.picture(3, 4))
        with self.assertRaises(ValueError):
            self.publish()
        self.assertFalse(self.saved.exists())

    def test_wrong_key_in_request(self):
        self.decision(key="D")
        with self.assertRaises(ValueError):
            self.publish()
        self.assertFalse(self.saved.exists())

    def test_ambiguous_request(self):
        self.decision(self.picture(1, 2))
        self.decision()
        with self.assertRaises(ValueError):
            self.publish()
        self.assertFalse(self.saved.exists())

    def test_repeated_decision(self):
        self.decision()
        steps = self.run / "decisions.jsonl"
        append_event(steps, json.loads(steps.read_bytes()))
        with self.assertRaisesRegex(ValueError, "多条操作记录"):
            self.publish()
        self.assertFalse(self.saved.exists())

    def test_legacy_request_has_no_image_proof(self):
        self.decision(self.picture(1, 2), legacy=True)
        record = self.publish()
        self.assertIn("session.json", [row["file"] for row in record["evidence"]])
        self.assertFalse((self.saved / "choices.json").exists())
        with self.assertRaises(ValueError):
            creation_reviews.read(self.project, "room", 1)


if __name__ == "__main__":
    unittest.main()
