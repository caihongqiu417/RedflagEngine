"""只替代模型和游戏。用临时场景检查自动修改、复测、撤销和 Forge 审查。"""
from io import BytesIO
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image
from ruamel.yaml import YAML

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/redflag_mcp"))
import creation_reviews
import playtest_workflow as workflow
from playtest import append_event, begin, feedback, read_json, run_folder, write_json
from playtest_agent import available_actions, explore
from playtest_metrics import assess, load_profile


class IterationRecovery(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.prepare(Path(temp.name).resolve())

    def prepare(self, project):
        self.project = project
        self.scene = "assets/scenes/Hall.redflag"
        self.asset = self.project / self.scene
        self.asset.parent.mkdir(parents=True)
        self.asset.write_text("Walk: 3\nCrouch: 2\n", encoding="utf8")

        profiles = self.project / "assets/playtests"
        profiles.mkdir()
        route = dict(actor="7", start_xz=[0, 0], end_xz=[2, 0], half_width_m=.3,
                     max_step_m=1.1, speed_mps=1., tolerance_mps=.05)
        fields = {key: dict(asset=self.scene, field=[key], unit="m/s") for key in ("Walk", "Crouch")}
        self.profile = profiles / "hall.json"
        write_json(self.profile, dict(actor="7", checks=dict(route=route), editable=fields))

        self.runs = []
        self.offered = []
        self.prompts = []
        self.on_play = None
        self.positions = [0, 1, 2]
        self.handoff = False
        self.crash_edit = None
        self.builds = ["a", "a", "a"]
        self.speeds = ["b", "b", "b"]

    def play(self, project, scene, intent, profile, *args, **kwargs):
        session = begin(project, scene, intent, launch=False)
        folder = run_folder(project, session["session"])
        self.folder = folder
        append_event(folder / "loaded-assets.jsonl", dict(asset=scene, sha256=session["scene_sha256"]))
        values = YAML(typ="safe").load(self.asset)
        write_json(folder / "process.json", dict(exe_sha256=self.builds[len(self.runs)] * 64))
        append_event(folder / "loaded-assets.jsonl", dict(asset="assets/Speed.yaml", sha256=self.speeds[len(self.runs)] * 64))
        self.runs.append((values["Walk"], values["Crouch"]))
        if len(self.runs) == 2 and self.crash_edit:
            self.asset.write_text(self.crash_edit, encoding="utf8")
            raise RuntimeError("复测意外退出")

        # 角色一路蹲行。改 Walk 可以被游戏读到，但不会缩短这段路的时间。
        for seq, x in enumerate(self.positions, 1):
            seconds = x / values["Crouch"]
            actor = dict(id="7", name="巡检员", position=[x, 0, 0])
            append_event(folder / "frames.jsonl", dict(seq=seq, seconds=seconds, game_seconds=seconds,
                         frame_ms=1000 / values["Crouch"], actors=[actor], events=[], inputs=[]))
        if self.on_play:
            self.on_play(folder)
        if self.handoff:
            write_json(folder / "handoff.json", dict(owner="human", generation=2))
        write_json(folder / "status.json", dict(state="stopped", seq=len(self.positions)))
        return folder, assess(folder, load_profile(project, profile))

    def iterate(self, *edits):
        # 第一次请求用于概括试玩目的。多问一次或漏问一次都会被测试发现。
        replies = iter(["蹲行通过走廊", *edits])

        def answer(endpoint, request, active, route):
            if "reply_fields" in request:
                self.offered.append(set(request["reply_fields"]))
                self.prompts.append(request["prompt"])
            reply = next(replies)
            return reply(active) if callable(reply) else reply

        with patch.object(workflow, "urlopen", return_value=BytesIO(b'{"model":"test"}')), \
                patch.object(workflow, "ask_model", side_effect=answer) as model, \
                patch.object(workflow, "play", side_effect=self.play):
            result = workflow.iterate(self.project, self.scene, "蹲行速度调至每秒 1 米", "hall.json", revisions=2)
        self.assertEqual(model.call_count, 1 + len(edits))
        return result

    def test_retry_from_original_and_keep_both_reviews(self):
        result = self.iterate('{"Walk":1}', '{"Crouch":1}')
        self.assertEqual(self.runs, [(3, 2), (1, 2), (3, 1)])
        rejected, kept = result["changes"]
        self.assertEqual(result["kept_change"], kept)
        self.assertEqual(YAML(typ="safe").load(self.asset), {"Walk": 3, "Crouch": 1})

        self.assertEqual(len(result["reviews"]), 2)
        for number, (case, change) in enumerate(zip(result["reviews"], (rejected, kept)), 1):
            review = creation_reviews.read(self.project, case)
            self.assertIn(f"第 {number} 次", review["title"])
            folder = creation_reviews.directory(self.project, case)
            self.assertEqual(read_json(folder / "session.json")["change"], change)
            self.assertEqual(read_json(folder / "baseline.json")["assessment"]["session"], result["sessions"][0])

    def test_repeated_answer_stops_before_reapplying(self):
        result = self.iterate('{"Walk":1}', '{"Walk":1}')
        self.assertEqual(result["stopped"], "repeated_edit")
        self.assertEqual(len(result["changes"]), 1)
        self.assertIsNone(result["kept_change"])
        self.assertEqual(YAML(typ="safe").load(self.asset)["Walk"], 3)

    def test_one_field_at_a_time(self):
        write_json(self.profile, dict(read_json(self.profile), one_field_at_a_time=True))
        result = self.iterate('{"Walk":1,"Crouch":1}', '{"Crouch":1}')
        self.assertEqual(self.runs, [(3, 2), (1, 2), (3, 1)])
        self.assertEqual(self.offered, [{"Walk", "Crouch"}, {"Crouch"}])
        self.assertEqual(result["trials"][0]["fields"], {"Walk": 1})

    def test_multi_field_default(self):
        result = self.iterate('{"Walk":1,"Crouch":1}')
        self.assertEqual(self.runs, [(3, 2), (1, 1)])
        self.assertEqual(len(creation_reviews.read(self.project, result["reviews"][0])["systems"]), 2)

    def test_build_changed_during_retest(self):
        self.builds[1] = "b"
        result = self.iterate('{"Crouch":1}')
        self.assertEqual(result["stopped"], "build_changed")
        self.assertIsNone(result["kept_change"])
        self.assertEqual(YAML(typ="safe").load(self.asset)["Crouch"], 2)

    def test_other_loaded_file_changed(self):
        self.speeds[1] = "c"
        result = self.iterate('{"Crouch":1}')
        self.assertEqual(result["stopped"], "asset_changed")
        self.assertIsNone(result["kept_change"])
        self.assertEqual(YAML(typ="safe").load(self.asset)["Crouch"], 2)

    def check_changed_review(self, edit, replace, message, comment=""):
        publish = creation_reviews.publish_playtest
        original = self.asset.read_text("utf8")

        # 让 Forge 的审查文件正常写完，再模拟另一个进程替换文件。
        def publish_then_replace(project, case, request):
            checked = publish(project, case, request)
            replace(creation_reviews.directory(project, case))
            if comment:
                with self.asset.open("a", encoding="utf8") as file:
                    file.write(comment)
            return checked

        with patch.object(creation_reviews, "publish_playtest", publish_then_replace), self.assertRaises(ValueError) as failure:
            self.iterate(edit)

        self.assertIn(message, str(failure.exception))
        report = read_json(self.folder / "iteration.json")
        self.assertIsNone(report["kept_change"])
        self.assertEqual(report["reviews"], [])
        change, = report["changes"]
        saved = read_json(self.project / "captures/changes" / change / "change.json")
        self.assertEqual(saved["state"], "undone")
        self.assertEqual(self.asset.read_text("utf8"), original + comment)

    def test_replaced_verdict_cannot_approve_wrong_speed(self):
        def replace(folder):
            receipt = read_json(folder / "session.json")
            self.assertEqual(receipt["assessment"]["verdict"], "findings")
            receipt["assessment"].update(verdict="met_checks", findings=[])
            write_json(folder / "session.json", receipt)

        self.check_changed_review('{"Walk":1}', replace, "证据已变动：session.json", "# 作者补充的说明\n")

    def test_replaced_screenshot_after_success(self):
        def capture(folder):
            Image.new("L", (8, 8), len(self.runs)).save(folder / "hall.png")
            append_event(folder / "media.jsonl", dict(seq=2, image="hall.png"))

        def replace(folder):
            shutil.copyfile(folder / "baseline.png", folder / "session.png")

        self.on_play = capture
        self.check_changed_review('{"Crouch":1}', replace, "证据已变动：session.png")

    def test_replaced_trace_stops_confirmation_and_retry(self):
        def replace(folder):
            (folder / "session.csv").write_text("seq,x\n", encoding="utf8")

        self.check_changed_review('{"Crouch":1}', replace, "证据已变动：session.csv")
        self.prepare(self.project / "retry")
        self.check_changed_review('{"Walk":1}', replace, "证据已变动：session.csv")

    def test_republished_trace(self):
        def replace(folder):
            # 评测结果没变。另一位作者用新轨迹重新发布了同名案例，文件都能通过新清单的检查。
            manifest = read_json(folder / creation_reviews.MANIFEST)
            (folder / "session.csv").write_text("seq,x\n", encoding="utf8")
            creation_reviews.publish(self.project, folder.name, manifest)
            creation_reviews.read(self.project, folder.name)

        self.check_changed_review('{"Crouch":1}', replace, "审查清单已更换")

    def test_valid_review_from_another_run(self):
        result = self.iterate('{"Crouch":1}')
        previous = creation_reviews.directory(self.project, result["reviews"][0])
        self.prepare(self.project / "another")

        def replace(folder):
            # 上一局的清单和文件彼此吻合，仍然不能证明本局达标。
            shutil.copytree(previous, folder, dirs_exist_ok=True)
            review = creation_reviews.read(self.project, folder.name)
            self.assertIn("· 通过检查", review["title"])

        self.check_changed_review('{"Walk":1}', replace, "证据已变动：session.json")

    def test_author_applied_the_proposal(self):
        apply = workflow.apply

        def accept(project, change, **kwargs):
            # 作者在版本检查后、自动保存拿到写锁前按下了“应用”。
            apply(project, change)
            return apply(project, change, **kwargs)

        with patch.object(workflow, "apply", side_effect=accept), self.assertRaisesRegex(ValueError, "已被处理"):
            self.iterate('{"Walk":1}')
        self.assertEqual(self.runs, [(3, 2)])
        self.assertEqual(YAML(typ="safe").load(self.asset)["Walk"], 1)

    def test_replaced_proposal_before_trial(self):
        propose = workflow.propose

        def replace(*args):
            change = propose(*args)
            path = self.project / "captures/changes" / change["id"] / "change.json"
            other = read_json(path)
            other["operations"][0]["after"] = 4
            write_json(path, other)
            return change

        original = self.asset.read_bytes()
        with patch.object(workflow, "propose", replace), self.assertRaisesRegex(ValueError, "修改记录已更新"):
            self.iterate('{"Crouch":1}')
        self.assertEqual(self.asset.read_bytes(), original)
        self.assertEqual(self.runs, [(3, 2)])

    def test_replaced_record_cannot_undo_another_field(self):
        # 另一个进程改掉了撤销目标。当前进程和下次启动都不能按新记录把 Walk 改成 8。
        def replace(folder):
            if len(self.runs) == 2:
                path, = (self.project / "captures/changes").glob("*/change.json")
                other = read_json(path)
                other["operations"][0].update(field=["Walk"], before=8, after=3)
                write_json(path, other)

        self.on_play = replace
        with self.assertRaisesRegex(ValueError, "修改记录已更新"):
            self.iterate('{"Crouch":1}')
        with self.assertRaisesRegex(ValueError, "当时写入"):
            workflow.restore_trials(self.project, self.project / "captures/changes", 1)
        self.assertEqual(YAML(typ="safe").load(self.asset), {"Walk": 3, "Crouch": 1})
        self.assertEqual(len(workflow.pending_trials(self.project)), 1)
        self.assertFalse(creation_reviews.cases(self.project))

    def test_stop_without_finish_event(self):
        write_json(self.profile, dict(read_json(self.profile), actions={}, finish_events=["arrive"]))
        self.assertEqual(self.iterate()["stopped"], "observation_incomplete")
        self.assertEqual(len(self.runs), 1)

    def test_revert_when_only_speed_passes(self):
        # 速度确实偏快，允许调整一次。复测走完了测速路段，但游戏仍未报告抵达。
        actions = dict(walk=dict(key="W", seconds=.5, description="走到门外"))
        write_json(self.profile, dict(read_json(self.profile), actions=actions, finish_events=["arrive"]))
        result = self.iterate('{"Crouch":1}')
        self.assertEqual(self.runs, [(3, 2), (3, 1)])
        self.assertEqual(result["stopped"], "finish_not_observed")
        self.assertIsNone(result["kept_change"])
        self.assertEqual(YAML(typ="safe").load(self.asset)["Crouch"], 2)

        review = creation_reviews.read(self.project, result["reviews"][0])
        self.assertIn("还没记录到 arrive", review["steps"][-1]["expect"])
        self.assertIsNone(result["attempts"][-1]["finish_event"])

    def test_rejected_input_rolls_back_passing_speed(self):
        # 复测速度已经达标，但游戏拒绝了另一条命令。详细报错只留在本局回执里。
        def reject(folder):
            if len(self.runs) == 2:
                write_json(folder / "receipts/000037.json", dict(id=37, generation=1, seq=2, ok=False,
                           reason="invalid_command", detail="private-command-detail"))

        self.on_play = reject
        result = self.iterate('{"Crouch":1}')
        self.assertEqual(result["stopped"], "input_rejected")
        self.assertIsNone(result["kept_change"])
        self.assertEqual(YAML(typ="safe").load(self.asset)["Crouch"], 2)

        case, = result["reviews"]
        review = creation_reviews.read(self.project, case)
        self.assertNotIn("· 通过检查", review["title"])
        self.assertIn("拒绝", review["steps"][-1]["expect"])
        self.assertIn("37", review["steps"][-1]["expect"])
        folder = creation_reviews.directory(self.project, case)
        assessment = read_json(folder / "session.json")["assessment"]
        self.assertEqual(assessment["verdict"], "findings")
        self.assertIn("input_rejected", [issue["kind"] for issue in assessment["findings"]])
        for path in folder.glob("*.json"):
            self.assertNotIn("private-command-detail", str(read_json(path)))

    def test_short_play_does_not_trigger_an_edit(self):
        actions = dict(walk=dict(key="W", seconds=.5, description="走到门外"))
        checks = dict(required_channels=["state"])
        write_json(self.profile, dict(read_json(self.profile), actions=actions, finish_events=["arrive"], checks=checks))
        result = self.iterate()
        self.assertEqual(result["stopped"], "finish_not_observed")
        self.assertFalse(result["changes"])
        self.assertEqual(result["attempts"][0]["verdict"], "findings")

        request = dict(session=self.folder.name, profile=self.profile.name)
        creation_reviews.publish(self.project, "short", {"playtest": request})
        record = creation_reviews.read(self.project, "short")
        self.assertIn("还没记录到 arrive", record["systems"][1]["change"])

        checks["transitions"] = [{"from": "start", "to": "arrive", "within_s": 3}]
        report = assess(self.folder, dict(read_json(self.profile), checks=checks))
        self.assertEqual(workflow.stop_reason(report), "finish_not_observed")

    def test_finish_requires_event_names(self):
        for invalid in ("arrived", ["arrive "], [""], [None]):
            write_json(self.profile, dict(actor="7", finish_events=invalid))
            with self.assertRaisesRegex(ValueError, "finish_events"):
                load_profile(self.project, self.profile.name)

    def test_service_failure_does_not_change_speed(self):
        profile = read_json(self.profile)
        profile["checks"]["required_channels"] = ["audio"]
        write_json(self.profile, profile)
        self.assertEqual(self.iterate()["stopped"], "missing_channel")
        self.assertEqual(len(self.runs), 1)

    def test_observe_without_buttons(self):
        write_json(self.profile, dict(actor="7", actions={}, finish_events=["arrive"]))
        session = begin(self.project, self.scene, "在门前等候", launch=False)
        folder = run_folder(self.project, session["session"])
        append_event(folder / "frames.jsonl", dict(seq=1, events=[dict(kind="arrive", entity="7")]))
        with patch("playtest_agent.ask_model") as model:
            result = explore(self.project, folder, self.profile.name, 1)
            self.assertEqual(result["steps"], [])
            self.assertEqual(result["finish_event"], dict(seq=1, entity="7", kind="arrive"))
            model.assert_not_called()
        self.assertFalse(any((folder / "commands").iterdir()))

    def test_goal_reached_while_waiting_for_model(self):
        actions = dict(walk=dict(key="W", seconds=.5, description="走到门外"))
        write_json(self.profile, dict(actor="7", actions=actions, finish_events=["open", "arrive"]))
        session = begin(self.project, self.scene, "等同伴到门外", launch=False)
        folder = run_folder(self.project, session["session"])
        actors = [dict(id="7", position=[0, 0, 0])]
        frame = dict(actors=actors, inputs=[], frame_ms=10)
        append_event(folder / "frames.jsonl", dict(frame, seq=1, seconds=.01, events=[]))

        def wait_for_companion(*args):
            arrival = dict(kind="arrive", entity="8", text="同伴到达门外")
            # 让抵达事件离开模型能看到的最近 16 条提示，随后另一人又开了门。
            events = [arrival] + [dict(kind="waiting", entity="7")] * 17 + [dict(kind="open", entity="7")]
            append_event(folder / "frames.jsonl", dict(frame, seq=2, seconds=.02, events=events))
            return "walk"

        with patch("playtest_agent.ask_model", side_effect=wait_for_companion):
            result = explore(self.project, folder, self.profile.name, 1, see=False)
        self.assertEqual(result["steps"], [])
        self.assertEqual(result["finish_event"], dict(seq=2, entity="8", kind="arrive"))
        report = assess(folder, read_json(self.profile))
        self.assertEqual(report["finish_event"], result["finish_event"])
        self.assertEqual(report["verdict"], "observed")
        self.assertFalse(any((folder / "commands").iterdir()))

    def test_only_skip_a_completed_move_for_one_step(self):
        actions = dict(forward={}, back={}, open={})
        controls = dict(actor="7", actions=actions, checks={"movement": {"forward": {"until_event": "arrive"}}})
        step = {"choice": "forward", "from": 4, "to": 13, "distance_m": 1}
        arrival = dict(kind="arrive", seq=7, entity="7")
        self.assertNotIn("forward", available_actions(controls, [step], [arrival]))
        self.assertIn("forward", available_actions(controls, [step], [dict(arrival, entity="8")]))
        self.assertIn("forward", available_actions(controls, [step], [dict(arrival, seq=3)]))
        self.assertIn("forward", available_actions(controls, [step, dict(step, choice="back")], [arrival]))

    def test_crash_keeps_unrelated_author_edit(self):
        self.crash_edit = "Walk: 1\nCrouch: 4  # 作者调过\n"
        with self.assertRaisesRegex(RuntimeError, "复测意外退出"):
            self.iterate('{"Walk":1}')
        self.assertEqual(self.asset.read_text("utf8"), "Walk: 3\nCrouch: 4  # 作者调过\n")

    def test_crash_keeps_conflicting_author_edit(self):
        self.crash_edit = "Walk: 5\nCrouch: 2\n"
        with self.assertRaises((RuntimeError, ValueError)):
            self.iterate('{"Walk":1}')
        self.assertEqual(self.asset.read_text("utf8"), self.crash_edit)

    def test_handoff_stops_before_revision(self):
        self.handoff = True
        self.assertEqual(self.iterate()["changes"], [])

    def test_handoff_while_waiting_for_model(self):
        def late_answer(active):
            control = self.folder / "handoff.json"
            write_json(control, dict(owner="human", generation=2))
            self.assertFalse(active())
            # 人又交还操作权，先前发出的请求仍不应生效。
            write_json(control, dict(owner="agent", generation=3))
            self.assertFalse(active())
            return '{"Crouch":1}'

        result = self.iterate(late_answer)
        self.assertEqual(result["stopped"], "handoff")
        self.assertEqual(result["changes"], [])
        self.assertEqual(self.runs, [(3, 2)])
        self.assertEqual(YAML(typ="safe").load(self.asset)["Crouch"], 2)

    def test_original_scene_changed_before_apply(self):
        def stale_answer(active):
            # 人改的是另一个字段。原局没用过这份场景，不能用它证明此次调整有效。
            self.asset.write_text("Walk: 4\nCrouch: 2\n", encoding="utf8")
            return '{"Crouch":1}'

        with self.assertRaises(ValueError):
            self.iterate(stale_answer)
        self.assertEqual(self.asset.read_text("utf8"), "Walk: 4\nCrouch: 2\n")
        self.assertEqual(read_json(self.folder / "iteration.json")["changes"], [])

    def test_feedback_while_waiting_for_revision(self):
        original = self.asset.read_bytes()

        def late_answer(active):
            feedback(self.folder, 2, "7", "先别改速度，检查走廊宽度。")
            return '{"Crouch":1}'

        result = self.iterate(late_answer)
        self.assertEqual(result["stopped"], "feedback_changed")
        self.assertEqual(result["changes"], [])
        self.assertFalse(any(self.project.glob("captures/changes/*/change.json")))
        self.assertEqual(self.runs, [(3, 2)])
        self.assertEqual(self.asset.read_bytes(), original)

    def test_retry_uses_feedback_from_both_sessions(self):
        original = "这段走廊蹲着走得太快。"
        retry = "上次改了步行，这次试试蹲行。"

        def comment(folder):
            if len(self.runs) == 1:
                feedback(folder, 1, "", original)
            elif len(self.runs) == 2:
                feedback(folder, 2, "7", retry)

        self.on_play = comment
        result = self.iterate('{"Walk":1}', '{"Crouch":1}')
        self.assertIn(original, self.prompts[0])
        self.assertNotIn(retry, self.prompts[0])
        for value in (original, retry, *result["sessions"][:2]):
            self.assertIn(value, self.prompts[1])

        # 两局的第一条批注编号相同。各自的回执只标出帧和对象，原话留在本局。
        folder = creation_reviews.directory(self.project, result["reviews"][0])
        for name, seq, entity in (("baseline", 1, ""), ("session", 2, "7")):
            saved = read_json(folder / f"{name}.json")
            self.assertEqual(saved["assessment"]["feedback"], [dict(id=1, seq=seq, entity=entity)])
        for case in result["reviews"]:
            for path in creation_reviews.directory(self.project, case).glob("*.json"):
                contents = str(read_json(path))
                self.assertNotIn(original, contents)
                self.assertNotIn(retry, contents)

    def test_original_feedback_during_retest(self):
        original = self.asset.read_bytes()

        def change_request(active):
            baseline = self.folder
            self.on_play = lambda folder: feedback(baseline, 2, "7", "蹲行速度先保持原样。")
            return '{"Crouch":1}'

        # 复测满足了原来的速度要求，但作者已经在原局补充了新意见。
        result = self.iterate(change_request)
        self.assertEqual(self.runs, [(3, 2), (3, 1)])
        self.assertEqual(result["stopped"], "feedback_changed")
        self.assertIsNone(result["kept_change"])
        self.assertEqual(self.asset.read_bytes(), original)
        self.assertEqual(workflow.pending_trials(self.project), [])

    def test_author_comment_on_passing_retest(self):
        def review(folder):
            if len(self.runs) == 2:
                feedback(folder, 3, "7", "速度合适，但脚底在滑。")

        self.on_play = review
        result = self.iterate('{"Crouch":1}')
        self.assertEqual(result["attempts"][-1]["verdict"], "met_checks")
        self.assertEqual(result["stopped"], "feedback_changed")
        self.assertIsNone(result["kept_change"])
        self.assertEqual(YAML(typ="safe").load(self.asset)["Crouch"], 2)

    def test_unfinished_route_stops_before_revision(self):
        self.positions = [0, 1]
        self.assertEqual(self.iterate()["changes"], [])


if __name__ == "__main__":
    unittest.main()
