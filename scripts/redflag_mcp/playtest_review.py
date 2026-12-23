"""在 Forge 回看一局中的重复操作，或对照一次资产修改前后的两局。"""
import csv
import hashlib
import json
from pathlib import Path
import shutil

from PIL import Image

from asset_changes import change_folder, check_version, get_change
from playtest import read_json, run_folder, writer_lock
from playtest_choices import feedback_ref, save_choices
from playtest_metrics import assess, load_profile, rows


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
    if result.get("asset_errors"):
        return f"第 {result['asset_errors'][0]['seq']} 帧有脚本没能读取资产。请先核对项目文件，再调参复测。"
    if result.get("rejected_inputs"):
        ack = result["rejected_inputs"][0]
        reason = {"unknown_key": "没有这个按键", "stale_generation": "操作权已经变更",
                  "human_controls_game": "玩家已接管", "invalid_command": "命令格式有误"}
        message = reason.get(ack["reason"], ack["reason"])
        return f"第 {ack['seq']} 帧，游戏拒绝了编号 {ack['id']} 的命令（{message}）。请核对回执后重新试玩。"
    if result["findings"]:
        first = result["findings"][0]
        if first["kind"] == "no_progress":
            return describe_move(first)
        if first["kind"] == "hud_change_not_observed":
            if "before_s" in first and max(first["before_s"], first["after_s"]) > first["within_s"]:
                return (f"{first['event']} 前一张图从事件前 {first['before_s']:.2f} 秒开始采集，"
                        f"后一张图在事件后 {first['after_s']:.2f} 秒采完。请补录事件前后各 {first['within_s']:g} 秒内的画面。")
            return f"缺少 {first['event']} 前后可以对照的 {first['text']} 实拍，请核对事件和截图时间。"
        if first["kind"] == "hud_change_too_small":
            return (f"第 {first['seq']} 帧发生 {first['event']}。{first['text']} 的灰度变化只有 "
                    f"{first['delta']:.2f}，低于 {first['min_delta']:g}。请对照事件前后的局部。")
        if first["kind"] == "route_speed" and len(result["findings"]) == 1:
            route = result["route"]
            return "速度高于目标范围。" if route["speed_mps"] > route["target_mps"] else "速度低于目标范围。"
        if first["kind"] == "hud_too_small":
            return (f"第 {first['start']} 帧的 {first['text']} 只有 {first['height_px']} 像素高，"
                    f"要求至少 {first['minimum_px']} 像素。")
        if first["kind"] == "hud_not_observed":
            return f"没有拍到位置明确的 {first['text']}，请在提示出现时补录。"
        reason = {
            "unfinished_transition": "没有观察到后续事件",
            "movement_interrupted": "移动期间有人接管",
            "transition_not_observed": "未观察到预期事件",
            "finish_not_observed": "没等到试玩目标事件",
            "observation_incomplete": "记录结束时仍未看到约定的事件",
            "late_transition": "两次事件之间的等待超过设定时间",
            "missing_channel": "缺少必要的记录",
            "missing_actor": "角色的位置记录不完整",
            "position_jump": "相邻两帧的移动距离过大",
            "timeline_break": "时间或帧号不连续",
            "route_left": "角色离开了指定路段",
            "route_clock": "缺少连续的游戏时间，请重新录制",
            "route_not_observed": "没有走完整段路",
            "route_speed": "速度超出目标范围",
            "speech_missing": "没有找到该角色的语音请求",
            "speech_failed": "语音请求失败",
            "speech_cancelled": "播放前已取消",
            "speech_sequence": "语音播放记录的顺序不符",
            "speech_unconfirmed": "未能确认播放设备读到了有声采样",
            "speech_recording": "录音内容与设备记录不符",
            "speech_incomplete": "未能确认整句播完",
        }.get(first["kind"], first["kind"])
        return f"发现 {len(result['findings'])} 项问题，首项为{reason}（第 {first['start']} 至 {first['end']} 帧）。"
    if result["verdict"] == "observed":
        return "仅记录了过程，配置中没有验收条件。"
    heights = "".join(f"{name} 在截图中最小为 {s['height_px']} 像素高。"
                      for name, s in result.get("hud_heights", {}).items())
    changes = result.get("hud_changes")
    if changes:
        smallest = min(changes, key=lambda item: item["delta"])
        heights += f"对照 {len(changes)} 次事件，提示区域的灰度变化最小为 {smallest['delta']:.2f}。"
    return heights + "满足本次配置中的检查条件。"


