"""按字段审查、保存和撤销一次创作修改。每次只替换选中的值，保留作者在其他位置的修改。"""
from collections import defaultdict
import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from ruamel.yaml import YAML, YAMLError
from ruamel.yaml.nodes import MappingNode, ScalarNode, SequenceNode

import component_fields
from playtest import read_json, write_json, writer_lock
from project import PROJECT


def project_file(project, name):
    path = (project / name).resolve()
    if not path.is_relative_to(project / "assets") or path.suffix.lower() not in (".redflag",".yaml",".yml",".json") or not path.is_file():
        raise ValueError(f"请选择当前项目中已有的场景或配置资产：{name}")
    return path


def shared_nodes(tree):
    seen, shared = set(), set()
    stack = [tree]
    while stack:
        node = stack.pop()
        if id(node) in seen:
            shared.add(id(node))
            continue
        seen.add(id(node))
        if isinstance(node, MappingNode):
            stack.extend(v for _, v in node.value)
        elif isinstance(node, SequenceNode):
            stack.extend(node.value)
    return shared


def selected_node(tree, route, shared):
    node = tree
    if not route:
        raise ValueError("请选择要修改的字段。")
    for part in route:
        if isinstance(node,MappingNode) and isinstance(part,str):
            node = next((v for k,v in node.value if k.value == part),None)
        elif isinstance(node,SequenceNode) and isinstance(part,dict) and len(part) == 1:
            # 场景实体、候选和行为树节点可以被作者重新排序，依照 Entity、Key、ID 等稳定字段查找。
            key,value = next(iter(part.items()))
            rows = [row for row in node.value if isinstance(row,MappingNode) and
                    any(k.value == key and v.value == str(value) for k,v in row.value)]
            node = rows[0] if len(rows) == 1 else None
        else:
            node = None
        if node is None:
            raise ValueError(f"找不到唯一字段 {part}。请重新读取资产。")
        if id(node) in shared:
            raise ValueError("这个值通过 YAML 别名被多个位置引用，请先为要单独修改的实体保存独立值。")
    return node


def selected(tree, route):
    node = selected_node(tree, route, ())
    if not isinstance(node, ScalarNode):
        raise ValueError("请选择一个文字、数字或开关字段。")
    return node


def same_value(a, b):
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_value(x, y) for x, y in zip(a, b))
    if type(a) in (int, float) and type(b) in (int, float):
        return a == b
    return type(a) is type(b) and a == b


def replace_value(text, node, current, value, shared):
    if same_value(current, value):
        return text
    if isinstance(node, SequenceNode) and isinstance(value, list) and len(node.value) == len(value):
        # 逐个替换向量坐标，保留三个坐标之间原有的换行与注释。
        for child, before, number in reversed(list(zip(node.value, current, value))):
            if id(child) in shared:
                raise ValueError("这个向量的坐标被其他字段引用，请先分开保存。")
            text = replace_value(text, child, before, number, shared)
        return text
    if not isinstance(node, ScalarNode) or isinstance(value, (dict, list)):
        raise ValueError("请选择一个标量或一个已登记的向量字段。")
    start, end = node.start_mark.index, node.end_mark.index
    replacement = json.dumps(value, ensure_ascii=False, allow_nan=False)
    if text[start:end].endswith("\n"):
        replacement += "\r\n" if text[start:end].endswith("\r\n") else "\n"
    return text[:start] + replacement + text[end:]


def insert_optional(text, parent, key, value):
    if not parent.value:
        # 空的 YAML 映射写作 {}，把新字段放在右括号前，保留文件其余空白和注释。
        at = parent.end_mark.index - 1
        return text[:at] + key + ": " + json.dumps(value, allow_nan=False) + text[at:]
    first = parent.value[0][0].start_mark
    newline = "\r\n" if "\r\n" in text else "\n"
    separator = ", " if parent.flow_style else newline + " " * first.column
    entry = key + ": " + json.dumps(value, allow_nan=False) + separator
    return text[:first.index] + entry + text[first.index:]


