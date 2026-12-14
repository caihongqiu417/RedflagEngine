"""把两局游戏实际加载的资产、操作和结果放在 Forge 里对照。"""
import hashlib
import json
from pathlib import Path
import shutil

from asset_changes import change_folder
from playtest import read_json, run_folder, writer_lock
from playtest_metrics import assess, load_profile


def loaded_assets(folder):
    path = folder / "loaded-assets.jsonl"
    if not path.is_file():
        return {}  # 早期版本只在启动前记录场景。

    versions = {}
    with path.open(encoding="utf8") as stream:
        for line in stream:
            row = json.loads(line)
            name, digest = row.get("asset"), row.get("sha256")
            if not name or not digest:
                raise ValueError(f"试玩 {folder.name} 缺少资产名称或版本。")
            if name in versions and versions[name] != digest:
                raise ValueError(f"试玩 {folder.name} 加载过多个版本的 {name}，请固定版本再试一次。")
            versions[name] = digest
    return versions


def checked_run(project, name):
    folder = run_folder(project, name)
    session = read_json(folder / "session.json")
    scene = session.get("scene")
    if session.get("session") != name or not scene or not session.get("scene_sha256"):
        raise ValueError(f"试玩 {name} 的编号或场景记录不完整。")
    status = read_json(folder / "status.json")
    if status.get("state") not in ("stopped", "ended", "exited"):
        raise ValueError(f"试玩 {name} 仍在记录，请结束后再发布。")
    if status.get("scene") and (project / status["scene"]).resolve() != (project / scene).resolve():
        raise ValueError(f"试玩 {name} 运行的场景与开局记录不符。")
    # 异常退出时，录屏工具只知道最后一次截图的帧号。
    if status["state"] == "stopped":
        session["last_frame"] = status.get("seq")

    loaded = loaded_assets(folder)
    if loaded and loaded.get(scene) != session["scene_sha256"]:
        raise ValueError(f"试玩 {name} 实际加载的场景与启动前的文件不符。")
    session["loaded_assets"] = loaded
    return folder, session


def outcome(result):
    if result["findings"]:
        first = result["findings"][0]
        reason = {
            "no_progress": "移动距离不足",
            "movement_interrupted": "移动期间有人接管",
            "transition_not_observed": "未观察到预期事件",
            "missing_channel": "缺少必要的记录",
        }.get(first["kind"], first["kind"])
        return f"发现 {len(result['findings'])} 项问题，首项为{reason}（第 {first['start']} 至 {first['end']} 帧）。"
    if result["verdict"] == "observed":
        return "仅记录了过程，配置中没有验收条件。"
    return "满足本次配置中的检查条件。"


def add_evidence(record, stage, run, key, label, receipt):
    file = stage / f"{key}.json"
    file.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    record["evidence"].append(dict(label=f"{label} · 试玩评测", file=file.name))

    # 画面只作回放索引，保留采集跨度，避免把一张图当成某一帧的精确结果。
    pictures = receipt["assessment"]["screens"]
    if not pictures:
        return
    shot = pictures[-1]
    source = (run / shot["file"]).resolve()
    if not source.is_relative_to(run) or source.suffix.lower() not in (".jpg", ".jpeg", ".png"):
        raise ValueError("请检查这局试玩的画面路径和格式。")
    picture = stage / f"{key}{source.suffix}"
    shutil.copyfile(source, picture)
    record["evidence"].append(dict(label=f"{label} · 第 {shot['seq']} 至 {shot['seq_end']} 帧", file=picture.name))


def checked_version(run, session, name, snapshot):
    actual = session["scene_sha256"] if name == session["scene"] else session["loaded_assets"].get(name)
    if not actual:
        raise ValueError(f"试玩 {run.name} 没有 {name} 的加载记录，请在游戏里使用这份资产后复测。")
    with snapshot.open("rb") as file:
        expected = hashlib.file_digest(file, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"试玩 {run.name} 的 {name} 与修改记录不符，请核对两局的先后顺序。")
    return actual