def save_route(run, path, route):
    # 包含越线前后各一帧，方便复算角色经过起点和终点的时刻。
    with path.open("w", encoding="utf8", newline="") as file:
        table = csv.writer(file)
        table.writerow(["seq", "seconds", "game_seconds", "id", "x", "y", "z"])
        for frame in rows(run / "frames.jsonl"):
            if frame["seq"] < route["from"]:
                continue
            if frame["seq"] > route["to"]:
                break
            actor = next(a for a in frame["actors"] if str(a["id"]) == route["actor"])
            table.writerow([frame["seq"], frame["seconds"], frame["game_seconds"], actor["id"], *actor["position"]])


def save_receipt(record, stage, run, key, label, receipt, event_images):
    file = stage / f"{key}.json"
    file.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    record["evidence"].append(dict(label=f"{label} · 试玩评测", file=file.name))

    result = receipt["assessment"]
    pictures = {p["seq"]: p for p in result["screens"]}

    # 连续两条提示长度可以不同。事件前后保存同一区域，让开发者看出文字究竟变了多少。
    for index, change in enumerate(result.get("hud_changes", []), 1):
        if "delta" not in change:
            continue
        for side, when in (("before", "前"), ("after", "后")):
            stem = f"{key}-event-{index}-{side}"
            title = f"{label} · {change['event']} {when} · {change['text']}"
            event_images.append(save_detail(record, stage, run, stem, title, pictures[change[side]], change["region"]))

    # 保留测得最小字高的那张图，即使结束时这行字已经消失。
    for index, (name, sample) in enumerate(result.get("hud_heights", {}).items(), 1):
        stem = f"{key}-hud-{index}"
        title = f"{label} · {name} 高 {sample['height_px']} 像素"
        detail = save_detail(record, stage, run, stem, title, pictures[sample["seq"]], sample["region"])
        record["evidence"].append(detail)


def save_detail(record, stage, run, stem, title, shot, region):
    picture = save_picture(record, stage, run, stem, title, shot)
    local = stage / f"{stem}-detail.png"
    x, y, width, height = region
    with Image.open(picture) as image:
        image.crop((x, y, x + width, y + height)).save(local)
    return dict(label=title + " · 局部", file=local.name)


def save_picture(record, stage, run, key, label, shot):
    source = (run / shot["file"]).resolve()
    if not source.is_relative_to(run) or source.suffix.lower() not in (".jpg", ".jpeg", ".png"):
        raise ValueError("请检查这局试玩的画面路径和格式。")
    picture = stage / f"{key}{source.suffix}"
    shutil.copyfile(source, picture)
    record["evidence"].append(dict(label=f"{label} · 第 {shot['seq']} 至 {shot['seq_end']} 帧", file=picture.name))
    return picture


def add_evidence(record, stage, run, key, label, receipt, event_images):
    save_receipt(record, stage, run, key, label, receipt, event_images)
    pictures = receipt["assessment"]["screens"]
    route = receipt["assessment"].get("route")
    if route:
        trace = stage / f"{key}.csv"
        save_route(run, trace, route)
        record["evidence"].append(dict(label=f"{label} · {route['actor_name']}的逐帧位置", file=trace.name))
        # 优先显示走到路段中间时的画面。没有拍到时保留位置记录。
        center = (route["from"] + route["to"]) / 2
        pictures = [p for p in pictures if p["seq"] <= route["to"] and p["seq_end"] >= route["from"]]
    if not pictures:
        return
    shot = min(pictures, key=lambda p: abs((p["seq"] + p["seq_end"]) / 2 - center)) if route else pictures[-1]
    save_picture(record, stage, run, key, label, shot)