def remove_optional(text, parent, key):
    name, value = next((k, v) for k, v in parent.value if k.value == key)
    start, end = name.start_mark.index, value.end_mark.index
    if parent.flow_style:
        comma = re.match(r"[ \t]*,[ \t]?", text[end:])
        if comma:
            end += comma.end()
        else:
            comma = re.search(r",[ \t]*$", text[:start])
            if not comma:
                raise ValueError("这项的排版已手动修改，请检查后撤销。")
            start = comma.start()
    else:
        line = text.rfind("\n", 0, start) + 1
        newline = re.match(r"[ \t]*\r?\n", text[end:])
        if text[line:start].strip() or not newline:
            raise ValueError("这项的同一行还有手工内容，请检查后撤销。")
        start, end = line, end + newline.end()
    return text[:start] + text[end:]


def check_script_edit(tree, shared, op, value, proposing):
    route = op["field"]
    script = selected_node(tree, route[:3] + ["Class"], shared).value
    entry = selected_node(tree, route[:-1], shared)
    kind = next(v.value for k, v in entry.value if k.value == "Type")
    if op.get("script", script) != script or op.get("script_type", kind) != kind:
        raise ValueError("这个实体的脚本或字段类型已变，请重新读取场景。")

    if proposing:
        op["script"] = script
        op["script_type"] = kind
    if kind in ("Float", "Vector3"):
        component_fields.check_script_value(kind, str(route[-2]), value)


def rewrite(path, contents, operations, reverse, proposing):
    text = contents.decode("utf8")
    yaml = YAML(typ="safe")
    specs = component_fields.component_types() if path.suffix == ".redflag" else {}
    checked = set()
    for op in operations:
        field = op["field"]
        expected, value = (op["after"], op["before"]) if reverse else (op["before"], op["after"])
        tree = yaml.compose(text)
        shared = shared_nodes(tree)
        scene_field = len(field) >= 4 and field[0] == "Entities" and isinstance(field[1], dict)
        spec = specs.get(field[2]) if scene_field and isinstance(field[2], str) else None

        # 一份旧场景可能使用引擎的缺省字段。撤销时要恢复省略，保留以后改默认值的含义。
        if spec:
            if len(field) != 4 or set(field[1]) != {"Entity"}:
                raise ValueError("请用实体编号和完整字段名选择组件字段。")
            key = field[3]
            info = next((item for item in spec["fields"] if item["name"] == key), None)
            if info is None:
                raise ValueError(f"{spec['name']} 没有登记 {key}。")
            component_fields.check_value(value, info)
            checked.add((str(field[1]["Entity"]), spec["name"]))
            parent = selected_node(tree, field[:3], shared)
            present = any(k.value == key for k, _ in parent.value)
            if not reverse and "before_absent" in op and op["before_absent"] != (not present):
                raise ValueError(f"{key} 的保存状态已改变，请重新读取场景。")
            if proposing and info.get("optional") and not present:
                op["before_absent"] = True
            if op.get("before_absent") and not reverse:
                if not info.get("optional") or not same_value(component_fields.defaults(spec["name"])[key], expected):
                    raise ValueError(f"{key} 的默认值或保存状态已改变，请重新读取场景。")
                text = insert_optional(text, parent, key, value)
                continue

        script_value = scene_field and field[2:4] == ["ScriptComponent", "ScriptFields"] and field[-1] == "Value"
        if script_value:
            check_script_edit(tree, shared, op, value, proposing)
        node = selected_node(tree, field, shared)
        current = yaml.constructor.construct_object(node, deep=True)
        if not same_value(current, expected):
            raise ValueError(f"{path.name} 的 {field} 已改变，当前值为 {current!r}。")
        if reverse and spec and op.get("before_absent"):
            text = remove_optional(text, parent, key)
        else:
            if isinstance(value, list) and not (spec or script_value):
                raise ValueError("请选择一个文字、数字、开关或反射向量字段。")
            text = replace_value(text, node, current, value, shared)

    # 半径和总长允许一起改，所以每个组件按这批修改最终得到的形状检查。
    document = json.loads(text) if path.suffix == ".json" else yaml.load(text)
    for entity, name in checked:
        values = component_fields.saved_fields(component_fields.find_entity(document, entity), name)
        component_fields.validate(specs[name], values)
    return text.encode("utf8")


