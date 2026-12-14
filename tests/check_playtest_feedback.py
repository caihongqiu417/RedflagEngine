"""核对 Forge 批注、等待模型期间的取消和游戏实际收到的按键。"""
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path[:0] = [str(SCRIPTS / "redflag_mcp"), str(SCRIPTS)]
import creation_reviews
from decision_service import Decisions
import forge_review
from playtest import FeedbackChanged, append_event, begin, feedback, issue, read_json, run_folder, write_json
from playtest_agent import ask_model, explore


class ModelWait(unittest.TestCase):
    def ask(self, states, cancel=False):
        # 每次轮询后让模拟时钟走 20 秒。首尾两条分别是创建和删除请求的回执。
        replies = [BytesIO(json.dumps(row).encode()) for row in [{"id": "job"}, *states, {"status": "removed"}]]
        with patch("playtest_agent.urlopen", side_effect=replies) as http, patch("playtest_agent.time") as clock:
            clock.monotonic.side_effect = lambda: clock.sleep.call_count * 20
            try:
                return ask_model("http://localhost", {}, lambda: not cancel or not clock.sleep.called)
            finally:
                self.assertEqual(http.call_count, len(replies))
                last = http.call_args.args[0]
                self.assertEqual((last.get_method(), last.full_url), ("DELETE", "http://localhost/v1/decisions/job"))

    def test_wait_for_queue_then_answer(self):
        # 排队和回答各用 20 秒。若共用 35 秒，第三次轮询前就会超时。
        states = [dict(status="pending", queued=True), dict(status="pending", queued=False),
                  dict(status="completed", choice="turn")]
        self.assertEqual(self.ask(states), "turn")

    def test_wait_is_bounded(self):
        for pending in [dict(status="pending", queued=True), dict(status="pending", queued=False), dict(status="pending")]:
            with self.subTest(state=pending), self.assertRaises(TimeoutError):
                self.ask([pending, pending])

    def test_cancel_queued_request(self):
        started = threading.Event()

        def reply(request, cancel):
            started.set()
            cancel.wait(3)
            return "答复"

        jobs = Decisions(Mock(reply=reply))
        self.addCleanup(jobs.close)
        first = jobs.start("replies", {"prompt": "上一条请求"})
        self.assertTrue(started.wait(1))
        second = jobs.start("replies", {"prompt": "下一条请求"})
        self.assertFalse(jobs.result(("replies", first))["queued"])
        waiting = jobs.result(("replies", second))
        self.assertTrue(waiting["queued"])
        self.assertIsNone(self.ask([waiting], cancel=True))