def checked_version(run, session, name, snapshot):
    actual = session["scene_sha256"] if name == session["scene"] else session["loaded_assets"].get(name)
    if not actual:
        raise ValueError(f"试玩 {run.name} 没有 {name} 的加载记录，请在游戏里使用这份资产后复测。")
    with snapshot.open("rb") as file:
        expected = hashlib.file_digest(file, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"试玩 {run.name} 的 {name} 与修改记录不符，请核对两局的先后顺序。")
    return actual


def checked_change(project, change_id, runs, version):
    before, after = (session for _, session in runs)
    scene = before["scene"]
    if after["scene"] != scene:
        raise ValueError("请选择同一个场景的两次试玩。")

    # 应用、撤销和读取快照共用同一把锁。解析整局帧记录时，让作者继续编辑。
    folder = change_folder(project, change_id)
    with writer_lock(folder.parent):
        change = get_change(project, change_id)
        check_version(change["version"], version)
        if change["state"] != "applied" or (folder.parent / "pending.json").exists():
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
    before = "空字符串" if op["before"] == "" else op["before"]
    value = "空字符串" if op["after"] == "" else f"{op['after']} {unit}".rstrip()
    return dict(name=op["asset"], change=f"{name}  {before} → {value}（{source}）")


def describe_finish(result, profile):
    event = result.get("finish_event")
    if event:
        source = f"，来自实体 {event['entity']}" if event["entity"] is not None else ""
        return f"第 {event['seq']} 帧记录到 {event['kind']}{source}。"
    names = " 或 ".join(profile.get("finish_events", []))
    return f"还没记录到 {names}。请继续试玩并核对游戏事件。" if names else ""


def describe_result(result, profile):
    if "speech_lines" in result:
        checked = result["speech_lines"]
        count = sum(not line["problem"] for line in checked)
        rule = profile["checks"]["speech"]
        label = "已整句播完" if rule.get("finish") else "已开始出声"
        audio = f"角色 {rule['actor']} 的 {len(checked)} 条语音中，{count} 条{label}。" if checked else ""
    else:
        failures = result["audio_events"].get("failed", 0)
        audio = f"另有 {failures} 次语音请求失败。" if failures else ""

    summary = describe_finish(result, profile)
    if not summary or result["finish_event"] or len(result["findings"]) > 1:
        summary += outcome(result)
    summary += audio
    route = result.get("route")
    if route:
        return (f"{route['actor_name'] or '实体'}（{route['actor']}）第 {route['from']} 至 {route['to']} 帧，"
                f"走了 {route['distance_m']:.2f} 米，游戏用时 {route['game_seconds']:.3f} 秒，"
                f"平均每秒 {route['speed_mps']:.2f} 米。" + summary)
    if "route" in result:
        return f"观察实体 {profile['checks']['route']['actor']}。" + summary

    # 提案可能改了同伴，但试玩配置测的是玩家。直接写出实际观测的角色。
    subject = f"{result['actor_name'] or '实体'}（{result['actor']}）"
    moves = result["measured_moves_m"]
    movement = f"{subject}第一次移动了 {moves[0]:.2f} 米。" if moves else f"本局观察{subject}。"
    return movement + summary


def comparison_issue(before, after, edited):
    if not before.get("exe_sha256") or before["exe_sha256"] != after.get("exe_sha256"):
        return "build_changed"

    # 新路线可能多加载一个房间。只比较两局都用过、且本次没有修改的文件。
    old, new = before["loaded_assets"], after["loaded_assets"]
    for name in (old.keys() & new.keys()) - set(edited):
        if old[name] != new[name]:
            return "asset_changed"