#========== 列表定位与撤销 ==========

def identifies_item(path, field):
    # 用 ID 找到节点后，撤销还要用同一个 ID。节点下的 Target.ID 是另一层的引用。
    if len(field) < 2 or not isinstance(field[-2], dict) or not isinstance(field[-1], str):
        return False
    key = field[-1]
    if key in field[-2]:
        return True

    # 即使按动作名找到了节点，行为树的连线仍然按编号找它。
    if path.name.endswith((".tree.yaml", ".tree.yml")):
        return field[:-2] == ["Nodes"] and key == "ID"
    if path.name.endswith((".npc.yaml", ".npc.yml")):
        return field[:-2] == ["Intents"] and key == "Key"
    if path.suffix == ".redflag" and field[0] == "Entities":
        if len(field) == 3:
            return key == "Entity"
        return len(field) == 6 and field[2:4] == ["ScriptComponent", "ScriptFields"] and key == "Name"
    return False


def _edits_by_file(project, operations):
    files = defaultdict(list)
    for op in operations:
        files[project_file(project, op["asset"])].append(op)
    return files


def prepare(project, operations, *, proposing=False, undo_folder=None):
    if not operations:
        raise ValueError("这次修改没有字段。")
    reverse = undo_folder is not None
    files = _edits_by_file(project, reversed(operations) if reverse else operations)
    result = {}
    for path, edits in files.items():
        source = path.read_bytes()
        identity = next((op["field"] for op in edits if identifies_item(path, op["field"])), None)
        if identity is None:
            result[path] = (source, rewrite(path, source, edits, reverse, proposing))
            continue

        if not reverse:
            raise ValueError(f"{path.name} 的 {identity[-1]} 用来识别列表项。请保留这个字段，修改同一项的其他内容。")

        # 旧版可能已改掉编号，甚至造成重号。只有原操作能完整重现当前文件，才可恢复原文。
        index = list(_edits_by_file(project, operations)).index(path)
        original = (undo_folder / f"{index}.before").read_bytes()
        applied = (undo_folder / f"{index}.after").read_bytes()
        if source != applied or rewrite(path, original, reversed(edits), False, False) != source:
            raise ValueError(f"{path.name} 的 {identity[-1]} 曾被改动，文件又有变化。请核对修改记录中的 {index}.before 和 {index}.after。")
        result[path] = (source, original)
    return result


#========== 查看修改记录 ==========

def change_folder(project, change):
    root = project / "captures/changes"
    folder = (root / change).resolve()
    path = folder / "change.json"
    if folder.parent != root or folder.name != change or path.is_symlink() or not path.is_file():
        raise ValueError("这个项目中找不到这次修改。")
    return folder


def _read_record(folder):
    # 版本和字段来自同一次读取。只把版本交给调用者，不写进 change.json。
    data = (folder / "change.json").read_bytes()
    record = json.loads(data)
    if not isinstance(record, dict) or record.get("id") != folder.name:
        raise ValueError("修改记录的编号与目录不符，请核对 change.json。")
    return record, hashlib.sha256(data).hexdigest()


def get_change(project, change):
    record, version = _read_record(change_folder(project, change))
    return dict(record, version=version)


