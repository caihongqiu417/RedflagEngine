"""核对 Forge 批注、等待模型期间的取消和游戏实际收到的按键。"""
import base64
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image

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

    def delayed_picture(self, folder, after_seq, active):
        # 截图只覆盖前两帧。图片写好时，角色已经走到门口，作者也补了一条批注。
        self.frame(2)
        actors = [dict(id="4", position=[1.23456789, 0, -2]), dict(id="5", position=[1.23456789, 0, -1])]
        event = dict(entity="4", kind="arrived", text='门牌写着 "A  2"，门仍关着。')
        append_event(folder / "frames.jsonl", dict(seq=3, seconds=3 / 60, frame_ms=16,
                                                  actors=actors, inputs=[], events=[event]))
        self.forge_note(3, "4", "先看门牌，别开门。")
        Image.new("RGB", (16, 16), "blue").save(folder / "door.jpg")
        return dict(image="door.jpg", seq=1, seq_end=2)

    def test_current_state_after_waiting_for_picture(self):
        step = {"actor": "4", "choice": "walk", "generation": 1, "input": 1, "from": 0, "to": 1}
        append_event(self.run / "decisions.jsonl", step)
        with patch("playtest_agent.latest_picture", self.delayed_picture), \
             patch("playtest_agent.ask_model", return_value=None) as model:
            explore(self.project, self.run, "room.json", 1)

        request = model.call_args.args[1]
        facts = {item["id"]: json.loads(item["description"]) for item in request["observations"]}
        self.assertEqual(facts["角色"]["position"], [1.23456789, 0, -2])
        self.assertEqual(facts["周围"], [dict(id="5", position=[1.23456789, 0, -1], distance_m=1)])
        self.assertEqual(facts["最近事件"], [dict(seq=3, entity="4", kind="arrived", text='门牌写着 "A  2"，门仍关着。')])
        self.assertEqual(facts["最近操作"], [step])
        self.assertEqual(facts["开发者意见"], [read_json(self.run / "feedback.jsonl")])
        self.assertEqual(list(facts)[:4], ["角色", "最近事件", "最近操作", "周围"])
        self.assertEqual(facts["画面时间"], "截图采自第 1 至 2 帧，角色状态取自第 3 帧。")
        self.assertEqual(base64.b64decode(request["images"][0]["data"]), (self.run / "door.jpg").read_bytes())

    def test_goal_reached_while_waiting_for_picture(self):
        profile = self.project / "assets/playtests/room.json"
        write_json(profile, dict(read_json(profile), finish_events=["arrived"]))
        with patch("playtest_agent.latest_picture", self.delayed_picture), \
             patch("playtest_agent.ask_model", return_value="walk") as model:
            explore(self.project, self.run, "room.json", 1)
        model.assert_not_called()
        self.assertFalse(any((self.run / "commands").glob("*.json")))

    def test_input_while_waiting_for_picture(self):
        # 另一个客户端已经按了键。第一张图早于按键，要等拍到按键后的画面再问模型。
        def picture(folder, after_seq, active):
            if after_seq == 0:
                self.frame(2, inputs=[dict(id=1, op="tap", key="W", owner="agent")])
                return dict(image="first.jpg", seq=1)
            self.assertEqual(after_seq, 2)
            return dict(image="second.jpg", seq=2)

        for name, color in (("first", "blue"), ("second", "red")):
            Image.new("RGB", (16, 16), color).save(self.run / f"{name}.jpg")

        with patch("playtest_agent.latest_picture", picture), \
             patch("playtest_agent.ask_model", return_value=None) as model:
            explore(self.project, self.run, "room.json", 1)

        model.assert_called_once()
        image = model.call_args.args[1]["images"][0]
        self.assertEqual(base64.b64decode(image["data"]), (self.run / "second.jpg").read_bytes())

    def test_other_client_already_reached_the_door(self):
        profile = self.project / "assets/playtests/room.json"
        movement = {"walk": dict(min_m=.2, until_event="at_door")}
        write_json(profile, dict(read_json(profile), checks=dict(movement=movement)))

        # 另一客户端走到门口，游戏只记下了按键与到达事件，没有模型决策。
        self.frame(2, inputs=[dict(id=1, op="hold", key="W", owner="agent")])
        event = dict(entity="4", kind="at_door", text="已到门口")
        append_event(self.run / "frames.jsonl", dict(seq=3, seconds=.05, actors=[dict(id="4", position=[0, 0, 0])],
                                                    inputs=[], events=[event]))
        self.frame(4, inputs=[dict(id=2, op="release", key="W", owner="agent")])

        with patch("playtest_agent.ask_model", return_value=None) as model:
            explore(self.project, self.run, "room.json", 1, see=False)
            request = model.call_args.args[1]
            self.assertEqual([item["id"] for item in request["candidates"]], ["turn"])
            recent = next(item for item in request["observations"] if item["id"] == "最近操作")
            last, = json.loads(recent["description"])
            self.assertEqual((last["input"], last["key"], last["events"]), (1, "W", ["at_door"]))

            # 作者明确要求重试时，前进仍然可选。
            self.forge_note(4, "4", "再往前走一步。")
            explore(self.project, self.run, "room.json", 1, see=False)
            self.assertIn("walk", [item["id"] for item in model.call_args.args[1]["candidates"]])

    def test_displaced_while_waiting_for_model(self):
        profile = self.project / "assets/playtests/room.json"
        movement = {"walk": dict(min_m=.2, until_event="at_door")}
        write_json(profile, dict(read_json(profile), checks=dict(movement=movement)))

        # 到门口后又收到了 16 条消息。模型只看最近的提示，候选操作仍要记得角色在门口。
        events = [dict(entity="4", kind="at_door", text="到达门口")]
        events.extend(dict(entity="8", kind="talk", text="同伴消息") for _ in range(16))
        append_event(self.run / "frames.jsonl", dict(seq=2, seconds=.02, actors=[dict(id="4", position=[1, 0, 0])],
                     inputs=[dict(id=1, op="tap", key="W", owner="agent")], events=events))

        def choose(endpoint, request, active):
            names = [item["id"] for item in request["candidates"]]
            if model.call_count == 1:
                self.assertEqual(names, ["turn"])
                self.frame(3)  # 被推回起点，没有新的按键。
                return "turn"
            self.assertEqual(names, ["walk", "turn"])

        with patch("playtest_agent.ask_model", side_effect=choose) as model:
            result = explore(self.project, self.run, "room.json", 1, see=False)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(result["steps"], [])
        self.assertFalse(any((self.run / "commands").iterdir()))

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
