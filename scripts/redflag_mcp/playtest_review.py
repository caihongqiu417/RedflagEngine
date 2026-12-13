"""核对两次开局用的场景，把实际试玩结果写进 Forge 的创作审查。"""
import hashlib
import json
from pathlib import Path
import shutil

from asset_changes import change_folder
from playtest import read_json, run_folder, writer_lock
from playtest_metrics import assess, load_profile


def checked_run(project, name):
    folder = run_folder(project, name)
    session = read_json(folder / "session.json")
    if session.get("session") != name or not session.get("scene"):
        raise ValueError(f"试玩 {name} 的编号或场景记录不完整。")
    status = read_json(folder / "status.json")
    if status.get("state") not in ("stopped", "ended", "exited"):
        raise ValueError(f"试玩 {name} 仍在记录，请结束后再发布。")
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


def checked_change(project, change_id, scene, runs):
    # 应用、撤销和读取快照共用同一把锁。解析整局帧记录时，让作者继续编辑。
    folder = change_folder(project, change_id)
    with writer_lock(folder.parent):
        change = read_json(folder / "change.json")
        if change["state"] != "applied" or (folder.parent / "pending.json").exists():
            raise ValueError("请先完成资产修改并确认已应用。")
        # 快照按资产在提案中首次出现的顺序编号。同一文件的多个字段共用一份。
        assets = list(dict.fromkeys(Path(op["asset"]).as_posix() for op in change["operations"]))
        if scene not in assets:
            raise ValueError("这次修改没有包含试玩场景，无法核对场景版本。")
        index = assets.index(scene)
        for (run, session), suffix in zip(runs, ("before", "after")):
            with (folder / f"{index}.{suffix}").open("rb") as file:
                digest = hashlib.file_digest(file, "sha256").hexdigest()
            if session["scene"] != scene or session.get("scene_sha256") != digest:
                raise ValueError(f"试玩 {run.name} 的场景版本与修改记录不符，请核对两局的先后顺序。")
        if runs[0][1]["scene_sha256"] == runs[1][1]["scene_sha256"]:
            raise ValueError("两份场景内容相同，无法区分修改前后。")
    return change


def describe_edit(op, scene, profile):
    field = op["field"]
    unit = next((spec.get("unit", "") for spec in profile.get("editable", {}).values()
                 if spec["asset"] == op["asset"] and spec["field"] == field), "")
    # 脚本字段常以 {Name: WalkSpeed} / Value 结尾，面板显示实体编号和真正的字段名。
    parts = [str(next(iter(part.values()))) for part in field if isinstance(part, dict)]
    if not (len(field) > 1 and field[-1] == "Value" and isinstance(field[-2], dict) and "Name" in field[-2]):
        parts.append(field[-1])
    name = " / ".join(parts)
    source = "场景版本已核对" if Path(op["asset"]).as_posix() == scene else "随提案修改，需另查运行效果"
    return dict(name=op["asset"], change=f"{name}  {op['before']} → {op['after']} {unit}（{source}）")


def collect(project, stage, request):
    keys = ("change", "baseline", "session", "profile")
    if not isinstance(request, dict) or any(not isinstance(request.get(k), str) or not request[k] for k in keys):
        raise ValueError("请提供 change、baseline、session 和 profile。")
    if request["baseline"] == request["session"]:
        raise ValueError("请选择两次不同的试玩。")

    runs = [checked_run(project, request[key]) for key in ("baseline", "session")]
    scene = runs[0][1]["scene"]
    change = checked_change(project, request["change"], scene, runs)
    profile = load_profile(project, request["profile"])
    record = dict(title=change["intent"], intent=f"{Path(scene).stem} · 两局按 {request['profile']} 复测。",
                  systems=[describe_edit(op, scene, profile) for op in change["operations"]], steps=[], evidence=[])

    for (run, session), key, label in zip(runs, ("baseline", "session"), ("修改前", "修改后")):
        result = assess(run, profile)
        if result["from"] is None:
            raise ValueError(f"试玩 {run.name} 缺少逐帧记录。")
        moves = result["measured_moves_m"]
        movement = f"第一次移动操作的位移为 {moves[0]:.2f} 米。" if moves else ""
        events = "".join(f"{name} 发生 {result['events'].get(name, 0)} 次。" for name in profile.get("finish_events", []))
        record["steps"].append(dict(action=f"{label} · {run.name}", expect=movement + events + outcome(result)))

        receipt = dict(change=change["id"], operations=change["operations"], scene=scene, scene_sha256=session["scene_sha256"],
                       profile=request["profile"], rules=profile, assessment=result)
        process = run / "process.json"
        if process.exists():
            receipt["exe_sha256"] = read_json(process).get("exe_sha256")
        add_evidence(record, stage, run, key, label, receipt)
    return record