def list_changes(project, offset=0, limit=10):
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("offset 从 0 开始，每次可以查看 1 到 100 条修改。")
    paths = (project / "captures/changes").glob("*/change.json")
    recent = sorted(paths, key=lambda p: (p.lstat().st_mtime_ns, p.parent.name), reverse=True)
    items = []
    for path in recent[offset:offset + limit]:
        change = path.parent.name
        try:
            record = get_change(project, change)
            item = dict(id=change, intent=record["intent"], state=record["state"])
            for key in ("trial", "verified_by"):
                if key in record:
                    item[key] = record[key]
            items.append(item)
        except (OSError, ValueError, KeyError):
            items.append(dict(id=change, error="无法读取这份修改记录。"))
    return dict(changes=items, total=len(recent))


def check_version(current, expected):
    if expected is not None and current != expected:
        raise ValueError("修改记录已更新。请重新查看原值和新值，再决定是否应用或撤销。")


#========== 提出与保存修改 ==========

def propose(project, intent, operations):
    if not intent.strip():
        raise ValueError("请填写修改意图。")
    operations = [dict(op) for op in operations]
    revisions = prepare(project,operations,proposing=True)
    key = uuid4().hex
    folder = project / "captures/changes" / key
    folder.mkdir(parents=True)
    record = {"id":key,"intent":intent,"state":"proposed","operations":operations,"base":{
        p.relative_to(project).as_posix():hashlib.sha256(old).hexdigest() for p,(old,_) in revisions.items()}}
    data = write_json(folder / "change.json", record)
    return dict(record, version=hashlib.sha256(data).hexdigest())


def _save_change(folder, version, record):
    path = folder / "change.json"
    # Forge 读记录时，Windows 可能暂时不允许替换文件。尝试次数和间隔沿用 PlaytestSession。
    attempts = 8
    for attempt in range(1, attempts + 1):
        # 写资产和等待阅读器释放文件期间，作者都可能改过提案。
        check_version(hashlib.sha256(path.read_bytes()).hexdigest(), version)
        try:
            data = write_json(path, record)
            return dict(record, version=hashlib.sha256(data).hexdigest())
        except PermissionError as error:
            if error.filename2 != str(path) or getattr(error, "winerror", None) not in (5, 32):
                raise
            if attempt == attempts:
                raise PermissionError(
                    f"无法保存修改记录 change.json（WinError {error.winerror}）。请检查文件是否只读或仍被其他程序占用。"
                ) from error

        # 只重试这份记录，不能重新写一遍场景。等待期间改过的记录也要保留。
        time.sleep(0.001)


def replace_bytes(path, previous, data):
    with NamedTemporaryFile(dir=path.parent,delete=False) as out:
        temporary = Path(out.name)
        out.write(data)
    try:
        if path.read_bytes() != previous:
            raise ValueError(f"{path.name} 在保存过程中被另一个作者修改。")
        os.replace(temporary,path)
    finally:
        temporary.unlink(missing_ok=True)


def recover(project, root, *, aborted=False):
    journal = root/"pending.json"
    if not journal.exists():
        return
    job = read_json(journal)
    folder = change_folder(project,job["id"])
    # 记录已提交、随后程序才退出的情况只需清理日志。否则逐个恢复已写入的文件。
    if aborted or read_json(folder/"change.json")["state"] != job["next"]:
        # 旧日志的两个方向都使用修改目录里的编号文件。
        if job.get("undo_files"):
            folder = folder / "undo"
        for i,name in reversed(list(enumerate(job["assets"][:job["attempted"]]))):
            path = project_file(project,name)
            before = (folder/f"{i}.before").read_bytes()
            after = (folder/f"{i}.after").read_bytes()
            current = path.read_bytes()
            if current == after:
                replace_bytes(path,after,before)
            elif current != before:
                raise ValueError(f"{name} 在未结束的保存中又被修改。已保留现场，请对照 {folder} 中的两份文件。")
    journal.unlink()