def checked_change(project, change_id, runs):
    before, after = (session for _, session in runs)
    scene = before["scene"]
    if after["scene"] != scene:
        raise ValueError("请选择同一个场景的两次试玩。")

    # 应用、撤销和读取快照共用同一把锁。解析整局帧记录时，让作者继续编辑。
    folder = change_folder(project, change_id)
    with writer_lock(folder.parent):
        change = read_json(folder / "change.json")
        if change["id"] != change_id or change["state"] != "applied" or (folder.parent / "pending.json").exists():
            raise ValueError("请先完成资产修改并确认已应用。")

        # base 按快照编号保存已经合并的文件路径。多个字段可共用同一份快照。
        assets = change["base"]
        if scene not in assets and before["scene_sha256"] != after["scene_sha256"]:
            raise ValueError("这次没有修改场景，但两局使用了不同的场景版本。")

        legacy = not before["loaded_assets"] and not after["loaded_assets"]
        different = False
        for index, name in enumerate(assets):
            if legacy and scene in assets and name != scene:
                continue  # 旧局的其他字段只展示提案，面板上标出尚未核对。

            old = checked_version(*runs[0], name, folder / f"{index}.before")
            new = checked_version(*runs[1], name, folder / f"{index}.after")
            if old != new:
                different = True
        if not different:
            raise ValueError("两次试玩的资产内容相同，无法区分修改前后。")
    return change


def describe_edit(op, scene, loaded, profile):
    field = op["field"]
    unit = next((spec.get("unit", "") for spec in profile.get("editable", {}).values()
                 if spec["asset"] == op["asset"] and spec["field"] == field), "")
    # 脚本字段常以 {Name: WalkSpeed} / Value 结尾，面板显示实体编号和真正的字段名。
    parts = [str(next(iter(part.values()))) for part in field if isinstance(part, dict)]
    if not (len(field) > 1 and field[-1] == "Value" and isinstance(field[-2], dict) and "Name" in field[-2]):
        parts.append(field[-1])
    name = " / ".join(parts)
    asset = Path(op["asset"]).as_posix()
    if asset in loaded:
        source = "两局加载的版本已核对"
    elif asset == scene:
        source = "已核对开局前的文件"
    else:
        source = "旧记录未核对此项"
    value = f"{op['after']} {unit}".rstrip()
    return dict(name=op["asset"], change=f"{name}  {op['before']} → {value}（{source}）")


def collect(project, stage, request):
    keys = ("change", "baseline", "session", "profile")
    if not isinstance(request, dict) or any(not isinstance(request.get(k), str) or not request[k] for k in keys):
        raise ValueError("请提供 change、baseline、session 和 profile。")
    if request["baseline"] == request["session"]:
        raise ValueError("请选择两次不同的试玩。")

    runs = [checked_run(project, request[key]) for key in ("baseline", "session")]
    scene = runs[0][1]["scene"]
    change = checked_change(project, request["change"], runs)
    loaded = runs[0][1]["loaded_assets"].keys() & runs[1][1]["loaded_assets"].keys()
    profile = load_profile(project, request["profile"])
    record = dict(title=change["intent"], intent=f"{Path(scene).stem} · 两局按 {request['profile']} 复测。",
                  systems=[describe_edit(op, scene, loaded, profile) for op in change["operations"]], steps=[], evidence=[])

    for (run, session), key, label in zip(runs, ("baseline", "session"), ("修改前", "修改后")):
        result = assess(run, profile)
        if result["from"] is None:
            raise ValueError(f"试玩 {run.name} 缺少逐帧记录。")
        if session.get("last_frame") is not None and result["to"] != session["last_frame"]:
            raise ValueError(f"试玩 {run.name} 最后一帧与结束记录不符，请检查逐帧文件是否完整。")
        # 提案可能改了同伴，但试玩配置测的是玩家。直接写出实际观测的角色。
        actor = result["actor_name"] or "实体"
        subject = f"{actor}（{result['actor']}）"
        moves = result["measured_moves_m"]
        movement = f"{subject}第一次移动了 {moves[0]:.2f} 米。" if moves else f"本局观察{subject}。"
        events = "".join(f"{name} 发生 {result['events'].get(name, 0)} 次。" for name in profile.get("finish_events", []))
        record["steps"].append(dict(action=f"{label} · {run.name}", expect=movement + events + outcome(result)))

        receipt = dict(change=change["id"], operations=change["operations"], scene=scene, scene_sha256=session["scene_sha256"],
                       loaded_assets=session["loaded_assets"], profile=request["profile"], rules=profile, assessment=result)
        process = run / "process.json"
        if process.exists():
            receipt["exe_sha256"] = read_json(process).get("exe_sha256")
        add_evidence(record, stage, run, key, label, receipt)
    return record
