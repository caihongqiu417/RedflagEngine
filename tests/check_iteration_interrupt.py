"""在试改写入后强行结束独立进程，从另一个客户端复查恢复和人工编辑。"""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import check_iteration_recovery as fixture
import asset_changes
import forge_review
import playtest_workflow as workflow
from playtest import read_json


def worker(project, stop):
    case = fixture.IterationRecovery()
    case.prepare(project)
    # 写完资产、还没保存报告时停住。让真正持锁的进程退出，跳过 Python 的 finally。
    save = getattr(workflow, stop)

    def pause(*args, **kwargs):
        save(*args, **kwargs)
        (project / "saved").touch()
        sys.stdin.readline()
        os._exit(37)

    with patch.object(workflow, stop, pause):
        case.iterate('{"Crouch":1}')


class InterruptedPlaytest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project = Path(directory.name).resolve()
        self.asset = self.project / "assets/scenes/Hall.redflag"
        self.root = self.project / "captures/changes"

    def interrupt(self, stop="apply"):
        command = [sys.executable, __file__, "--worker", str(self.project), stop]
        with subprocess.Popen(command, stdin=subprocess.PIPE) as child:
            try:
                deadline = time.monotonic() + 15
                while not (self.project / "saved").exists():
                    self.assertIsNone(child.poll(), "复测进程提前退出")
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)

                self.assertEqual(self.asset.read_text("utf8"), "Walk: 3\nCrouch: 1\n")
                # 第二个客户端不能把正在运行的复测误当成中断。
                with self.assertRaisesRegex(ValueError, "正在自动试玩"):
                    workflow.iterate(self.project, "Hall.redflag", "另一个请求", "hall.json")
                self.assertFalse((self.root / "pending.json").exists())
            finally:
                child.stdin.close()
                child.wait(10)
            self.assertEqual(child.returncode, 37)

        self.record, = self.root.glob("*/change.json")
        self.change = self.record.parent.name

    def restart(self, revisions=1):
        # 只替代恢复后的新一局，在连接模型之前核对写入结果。
        with patch.object(workflow, "run_iterations") as play:
            workflow.iterate(self.project, "assets/scenes/Hall.redflag", "重新试玩", "hall.json", revisions=revisions)
            return play.call_args.args[-1]

    def test_restore_before_next_play(self):
        self.interrupt()
        trial, = asset_changes.pending_trials(self.project)
        self.assertEqual(trial["change"], self.change)
        self.asset.write_text("Walk: 4  # 作者已改\nCrouch: 1\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "只试玩"):
            self.restart(0)
        self.assertEqual(self.asset.read_text("utf8"), "Walk: 4  # 作者已改\nCrouch: 1\n")

        self.assertEqual(self.restart(), [self.change])
        self.assertEqual(self.asset.read_text("utf8"), "Walk: 4  # 作者已改\nCrouch: 2\n")
        self.assertEqual(self.restart(), [])
        self.assertEqual(read_json(self.record)["state"], "undone")
        report = read_json(self.project / "captures/playtests" / trial["baseline"] / "iteration.json")
        self.assertEqual(report["recovered_change"], self.change)
        self.assertEqual(report["stopped"], "interrupted")

    def test_preserve_conflicting_value(self):
        self.interrupt()
        self.asset.write_text("Walk: 3\nCrouch: 7\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Crouch"):
            self.restart()
        self.assertEqual(self.asset.read_text("utf8"), "Walk: 3\nCrouch: 7\n")
        self.assertEqual(len(asset_changes.pending_trials(self.project)), 1)

    def test_manual_undo_and_reapply(self):
        self.interrupt()
        trial, = asset_changes.pending_trials(self.project)
        for undo in ("true", "false"):
            forge_review.execute(dict(action="asset-change", project=str(self.project), change=self.change, undo=undo))
        with self.assertRaisesRegex(ValueError, "作者已处理"):
            asset_changes.apply(self.project, self.change, undo=True, trial=trial["baseline"])
        with self.assertRaisesRegex(ValueError, "作者已处理"):
            asset_changes.confirm_trial(self.project, self.change, trial["baseline"], "previous-review", published={})
        self.assertEqual(self.restart(), [])
        self.assertEqual(self.asset.read_text("utf8"), "Walk: 3\nCrouch: 1\n")

    def test_keep_confirmed_change(self):
        self.interrupt("confirm_trial")
        self.assertEqual(self.restart(), [])
        self.assertEqual(self.asset.read_text("utf8"), "Walk: 3\nCrouch: 1\n")
        case = read_json(self.record)["verified_by"]
        receipt = read_json(self.project / "output/validation" / case / "session.json")
        self.assertEqual(receipt["assessment"]["verdict"], "met_checks")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