def _restore_text(before, rewritten, edits):
    # 其他行有手工修改时不能整份还原。按字段找回原来的引号，即使列表已经换过顺序。
    yaml = YAML(typ="safe")
    original = before.decode("utf8")
    text = rewritten.decode("utf8")
    old_tree = yaml.compose(original)
    new_tree = yaml.compose(text)
    replacements = {}
    for edit in edits:
        if not isinstance(edit["before"], str):
            continue
        old = selected(old_tree, edit["field"])
        new = selected(new_tree, edit["field"])
        if old.tag != new.tag or old.value != new.value or old.style == new.style:
            continue
        if old.start_mark.line == old.end_mark.line:
            spelling = original[old.start_mark.index:old.end_mark.index]
            replacements[new.start_mark.index] = (new.end_mark.index, spelling)

    for start in sorted(replacements, reverse=True):
        end, spelling = replacements[start]
        text = text[:start] + spelling + text[end:]

    # 作者可能改过行内列表的写法。保留旧引号不能改变解析出的内容。
    if replacements and yaml.load(text) == yaml.load(rewritten):
        return text.encode("utf8")
    return rewritten


def _restore_format(project, folder, record, revisions):
    # 旧版撤销失败后，快照可能已按撤销顺序写入，且前后对调。两个方向各按首次遇到的文件编号。
    undo_indices = {path: i for i, path in enumerate(revisions)}
    files = _edits_by_file(project, record["operations"])
    for i, (path, edits) in enumerate(files.items()):
        current, rewritten = revisions[path]
        j = undo_indices[path]
        for applied, original in ((f"{i}.after", f"{i}.before"), (f"{j}.before", f"{j}.after")):
            if current != (folder / applied).read_bytes():
                continue
            before = (folder / original).read_bytes()

            # 互换值时，另一个文件的内容可能恰好等于按字段撤销的结果。
            # 若它与提案原文不同，继续找旧版撤销留下的原排版。
            if before == rewritten:
                name = path.relative_to(project).as_posix()
                if hashlib.sha256(before).hexdigest() == record["base"].get(name):
                    break
                continue

            # 两个文件的内容可能相同。只有原文按本文件的操作能重现当前字节，才沿用原排版。
            try:
                if rewrite(path, before, edits, False, False) == current:
                    revisions[path] = (current, before)
                    break
            except ValueError:
                continue
        else:
            if path.suffix != ".json" and any(isinstance(edit["before"], str) for edit in edits):
                try:
                    before = (folder / f"{i}.before").read_bytes()
                    revisions[path] = (current, _restore_text(before, rewritten, edits))
                except (ValueError, YAMLError):
                    # 旧快照没有对应字段或原写法已不适用，沿用核对过的字段值。
                    continue


#========== 复测中的修改 ==========

def pending_trials(project):
    # 和 Forge 读取同一份修改记录。只有自动写入且还没确认的提案才需要恢复。
    trials = []
    for path in (project / "captures/changes").glob("*/change.json"):
        record = read_json(path)
        if record.get("trial") and record["state"] == "applied":
            trials.append(dict(change=path.parent.name, baseline=record["trial"], assets=list(record["base"])))
    return trials


def check_trial(record, baseline):
    # 同一编号可能被作者撤销后又手动应用。即使字段值相同，也不能再替作者撤销。
    if record.get("trial") != baseline or record["state"] != "applied":
        raise ValueError("作者已处理这次试改，请重新试玩。")


def check_interrupted_trial(project, folder, record):
    # 进程退出后，内存中的版本已经丢失。只撤销能从当时的原文重现的操作。
    files = _edits_by_file(project, record["operations"])
    names = [path.relative_to(project).as_posix() for path in files]
    if names != list(record["base"]):
        raise ValueError("试改涉及的文件已变化，请先核对资产修改。")
    for index, (path, edits) in enumerate(files.items()):
        before = (folder / f"{index}.before").read_bytes()
        after = (folder / f"{index}.after").read_bytes()
        try:
            matches = rewrite(path, before, edits, False, False) == after
        except ValueError:
            matches = False
        if not matches:
            raise ValueError(f"{path.name} 的修改记录与当时写入的内容不一致，请先核对资产修改。")