def checked_assessment(run, session, profile, previous=None, *, collect_actions=False):
    result = assess(run, profile, previous, collect_actions=collect_actions)
    if result["from"] is None:
        raise ValueError(f"试玩 {run.name} 缺少逐帧记录。")
    if session.get("last_frame") is not None and result["to"] != session["last_frame"]:
        raise ValueError(f"试玩 {run.name} 最后一帧与结束记录不符，请检查逐帧文件是否完整。")
    # 游戏解析命令时的错误原文可能包含本机路径，完整回执只留在原局。
    for ack in result["rejected_inputs"]:
        ack.pop("detail", None)
    return result


#========== 单局操作回看 ==========

def describe_probe(probe, choices):
    first, second = probe["attempts"]
    verb = "按住" if first["op"] == "hold" else "点按"
    source = "模型" if all(s["input"] in choices for s in probe["attempts"]) else ""
    action = f"第 {first['from'] + 1} 至 {second['to']} 帧，{source}连续两次{verb} {first['key']}"
    text = "角色的位置和其他已记录的属性都没变，也没收到相关事件。"
    alternative = probe["alternative"]
    if not alternative:
        return dict(action=action, expect=text + "这段记录里没有换键后的对照。")

    changes = []
    if alternative["peak_m"]:
        changes.append(f"角色最远离开起点 {alternative['peak_m']:.3g} 米")
    if alternative["state_changed"]:
        changes.append("角色属性有变化")
    if alternative["events"]:
        changes.append("游戏记录了 " + "、".join(alternative["events"]))
    source = "模型" if alternative["input"] in choices else ""
    text += f"第 {alternative['from'] + 1} 至 {alternative['to']} 帧，{source}改按 {alternative['key']}，"
    return dict(action=action, expect=text + ("，".join(changes) if changes else "仍未观察到变化") + "。")


def describe_move(issue):
    return (f"第 {issue['start']} 至 {issue['end']} 帧，{issue['action']} 的起点和终点相距 "
            f"{issue['metres']:.3g} 米，配置要求至少 {issue['minimum_m']:g} 米。")


def save_move_pictures(record, stage, run, result, issue):
    # 用同一种动作对照两次位置。只选整张图都在操作期间采集的画面。
    repeats = [step for step in result["redundant_inputs"]
               if step["action"] == issue["action"] and step["to"] <= issue["start"]]
    spans = []
    if repeats:
        last = max(repeats, key=lambda step: step["to"])
        spans.append(("repeat", "到达后原地重试", last["from"], last["to"]))
    spans.append(("move", "位移不足", issue["start"], issue["end"]))

    for key, label, start, end in spans:
        shot = next((p for p in reversed(result["screens"]) if start < p["seq"] <= p["seq_end"] <= end), None)
        if shot:
            save_picture(record, stage, run, key, label, shot)
        elif key == "move":
            record["systems"][0]["change"] += "这段操作期间没有采集到完整画面。"


