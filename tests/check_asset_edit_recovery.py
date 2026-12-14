"""在临时项目里中断跨文件撤销，检查回滚、重试和旧记录。"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/redflag_mcp"))
import asset_changes
from playtest import read_json, write_json


class AssetEditRecovery(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.project = Path(work.name).resolve()
        self.root = self.project / "captures/changes"
        self.a = self.project / "assets/a.yaml"
        self.b = self.project / "assets/b.yaml"
        self.a.parent.mkdir()

        # A 应用后与 B 原文完全相同。错用 B 的快照也能通过整文件相等检查。
        self.original = (b"Text: 'old'\r\nRate: 1.2500\r\n", b'Text: "one"\r\nRate: 2.5\r\n')
        self.applied = (self.original[1], b'Text: "two"\r\nRate: 2.5\r\n')
        self.a.write_bytes(self.original[0])
        self.b.write_bytes(self.original[1])
        edits = [
            dict(asset="assets/a.yaml", field=["Text"], before="old", after="one"),
            dict(asset="assets/a.yaml", field=["Rate"], before=1.25, after=2.5),
            dict(asset="assets/b.yaml", field=["Text"], before="one", after="two"),
        ]
        self.change = asset_changes.propose(self.project, "调整文字与速率", edits)["id"]
        self.folder = self.root / self.change
        asset_changes.apply(self.project, self.change)

    def check_files(self, expected, state):
        self.assertEqual((self.a.read_bytes(), self.b.read_bytes()), expected)
        self.assertEqual(read_json(self.folder / "change.json")["state"], state)
        self.assertFalse((self.root / "pending.json").exists())

    def undo(self):
        asset_changes.apply(self.project, self.change, undo=True)

    @unittest.skipUnless(sys.platform == "win32", "Windows 文件共享")
    def test_reader_finishes_during_undo(self):
        record = self.folder / "change.json"
        with record.open("rb") as reader:
            # 让 Windows 真正拒绝一次替换，进入等待时再结束读取。
            with patch.object(asset_changes.time, "sleep", lambda seconds: reader.close()):
                self.undo()
            self.assertTrue(reader.closed)

        self.check_files(self.original, "undone")

    @unittest.skipUnless(sys.platform == "win32", "Windows 文件共享")
    def test_record_changed_while_waiting(self):
        record = self.folder / "change.json"
        with record.open("rb") as reader:
            def rename(seconds):
                reader.close()
                write_json(record, dict(read_json(record), intent="作者改过的标题"))

            with patch.object(asset_changes.time, "sleep", rename), self.assertRaisesRegex(ValueError, "记录已更新"):
                self.undo()

        self.check_files(self.applied, "applied")
        self.assertEqual(read_json(record)["intent"], "作者改过的标题")

    @unittest.skipUnless(sys.platform == "win32", "Windows 文件共享")
    def test_locked_record_preserves_manual_edit(self):
        self.undo()
        manual = self.original[0] + b"# author\r\n"
        self.a.write_bytes(manual)

        with (self.folder / "change.json").open("rb"), self.assertRaisesRegex(PermissionError, "只读或仍被其他程序占用"):
            asset_changes.apply(self.project, self.change)
        self.check_files((manual, self.original[1]), "undone")

        asset_changes.apply(self.project, self.change)
        self.check_files((self.applied[0] + b"# author\r\n", self.applied[1]), "applied")

    def fail_second_write(self, manual=None):
        save = asset_changes.replace_bytes

        def interrupt(path, old, new):
            if path == self.a:
                self.assertEqual(self.b.read_bytes(), self.original[1])
                if manual is not None:
                    self.b.write_bytes(manual)
                raise OSError("第二个文件写入失败")
            save(path, old, new)

        with patch.object(asset_changes, "replace_bytes", interrupt):
            self.undo()

    def test_repeated_failure_and_retry(self):
        for _ in range(2):
            with self.assertRaisesRegex(OSError, "第二个文件"):
                self.fail_second_write()
            self.check_files(self.applied, "applied")
            for i in range(2):
                self.assertEqual((self.folder / f"{i}.before").read_bytes(), self.original[i])
                self.assertEqual((self.folder / f"{i}.after").read_bytes(), self.applied[i])
        self.undo()
        self.check_files(self.original, "undone")

    def test_manual_edit_during_rollback(self):
        manual = self.original[1] + b"# manual\r\n"
        with self.assertRaisesRegex(ValueError, "b.yaml"):
            self.fail_second_write(manual)
        self.assertEqual(self.b.read_bytes(), manual)
        self.assertTrue((self.root / "pending.json").exists())

        # 作者解决冲突后，下一次操作先完成上次回滚。
        self.b.write_bytes(self.original[1])
        self.undo()
        self.check_files(self.original, "undone")

    def test_manual_edits(self):
        with self.assertRaisesRegex(OSError, "第二个文件"):
            self.fail_second_write()
        conflict = self.applied[0].replace(b"one", b"manual")
        self.a.write_bytes(conflict)
        with self.assertRaisesRegex(ValueError, "Text"):
            self.undo()
        self.check_files((conflict, self.applied[1]), "applied")

        note = b"# manual\r\n"
        self.a.write_bytes(self.applied[0])
        self.b.write_bytes(self.applied[1] + note)
        self.undo()
        self.check_files((self.original[0], self.original[1] + note), "undone")

    def legacy_pending_undo(self):
        # 旧版按撤销顺序覆盖了原快照，写完 B 后中断。先恢复 B，再重试撤销。
        for i, (old, new) in enumerate(zip(reversed(self.applied), reversed(self.original))):
            (self.folder / f"{i}.before").write_bytes(old)
            (self.folder / f"{i}.after").write_bytes(new)
        self.b.write_bytes(self.original[1])
        write_json(self.root / "pending.json", {
            "id": self.change, "next": "undone", "assets": ["assets/b.yaml", "assets/a.yaml"], "attempted": 1,
        })
        asset_changes.recover(self.project, self.root)
        self.check_files(self.applied, "applied")
        self.undo()
        self.check_files(self.original, "undone")

    def test_legacy_pending_undo(self):
        self.legacy_pending_undo()

    def apply_swapped_values(self, proposal):
        # B 应用后恰好是 A 按字段撤销得到的文本。
        self.undo()
        self.a.write_bytes(proposal)
        edits = read_json(self.folder / "change.json")["operations"]
        edits[-1]["after"] = "old"
        edits.append(dict(asset="assets/b.yaml", field=["Rate"], before=2.5, after=1.25))
        self.change = asset_changes.propose(self.project, "互换文字与速率", edits)["id"]
        self.folder = self.root / self.change
        self.a.write_bytes(self.original[0])
        asset_changes.apply(self.project, self.change)
        self.applied = (self.original[1], b'Text: "old"\r\nRate: 1.25\r\n')

    def test_legacy_swapped_values(self):
        self.apply_swapped_values(self.original[0])
        self.legacy_pending_undo()

    def test_format_changed_before_apply(self):
        self.apply_swapped_values(b'Text: "old"\r\nRate: 1.25\r\n')
        self.undo()
        self.check_files(self.original, "undone")


if __name__ == "__main__":
    unittest.main()