def confirm_trial(project, change, baseline, review, *, published, version=None):
    import creation_reviews

    folder = change_folder(project, change)
    with writer_lock(folder.parent):
        recover(project, folder.parent)
        record, current = _read_record(folder)
        check_trial(record, baseline)
        check_version(current, version)
        for index, name in enumerate(record["base"]):
            if project_file(project, name).read_bytes() != (folder / f"{index}.after").read_bytes():
                raise ValueError(f"复测期间 {name} 又被修改，请核对作者的编辑。")

        # 等待资产写入锁期间，截图或轨迹可能被换过。确认之前再核对一次。
        creation_reviews.check_publication(project, review, published)

        # 复测结果与试改标记一起更新。进程在这一步之后退出，重开时也会保留通过的修改。
        confirmed = dict(record, verified_by=review)
        del confirmed["trial"]
        _save_change(folder, current, confirmed)


#========== 应用与撤销 ==========

def apply(project, change, undo=False, *, version=None, tested=None, trial=None):
    root = project / "captures/changes"
    folder = change_folder(project,change)
    with writer_lock(root):
        recover(project,root)
        record, current = _read_record(folder)
        next_state = "undone" if undo else "applied"
        if undo and trial is not None:
            check_trial(record, trial)
            if version is None:
                check_interrupted_trial(project, folder, record)
        # 作者已经处理过的提案不能再交给自动复测，否则失败时会撤掉作者的修改。
        if tested is not None and record["state"] != "proposed":
            raise ValueError("这份提案已被处理，请重新试玩。")
        check_version(current, version)
        if record["state"] == next_state:
            return dict(record, version=current)
        if undo and record["state"] != "applied":
            raise ValueError("这次修改还没有应用。")
        revisions = prepare(project, record["operations"], undo_folder=folder if undo else None)
        # 自动复测要能与原局逐个文件对照。手动应用仍可合并作者改过的其他字段。
        if tested is not None:
            for path, (source, _) in revisions.items():
                name = path.relative_to(project).as_posix()
                if tested.get(name) != hashlib.sha256(source).hexdigest():
                    raise ValueError(f"原局未读取当前版本的 {name}。请保留作者的修改并重新试玩。")
        snapshots = folder
        if undo:
            _restore_format(project, folder, record, revisions)
            # 撤销回滚要保留当前的手工修改，重试仍要读到应用时的原文。
            snapshots = folder / "undo"
            snapshots.mkdir(exist_ok=True)

        names = []
        for i,(path,(old,new)) in enumerate(revisions.items()):
            names.append(path.relative_to(project).as_posix())
            (snapshots/f"{i}.before").write_bytes(old)
            (snapshots/f"{i}.after").write_bytes(new)
        pending = {"id":change,"next":next_state,"assets":names,"attempted":0}
        if undo:
            pending["undo_files"] = True
        write_json(root/"pending.json",pending)
        try:
            for i,(path,(old,new)) in enumerate(revisions.items()):
                if path.read_bytes() != old:
                    raise ValueError(f"{path.name} 在本次保存期间被另一个作者修改。")
                pending["attempted"] = i+1
                write_json(root/"pending.json",pending)
                replace_bytes(path,old,new)
            updated = dict(record, state=next_state)
            if undo:
                updated.pop("trial", None)
                updated.pop("verified_by", None)
            elif trial is not None:
                updated["trial"] = trial
            saved = _save_change(folder, current, updated)
        except Exception:
            # 其他客户端刚写入的记录可能恰巧也是“已应用”。本次保存失败，仍须还原刚写的资产。
            recover(project, root, aborted=True)
            raise
        recover(project, root)
        return saved


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cmd = cli.add_subparsers(dest="operation",required=True)
    apply_cli = cmd.add_parser("apply")
    apply_cli.add_argument("--project",type=Path,default=PROJECT)
    apply_cli.add_argument("--change",required=True)
    apply_cli.add_argument("--undo",action="store_true")
    options = cli.parse_args()
    print(json.dumps(apply(options.project.resolve(),options.change,options.undo),ensure_ascii=False))