def collect_probes(project, stage, request):
    run, session = checked_run(project, request["session"])
    profile = load_profile(project, request["profile"])
    result = checked_assessment(run, session, profile, collect_actions=True)
    if any(issue["kind"] == "timeline_break" for issue in result["findings"]):
        raise ValueError(f"试玩 {run.name} 的帧号或时间不连续，无法核对连续操作。")

    probes = result["probes"]
    move = next((issue for issue in result["findings"] if issue["kind"] == "no_progress"), None)
    missing = next((issue for issue in result["findings"] if issue["kind"] == "missing_actor"), None)
    scene = Path(session["scene"])
    subject = f"{result['actor_name'] or '实体'}（{result['actor']}）"
    summary = f"有 {len(probes)} 段重复操作可回看。请结合画面判断角色当时能否行动。"
    title = f"{scene.stem} · 操作回看"
    # 先指出需要补测的记录，以免把按键被拒或角色消失误判为走速太低。
    check = None
    if result.get("asset_errors"):
        title = f"{scene.stem} · 脚本读取资产失败"
        summary = outcome(result)
        check = "核对脚本使用的资产"
    elif result["rejected_inputs"]:
        title = f"{scene.stem} · 命令被拒绝"
        summary = outcome(result)
        check = "核对游戏回执"
    elif missing:
        title = f"{scene.stem} · 位置记录不完整"
        summary = f"第 {missing['start']} 至 {missing['end']} 帧缺少角色 {missing['actor']} 的部分位置，请补测。"
        check = "核对角色的位置"
    elif move:
        title = f"{scene.stem} · 位移不足"
        summary = describe_move(move)

    record = dict(title=title, intent=f"试玩 {run.name}，观察{subject}。",
                  systems=[dict(name="角色和输入", change=summary)], steps=[], evidence=[])
    # 外部工具和本机模型都是 agent。只有能对应到模型选择的按键，才在窗口标明由模型发起。
    choices = {s["input"]: {"input": s["input"], "choice": s["choice"], "image_seq": s.get("image_seq")}
               for s in rows(run / "decisions.jsonl") if s.get("input") and str(s.get("actor")) == result["actor"]}
    record["steps"] = [describe_probe(probe, choices) for probe in probes[:3]]
    if check:
        record["steps"].insert(0, dict(action=check, expect=summary))
    elif move:
        key = profile.get("actions", {}).get(move["action"], {}).get("key", move["action"])
        record["steps"].insert(0, dict(action=f"核对 {key} 的起止位置", expect="对照画面和按键记录，检查角色是否仍在目标旁。"))
    elif not probes:
        record["steps"].append(dict(action="核对连续操作", expect="没有找到连续两次操作都未观察到变化的片段。"))

    # 留下原局编号以便追查。开发者批注、语音内容和启动参数只随原始试玩保存。
    assessment = {key: result[key] for key in ("session", "actor", "actor_name", "from", "to", "status", "verdict",
                                               "channels", "frame_ms", "events", "probes")}
    assessment["findings"] = [{k: v for k, v in issue.items() if k != "file"} for issue in result["findings"]]
    if result["rejected_inputs"]:
        assessment["rejected_inputs"] = result["rejected_inputs"]
    if result["measured_moves_m"]:
        assessment["measured_moves_m"] = result["measured_moves_m"]
        assessment["redundant_inputs"] = result["redundant_inputs"]
    if "finish_event" in result:
        record["systems"].append(dict(name="试玩目标", change=describe_finish(result, profile)))
    for field in ("finish_event", "hud_heights", "hud_changes"):
        if field in result:
            assessment[field] = result[field]
    if "hud_changes" in result:
        record["systems"].append(dict(name="事件前后的提示", change=outcome(result)))
    pictures = result["screens"]
    assessment["screens"] = [dict(p, file=(run / p["file"]).resolve().relative_to(run).as_posix()) for p in pictures]
    receipt = dict(scene=(project / scene).resolve().relative_to(project.resolve()).as_posix(),
                   scene_sha256=session["scene_sha256"], profile=Path(request["profile"]).name,
                   model_choices=list(choices.values()), assessment=assessment)
    process = run / "process.json"
    if process.exists():
        receipt["exe_sha256"] = read_json(process).get("exe_sha256")
    event_images = []
    save_receipt(record, stage, run, "session", "本局", receipt, event_images)
    record["evidence"][:0] = event_images
    decisions = save_choices(run, stage, session, result, record["evidence"])
    if decisions:
        annotated = any(step.get("feedback") for step in decisions)
        if not check:
            page = "批注与操作" if annotated else "操作对照"
            record["title"] = f"{scene.stem} · {page}"
        if annotated and not probes and not move and not check:
            record["steps"] = [dict(action="在操作对照中选择一步", expect="核对随请求发送的批注编号，再看游戏收到的按键和实际结果。")]
        ids = "、".join(str(d["input"]) for d in decisions)
        record["systems"].append(dict(name="模型选择", change=f"在“操作对照”逐步查看。输入编号为 {ids}。"))
        return record

    if not pictures:
        record["systems"][0]["change"] += "本局没有可用的实拍画面。"
        return record
    if move:
        save_move_pictures(record, stage, run, result, move)
        if not probes:
            return record
    if not probes:
        save_picture(record, stage, run, "session", "本局最后一张实拍", pictures[-1])
        return record

    # 操作的起始帧记录按键前的状态。截图可能跨几帧，同一张图只展示一次。
    probe = probes[0]
    first, second = probe["attempts"]
    end = (probe["alternative"] or second)["to"]
    shown = set()
    for key, target in (("start", first["from"] + 1), ("end", end)):
        shot = min(pictures, key=lambda p: (max(0, p["seq"] - target, target - p["seq_end"]),
                                            abs(p["seq"] + p["seq_end"] - 2 * target)))
        if shot["file"] not in shown:
            save_picture(record, stage, run, key, f"离第 {target} 帧最近的实拍", shot)
            shown.add(shot["file"])
    return record


