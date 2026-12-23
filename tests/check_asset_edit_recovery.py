"""在临时项目中检查列表项的定位、跨文件撤销和旧记录的恢复。"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/redflag_mcp"))
import asset_changes
from playtest import read_json, write_json


class ListItemEdits(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.project = Path(work.name).resolve()
        self.root = self.project / "captures/changes"
        self.tree = self.project / "assets/tree.yaml"
        self.tree.parent.mkdir()
        self.original = b"Nodes:\n  - ID: a\n    Target: {ID: b}\n  - ID: b\n"
        self.tree.write_bytes(self.original)
        self.rename = dict(asset="assets/tree.yaml", field=["Nodes", {"ID": "a"}, "ID"], before="a", after="b")

    def test_duplicate_node_id(self):
        with self.assertRaisesRegex(ValueError, "ID"):
            asset_changes.propose(self.project, "把节点 a 改为 b", [self.rename])
        self.assertEqual(self.tree.read_bytes(), self.original)
        self.assertFalse(self.root.exists())

    def test_nested_script_field_name(self):
        scene = self.project / "assets/Hall.redflag"
        source = (b"Entities:\n  - Entity: 7\n    ScriptComponent:\n      Class: Hall.Actor\n"
                  b"      ScriptFields:\n        - {Name: Speed, Type: Float, Value: 2}\n")
        scene.write_bytes(source)
        field = ["Entities", {"Entity": "7"}, "ScriptComponent", "ScriptFields", {"Name": "Speed"}, "Name"]
        edit = dict(asset="assets/Hall.redflag", field=field, before="Speed", after="WalkSpeed")
        with self.assertRaisesRegex(ValueError, "Name"):
            asset_changes.propose(self.project, "更改脚本字段名", [edit])
        self.assertEqual(scene.read_bytes(), source)
        self.assertFalse(self.root.exists())

    def test_edit_reference_with_same_key(self):
        # 节点的 ID 用来定位，Target 里的 ID 只是它引用的目标。
        field = ["Nodes", {"ID": "a"}, "Target", "ID"]
        edit = dict(asset="assets/tree.yaml", field=field, before="b", after="a")
        change = asset_changes.propose(self.project, "修改目标", [edit])["id"]
        asset_changes.apply(self.project, change)
        self.assertEqual(self.tree.read_bytes(), self.original.replace(b"{ID: b}", b'{ID: "a"}'))
        asset_changes.apply(self.project, change, undo=True)
        self.assertEqual(self.tree.read_bytes(), self.original)

    def test_engine_references_survive_alternate_selectors(self):
        # 另一列当前恰好也能选中同一行，游戏里的连线和脚本仍然依赖原编号和字段名。
        cases = [
            ("unit.tree.yaml", "Nodes: [{ID: 4, Action: gather}]", ["Nodes", {"Action": "gather"}, "ID"], 4, 5),
            ("unit.npc.yaml", "Intents: [{Key: give, Item: kit}]", ["Intents", {"Item": "kit"}, "Key"], "give", "take"),
            ("unit.redflag", "Entities: [{Entity: 7, ScriptComponent: {ScriptFields: [{Name: Speed, Type: Float}]}}]",
             ["Entities", {"Entity": "7"}, "ScriptComponent", "ScriptFields", {"Type": "Float"}, "Name"], "Speed", "Rate"),
        ]
        for name, text, field, before, after in cases:
            with self.subTest(name=name):
                path = self.tree.with_name(name)
                path.write_bytes(text.encode())
                edit = dict(asset="assets/" + name, field=field, before=before, after=after)
                with self.assertRaisesRegex(ValueError, field[-1]):
                    asset_changes.propose(self.project, "修改编号", [edit])
                self.assertEqual(path.read_bytes(), text.encode())

    def test_undo_after_author_reorders_nodes(self):
        first = b"  - {ID: a, Name: 'left'}\n"
        second = b"  - {ID: b, Name: right}\n"
        self.tree.write_bytes(b"Nodes:\n" + first + second)
        edits = [dict(asset="assets/tree.yaml", field=["Nodes", {"ID": key}, "Name"], before=name, after="middle")
                 for key, name in (("a", "left"), ("b", "right"))]
        change = asset_changes.propose(self.project, "同时改两个名字", edits)["id"]
        asset_changes.apply(self.project, change)
        _, a, b = self.tree.read_bytes().splitlines(keepends=True)
        self.tree.write_bytes(b"Nodes:\n" + b + a + b"# author\n")
        asset_changes.apply(self.project, change, undo=True)
        self.assertEqual(self.tree.read_bytes(), b"Nodes:\n" + second + first + b"# author\n")

    def test_legacy_rename_rejected_before_apply(self):
        # 旧版已经保存了这份提案，作者升级后才点击应用。
        path = self.root / "legacy/change.json"
        path.parent.mkdir(parents=True)
        write_json(path, dict(id="legacy", state="proposed", operations=[self.rename]))
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "ID"):
            asset_changes.apply(self.project, "legacy")
        self.assertEqual(self.tree.read_bytes(), self.original)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse((self.root / "pending.json").exists())

    def test_undo_legacy_duplicate_id(self):
        # 旧版把第二个文件的 a 改成了 b。撤销时两个 b 都可能是原来的节点。
        folder = self.root / "legacy"
        folder.mkdir(parents=True)
        ui = self.tree.with_name("ui.yaml")
        font = dict(asset="assets/ui.yaml", field=["Font"], before=12, after=26)
        write_json(folder / "change.json", dict(id="legacy", state="applied",
                   operations=[font, self.rename], base={}))
        duplicate = self.original.replace(b"ID: a", b'ID: "b"')
        for index, (old, new) in enumerate([(b"Font: 12\n", b"Font: 26\n"), (self.original, duplicate)]):
            (folder / f"{index}.before").write_bytes(old)
            (folder / f"{index}.after").write_bytes(new)

        ui.write_bytes(b"Font: 26\n# author\n")
        self.tree.write_bytes(duplicate + b"# edited\n")
        with self.assertRaisesRegex(ValueError, "1.before"):
            asset_changes.apply(self.project, "legacy", undo=True)
        self.assertEqual(self.tree.read_bytes(), duplicate + b"# edited\n")
        self.assertEqual(ui.read_bytes(), b"Font: 26\n# author\n")
        self.assertEqual(read_json(folder / "change.json")["state"], "applied")

        self.tree.write_bytes(duplicate)
        # 只有 .after 一致还不够。不能让掉包的原文覆盖未参与这次修改的内容。
        (folder / "1.before").write_bytes(self.original + b"# unrelated\n")
        with self.assertRaisesRegex(ValueError, "1.before"):
            asset_changes.apply(self.project, "legacy", undo=True)
        self.assertEqual(self.tree.read_bytes(), duplicate)
        (folder / "1.before").write_bytes(self.original)
        asset_changes.apply(self.project, "legacy", undo=True)
        self.assertEqual(self.tree.read_bytes(), self.original)
        self.assertEqual(ui.read_bytes(), b"Font: 12\n# author\n")
        self.assertEqual(read_json(folder / "change.json")["state"], "undone")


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

    def test_record_replaced_during_save(self):
        self.undo()
        path = self.folder / "change.json"
        other = dict(read_json(path), state="applied", intent="另一项修改")
        save = asset_changes.replace_bytes

        def replace(file, old, new):
            save(file, old, new)
            if file == self.b:
                write_json(path, other)

        with patch.object(asset_changes, "replace_bytes", replace), self.assertRaisesRegex(ValueError, "修改记录已更新"):
            asset_changes.apply(self.project, self.change)
        self.assertEqual(read_json(path), other)
        self.check_files(self.original, "applied")

    def test_read_only_history(self):
        # 同名记录按编号区分。查看列表时不应恢复未完成的写入。
        other = self.root / "other"
        other.mkdir()
        write_json(other / "change.json", dict(read_json(self.folder / "change.json"), id="other", trial="run"))
        bad = self.root / "wrong"
        bad.mkdir()
        write_json(bad / "change.json", read_json(self.folder / "change.json"))
        journal = self.root / "pending.json"
        journal.write_bytes(b"{}")

        first = asset_changes.list_changes(self.project, 0, 1)
        second = asset_changes.list_changes(self.project, 1, 2)
        rows = {item["id"]: item for item in first["changes"] + second["changes"]}
        self.assertEqual(first["total"], 3)
        self.assertEqual(rows["other"]["trial"], "run")
        self.assertEqual(rows[self.change]["state"], "applied")
        self.assertIn("error", rows["wrong"])
        with self.assertRaisesRegex(ValueError, "编号"):
            asset_changes.get_change(self.project, "wrong")
        self.assertEqual(journal.read_bytes(), b"{}")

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