class PlaytestFeedback(unittest.TestCase):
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

        self.session = begin(self.project, scene, "检查门口的转向", launch=False)["session"]
        self.run = run_folder(self.project, self.session)
        write_json(self.run / "status.json", {"state": "running"})
        self.frame(1)

    def frame(self, seq, actor="4", inputs=None):
        append_event(self.run / "frames.jsonl", dict(seq=seq, seconds=seq / 60, frame_ms=16,
                     actors=[dict(id=actor, position=[0, 0, 0])], inputs=inputs or [], events=[]))

    def forge_note(self, seq, entity, text):
        return forge_review.execute(dict(action="feedback", project=str(self.project), session=self.session,
                                         seq=str(seq), entity=entity, text=text))

    def test_legacy_notes_keep_their_position(self):
        append_event(self.run / "feedback.jsonl", dict(seq=1, text="旧批注"))
        first = self.forge_note(1, "", "看一下这个门口")
        second = feedback(self.run, 1, "4", "观察这个角色")
        self.assertEqual((first["id"], second["id"]), (2, 3))

    def test_target_must_exist_on_the_selected_frame(self):
        self.frame(3, actor="5")
        for seq, entity in [(0, ""), (2, ""), (1, "5"), (3, "4")]:
            with self.subTest(seq=seq, entity=entity), self.assertRaises(ValueError):
                self.forge_note(seq, entity, "找不到这个对象或帧")
        self.assertEqual(feedback(self.run, 1, "4", "角色离开之前")["id"], 1)

    def test_external_client_can_still_release_a_key(self):
        issue(self.run, 1, "hold", key="W", feedback_id=0)
        self.forge_note(1, "", "先停一下")
        with self.assertRaises(FeedbackChanged):
            issue(self.run, 1, "tap", key="D", feedback_id=0)
        released = issue(self.run, 1, "release", key="W", feedback_id=0)
        self.assertEqual(released["id"], 2)

    def play_step(self, answer):
        inputs = []
        ticks = iter(range(2, 5))

        # 模拟游戏每帧读取命令并写回回执。在按住和松开之间，作者又补了一句。
        def advance(seconds):
            seq = next(ticks)
            if seq == 3:
                self.frame(seq)
                self.forge_note(seq, "4", "私有批注，下一步再看")
                return
            number = len(inputs) + 1
            name = f"{number:06}.json"
            command = read_json(self.run / "commands" / name)
            inputs.append((command["op"], command["key"]))
            self.frame(seq, inputs=[dict(command, owner="agent")])
            write_json(self.run / "receipts" / name, dict(id=number, seq=seq, ok=True))

        with patch("playtest_agent.time.sleep", side_effect=advance), \
             patch("playtest_agent.ask_model", side_effect=answer):
            result = explore(self.project, self.run, "room.json", 1, see=False)
        self.assertEqual([step["input"] for step in result["steps"]], [1])
        self.assertEqual(inputs, [("hold", "D"), ("release", "D")])
        self.assertEqual(len(list((self.run / "commands").glob("*.json"))), 2)

        # 即使后来批注指向了原来的第一帧，也不能把它算进当时的请求。
        write_json(self.run / "status.json", {"state": "stopped"})
        feedback(self.run, 1, "", "私有批注，回放时补写")
        request = dict(session=self.session, profile="room.json")
        creation_reviews.publish(self.project, "room", {"playtest": request})
        for path in creation_reviews.directory(self.project, "room").glob("*.json"):
            self.assertNotIn("私有批注", json.dumps(read_json(path), ensure_ascii=False))
        return creation_reviews.read(self.project, "room", 1)

    def test_new_note_during_model_request(self):
        for n in range(1, 4):
            feedback(self.run, 1, "", f"私有批注 {n}")
        observations = []

        clock = Mock(return_value=0.)

        def answer(endpoint, request, active):
            notes = next(item for item in request["observations"] if item["id"] == "开发者意见")
            observations.append(json.loads(notes["description"]))
            if len(observations) == 1:
                clock.return_value += 4
                self.forge_note(1, "4", "私有批注，改为右转")
                self.assertFalse(active())
                return "walk"
            self.assertEqual(len(observations), 2)
            clock.return_value += 1.25
            return "turn"

        # 第一次等了 4 秒才改令。回看右转操作时，只显示第二次等到选择的 1.25 秒。
        with patch("playtest_agent.time.monotonic", clock):
            choice = self.play_step(answer)
        self.assertEqual((choice["retries"], choice["wait_ms"]), (1, 1250))
        self.assertEqual([[note["id"] for note in notes] for notes in observations], [[1, 2, 3], [2, 3, 4]])
        self.assertEqual(observations[1][-1]["text"], "私有批注，改为右转")
        self.assertEqual(choice["feedback"], [dict(id=2, seq=1, entity=""), dict(id=3, seq=1, entity=""),
                                              dict(id=4, seq=1, entity="4")])

    def test_late_notes_do_not_change_the_executed_step(self):
        choice = self.play_step(lambda endpoint, request, active: "turn")
        self.assertFalse(choice.get("feedback"))

    def test_previous_instruction_remains_background_after_handoff(self):
        self.forge_note(1, "4", "向右一步")
        append_event(self.run / "decisions.jsonl", {
            "actor": "4", "choice": "turn", "generation": 1, "feedback_id": 1,
            "input": 1, "from": 0, "to": 1
        })
        for generation in (1, 3):
            write_json(self.run / "handoff.json", {"owner": "agent", "generation": generation})
            with self.subTest(generation=generation), patch("playtest_agent.ask_model", return_value=None) as model:
                explore(self.project, self.run, "room.json", 1, see=False)
                request = model.call_args.args[1]
                self.assertIn("检查门口的转向", request["prompt"])
                self.assertNotIn("向右一步", request["prompt"])
                self.assertIn("向右一步", str(request["observations"]))

    def test_author_can_retry_a_key_after_two_attempts_without_movement(self):
        for seq in (2, 3):
            self.frame(seq, inputs=[dict(owner="agent", id=seq, op="tap", key="D")])

        with patch("playtest_agent.ask_model", return_value=None) as model:
            explore(self.project, self.run, "room.json", 1, see=False)
            self.assertEqual([c["id"] for c in model.call_args.args[1]["candidates"]], ["walk"])

            self.forge_note(3, "4", "再往右试一次，不要前进")
            explore(self.project, self.run, "room.json", 1, see=False)
            request = model.call_args.args[1]
            self.assertIn("再往右试一次", request["prompt"])
            self.assertEqual([c["id"] for c in request["candidates"]], ["walk", "turn"])
            self.assertNotIn("换个操作", str(request["observations"]))

    def test_edited_original_cannot_be_republished(self):
        feedback(self.run, 1, "4", "私有批注，向右转")
        self.play_step(["turn"])
        notes = self.run / "feedback.jsonl"
        notes.write_text(notes.read_text("utf8").replace("向右转", "向左转"), encoding="utf8")
        request = dict(session=self.session, profile="room.json")
        with self.assertRaisesRegex(ValueError, "批注"):
            creation_reviews.publish(self.project, "edited", {"playtest": request})
        self.assertFalse(creation_reviews.directory(self.project, "edited").exists())

    def test_new_note_just_before_key_down(self):
        # 模型已经回答，Forge 抢先取得写入锁。不能再把旧答案写到命令目录。
        def send(folder, generation, op, **kwargs):
            if op == "hold" and kwargs["key"] == "W":
                self.forge_note(1, "", "私有批注，换个方向")
            return issue(folder, generation, op, **kwargs)

        with patch("playtest_agent.issue", side_effect=send):
            choice = self.play_step(["walk", "turn"])
        self.assertEqual(choice["retries"], 1)
        self.assertEqual(choice["feedback"], [dict(id=1, seq=1, entity="")])


if __name__ == "__main__":
    unittest.main()