#========== 回看发布与两局对照 ==========

def collect(project, stage, request):
    keys = {"session", "profile"}
    if not isinstance(request, dict) or any(not isinstance(request.get(k), str) or not request[k] for k in keys):
        raise ValueError("请提供 session 和 profile。")
    if set(request) == keys:
        return collect_probes(project, stage, request)
    if set(request) - keys - {"change", "baseline", "attempt", "version"} or any(
            not isinstance(request.get(k), str) or not request[k] for k in ("change", "baseline")):
        raise ValueError("两局对照请同时提供 change、baseline、session 和 profile。")
    if request["baseline"] == request["session"]:
        raise ValueError("请选择两次不同的试玩。")

    runs = [checked_run(project, request[key]) for key in ("baseline", "session")]
    scene = runs[0][1]["scene"]
    change = checked_change(project, request["change"], runs, request.get("version"))
    loaded = runs[0][1]["loaded_assets"].keys() & runs[1][1]["loaded_assets"].keys()
    profile = load_profile(project, request["profile"])
    record = dict(title=change["intent"], intent=f"{scene} · 两局按 {request['profile']} 复测。",
                  systems=[describe_edit(op, scene, loaded, profile) for op in change["operations"]], steps=[], evidence=[])

    route = profile.get("checks", {}).get("route")
    if route:
        record["intent"] += f"目标速度为每秒 {route['speed_mps']:g} 米，允许相差 {route['tolerance_mps']:g} 米/秒。"

    previous = None
    original = None
    event_images = []
    for (run, session), key, label in zip(runs, ("baseline", "session"), ("修改前", "修改后")):
        result = checked_assessment(run, session, profile, previous)
        previous = result
        record["steps"].append(dict(action=f"{label} · {run.name}", expect=describe_result(result, profile)))
        result["feedback"] = [feedback_ref(note) for note in result["feedback"]]

        receipt = dict(change=change["id"], operations=change["operations"], scene=scene, scene_sha256=session["scene_sha256"],
                       loaded_assets=session["loaded_assets"], profile=request["profile"], rules=profile, assessment=result)
        process = run / "process.json"
        if process.exists():
            receipt["exe_sha256"] = read_json(process).get("exe_sha256")
        if key == "baseline":
            original = receipt
        elif "attempt" in request:
            receipt["comparison_issue"] = comparison_issue(original, receipt, change["base"])
        add_evidence(record, stage, run, key, label, receipt, event_images)

    # Forge 的图片页每行两张。把事件前后的局部排在一起，完整场景图留在后面。
    record["evidence"][:0] = event_images
    if "attempt" in request:
        result_text = "通过检查" if result["verdict"] == "met_checks" else "未通过检查"
        if result.get("asset_errors"):
            result_text = "脚本读取资产失败，需补测"
        if receipt["comparison_issue"]:
            result_text = "其他文件有变化，需补测"
        record["title"] = f"{Path(scene).stem} · 第 {request['attempt']} 次 · {result_text}"
        record["intent"] += " " + change["intent"]
    return record
