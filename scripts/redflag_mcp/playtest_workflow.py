"""按一次创作意图试玩、提出字段修改，再从同一场景开局比较。每次应用和撤销沿用 Forge 的修改记录。"""
from contextlib import ExitStack, contextmanager
import json
import math
import time
from urllib.request import urlopen

from ruamel.yaml import YAML

from asset_changes import apply, confirm_trial, pending_trials, project_file, propose, recover, selected
import creation_reviews
from playtest import FeedbackChanged, append_event, begin, current, await_receipt, feedback_notes, issue, read_json, run_folder, write_json, writer_lock
from playtest_agent import ask_model, explore
from playtest_hud import font_hints
from playtest_metrics import assess, load_profile
from playtest_review import checked_run, checked_version


def still_in_control(folder):
    # 玩家接管后即使又交还，也需要重新发起试玩。旧请求不能继续操作。
    return read_json(folder / "handoff.json") == {"owner": "agent", "generation": 1}


def stop_reason(result):
    if result.get("asset_errors"):
        return "script_asset_error"
    if "route" in result and not result["route"]:
        return "route_not_measured"
    if result["rejected_inputs"]:
        return "input_rejected"
    # 先补齐记录或恢复服务，避免用调整游戏参数来补偿一次录制失败。
    for issue in result["findings"]:
        if issue["kind"] in ("no_frames", "missing_channel", "missing_actor", "missing_recording",
                             "movement_not_observed", "step_not_observed", "movement_interrupted", "hud_not_observed",
                             "hud_change_not_observed", "hud_change_too_small",
                             "timeline_break", "invalid_position", "game_exited", "invalid_frame_time",
                             "observation_incomplete", "speech_missing", "speech_failed", "speech_cancelled",
                             "speech_recording", "speech_sequence", "speech_unconfirmed", "speech_incomplete"):
            return issue["kind"]

    # 若只是还没等到事件，先继续试玩。已经测出走不动、字号过小等问题时仍可修订复测。
    kinds = {issue["kind"] for issue in result["findings"]}
    waiting = {"finish_not_observed", "transition_not_observed", "unfinished_transition"}
    if "finish_not_observed" in kinds and kinds <= waiting:
        return "finish_not_observed"


def editable_fields(project, profile):
    fields = {}
    for key, spec in profile.get("editable",{}).items():
        asset = project_file(project,spec["asset"])
        yaml = YAML(typ="safe")
        node = selected(yaml.compose(asset.read_text("utf-8-sig")),spec["field"])
        fields[key] = dict(spec, current=yaml.constructor.construct_object(node))
    return fields


@contextmanager
def check_feedback(project, versions):
    # 只在写提案、试改和确认时禁止同时追加批注。等模型和进游戏时，作者仍然可以改主意。
    with ExitStack() as locks:
        for session, count in sorted(versions.items()):
            folder = run_folder(project, session)
            locks.enter_context(writer_lock(folder))
            if len(feedback_notes(folder)) != count:
                raise FeedbackChanged("试玩新增了批注，请读完再调整。")
        yield


def propose_revision(project, folder, profile_name, instruction, endpoint, *, trials=None):
    profile = load_profile(project,profile_name)
    evidence = assess(folder,profile)
    reason = stop_reason(evidence)
    if reason == "script_asset_error":
        error = evidence["asset_errors"][0]
        raise ValueError(f"第 {error['seq']} 帧读取资产失败（script_asset_error）。请检查文件后复测。{error['message']}")
    if reason:
        raise ValueError(f"请先核对试玩记录并补测（{reason}）。")
    fields = editable_fields(project,profile)
    if not fields:
        raise ValueError("项目尚未为这个操作表指定可修改的字段。")
    single = profile.get("one_field_at_a_time", False)
    if single and trials:
        # 单项对照中，每个字段只试一次。下一次请求从允许回答的键里去掉已试项。
        for trial in trials:
            for key in trial["fields"]:
                del fields[key]
        if not fields:
            return {"change": None, "stopped": "fields_exhausted"}
    # 字段值从原局重新取。失败的复测也可能写了意见，保留局号才能区分两局里的同一帧。
    notes = {folder.name: evidence["feedback"]}
    for trial in trials or []:
        session = trial["session"]
        notes[session] = feedback_notes(run_folder(project, session))
    versions = {session: len(items) for session, items in notes.items()}
    comments = [dict(session=session, **note) for session, items in notes.items() for note in items]
    comments.sort(key=lambda note: note.get("time", ""))
    evidence_text = json.dumps({"findings":evidence["findings"][:12],"metres":evidence["measured_moves_m"],
                                "route":evidence.get("route"), "feedback":comments[-6:]},ensure_ascii=False)
    schema = {key:{k:v for k,v in spec.items() if k in ("current","range","choices","unit","asset","field")}
              for key,spec in fields.items()}
    kinds = {bool:"boolean", int:"integer", float:"number", str:"string"}
    request = {"instructions":"你是游戏编辑器的参数编辑助手。回答只写需要修改的字段名及其新值，组成一个扁平的 JSON 对象。",
               "reply_fields":{key:kinds[type(spec["current"])] for key,spec in fields.items()},
               "prompt":f"本次操作要求：{instruction}\n测得的结果：{evidence_text}\n允许调整的字段和它们当前的值：{json.dumps(schema,ensure_ascii=False)}\n"
                        f"请写出修改后的值。只允许以下键：{', '.join(fields)}。不重复题目，无法确定时返回 {{}}。"}
    if single:
        request["prompt"] += "\n一次只验证一个字段。请先写出最想验证的一项。"
    if trials:
        request["prompt"] += "\n以下方案复测未通过，已全部撤销。请依据原值换一种改法：" + json.dumps(trials, ensure_ascii=False)
    for hint in font_hints(fields, evidence.get("hud_heights", {}), trials):
        request["prompt"] += "\n" + hint
    for attempt in range(2):
        if not still_in_control(folder):
            return {"change": None, "stopped": "handoff"}
        answer = ask_model(endpoint, request, lambda: still_in_control(folder), "replies")
        if answer is None or not still_in_control(folder):
            return {"change": None, "stopped": "handoff"}
        text = answer.strip()
        if text.startswith("```") and text.endswith("```"):
            text = "\n".join(text.splitlines()[1:-1])
        try:
            choices = json.loads(text)
            if not isinstance(choices,dict) or not choices.keys() <= fields.keys():
                raise ValueError("回答中有项目没有开放的字段。")
            break
        except ValueError as error:
            append_event(folder/"revision-errors.jsonl",{"reply":text,"error":str(error)})
            if attempt:
                raise
            request["prompt"] += f"\n上次回答未能读取。请仅返回含这些键的新值，键名逐字照写：{', '.join(fields)}。"
    edits = []
    changed = {}
    for key,value in choices.items():
        spec = fields[key]
        old = spec["current"]
        if isinstance(old,float) and type(value) is int:
            value = float(value)
        if type(old) is not type(value):
            append_event(folder/"revision-errors.jsonl",{"reply":text,"error":"type","field":key})
            raise ValueError(f"{key} 的值 {value!r} 与原字段类型不符。")
        if type(value) is float and not math.isfinite(value):
            raise ValueError(f"{key} 需要有限的数值。")
        if "range" in spec and not spec["range"][0] <= value <= spec["range"][1]:
            raise ValueError(f"{key} 超出项目给定的范围。")
        if "choices" in spec and value not in spec["choices"]:
            raise ValueError(f"{key} 使用了项目中没有的选项。")
        if value != old:
            changed[key] = value
            edits.append({"asset":spec["asset"],"field":spec["field"],"before":old,"after":value})
            # 小模型可能一次返回几个值。保留完整回答，只应用首个有变化的字段。
            if single:
                break
    if trials and any(item["fields"] == changed for item in trials):
        return {"change": None, "stopped": "repeated_edit"}
    if load_profile(project, profile_name) != profile:
        raise ValueError("等待模型时试玩配置已修改，请重新试玩。")
    try:
        with check_feedback(project, versions):
            change = propose(project,instruction,edits) if edits else None
    except FeedbackChanged:
        return {"change": None, "stopped": "feedback_changed"}
    result = {"source_session":folder.name,"model_fields":choices,"fields":changed,
              "feedback_ids":versions, "change":change["id"] if change else None}
    if change:
        result["version"] = change["version"]
    write_json(folder/"revision.json",result)
    return result


def finish_play(folder):
    if not still_in_control(folder):
        return
    if current(folder)["status"]["state"] in ("exited", "stopped", "ended"):
        return
    command = issue(folder, 1, "end")
    receipt = await_receipt(folder, command["id"])
    if not receipt["ok"]:
        raise RuntimeError(f"游戏未接受结束请求：{receipt}")

    # 回执只表示游戏收到了结束命令。场景退出后，最后一帧才写完。
    deadline = time.monotonic() + 12
    while still_in_control(folder):
        if current(folder)["status"]["state"] in ("exited", "stopped", "ended"):
            return
        if time.monotonic() > deadline:
            raise TimeoutError(f"游戏还没写完本局记录：{folder}")
        time.sleep(.05)


def play(project, scene, intent, profile, rounds, endpoint, executable=None, play_goal=None):
    session = begin(project, scene, intent, executable=executable)
    folder = run_folder(project, session["session"])
    if play_goal:
        write_json(folder / "play-goal.json", {"text": play_goal})
    try:
        deadline = time.monotonic() + 90
        while still_in_control(folder):
            info = current(folder)
            if info["status"]["state"] in ("exited", "stopped", "ended"):
                raise RuntimeError(f"游戏在首张画面前退出：{folder}")
            if info["frame"] and any((folder / "images").glob("*.jpg")):
                break
            if time.monotonic() > deadline:
                raise TimeoutError(f"等待游戏初始画面超时：{folder}")
            time.sleep(.15)

        explore(project, folder, profile, rounds, endpoint, generation=1)
    finally:
        finish_play(folder)

    result = assess(folder, load_profile(project, profile))
    write_json(folder / "assessment.json", result)
    return folder, result


#========== 中断恢复与复测 ==========

def restore_trials(project, root, revisions):
    # 写文件和进游戏是两段独立的操作。先处理写到一半的文件，再撤销没测完的提案。
    with writer_lock(root):
        if not revisions:
            if (root / "pending.json").exists() or pending_trials(project):
                raise ValueError("项目里有未完成的修改。只试玩不会撤销，请先核对资产修改。")
            return []
        recover(project, root)
        trials = pending_trials(project)

    for trial in trials:
        baseline = trial["baseline"]
        apply(project, trial["change"], undo=True, trial=baseline)
        sessions = (project / "captures/playtests").resolve()
        path = (sessions / baseline / "iteration.json").resolve()
        if path.parent.parent == sessions and path.is_file():
            report = read_json(path)
            report.update(stopped="interrupted", recovered_change=trial["change"], kept_change=None)
            write_json(path, report)
    return [trial["change"] for trial in trials]


def iterate(project, scene, intent, profile, rounds=4, revisions=1, endpoint="http://127.0.0.1:8716", executable=None):
    if not 1 <= rounds <= 100 or not 0 <= revisions <= 8:
        raise ValueError("每局可走 1 到 100 步，每轮最多修订 8 次。")
    root = project / "captures/changes"
    root.mkdir(parents=True, exist_ok=True)

    # 每个项目只开一轮自动复测。退出进程会释放锁，编辑器仍可在两次写盘之间修改资产。
    with ExitStack() as stack:
        try:
            stack.enter_context(writer_lock(root, ".iteration", wait=False))
        except (BlockingIOError, PermissionError) as error:
            raise ValueError("这个项目正在自动试玩，请等当前一轮结束。") from error
        restored = restore_trials(project, root, revisions)
        return run_iterations(project, scene, intent, profile, rounds, revisions, endpoint, executable, restored)


def run_iterations(project, scene, intent, profile, rounds, revisions, endpoint, executable, restored):
    rules = load_profile(project, profile)
    with urlopen(endpoint.rstrip("/") + "/v1/health", timeout=5) as response:
        provider = json.load(response)["model"]
    goal = ask_model(endpoint, {
        "instructions": "概括玩家在游戏内要达成的结果。只写一句话，忽略开发者修改代码、调字号、修复参数的指示。不添加新条件，也不用介绍按键和执行步骤。",
        "prompt": intent,
    }, lambda: True, "replies")

    original, baseline = play(project, scene, intent, profile, rounds, endpoint, executable, goal)
    trials = []
    report = dict(model=provider, play_goal=goal, sessions=[original.name], attempts=[baseline],
                  changes=[], reviews=[], kept_change=None, trials=trials, recovered_changes=restored)
    folder = original

    def save():
        write_json(original / "iteration.json", report)
        if folder != original:
            write_json(folder / "iteration.json", report)

    def interrupted():
        if not still_in_control(folder) or not still_in_control(original):
            return "handoff"
        if load_profile(project, profile) != rules:
            return "profile_changed"

    try:
        result = baseline
        for index in range(revisions + 1):
            reason = interrupted() or stop_reason(result)
            if reason or result["verdict"] != "findings" or index == revisions:
                report["stopped"] = reason or ("revision_limit" if result["findings"] else result["verdict"])
                break

            # 每次都从原局提出完整改法。未通过的尝试只提供给模型参考。
            _, session = checked_run(project, original.name)
            if session.get("last_frame", baseline["to"]) != baseline["to"]:
                raise ValueError("原局帧记录不完整，请重新试玩。")
            tested = dict(session["loaded_assets"])
            tested[session["scene"]] = session["scene_sha256"]
            suggestion = propose_revision(project, original, profile, intent, endpoint, trials=trials)
            reason = interrupted() or suggestion.get("stopped")
            if reason or not suggestion["change"]:
                report["stopped"] = reason or "no_edit"
                break

            checked_version(original, session, session["scene"], project_file(project, session["scene"]))
            save()
            with check_feedback(project, suggestion["feedback_ids"]):
                change = apply(project, suggestion["change"], version=suggestion["version"],
                               tested=tested, trial=original.name)
            try:
                report["changes"].append(change["id"])
                save()
                folder, result = play(project, scene, intent, profile, rounds, endpoint, executable, goal)
                report["sessions"].append(folder.name)
                report["attempts"].append(result)
                reason = interrupted()
                if reason:
                    report["stopped"] = reason
                    break

                # 先用两局实际加载的文件核对快照，发布后再撤销。作者仍能在 Forge 回看失败的尝试。
                case = "auto-" + folder.name
                # 应用后状态变成了“复测未确认”。之后的发布、确认和撤销都核对这份新记录。
                pair = dict(baseline=original.name, session=folder.name, profile=profile,
                            change=change["id"], version=change["version"], attempt=index + 1)
                published = creation_reviews.publish_playtest(project, case, pair)

                # 原局和复测局都已写完。只采信本轮交给 Forge 的那份复测结果。
                review = creation_reviews.directory(project, case)
                after = creation_reviews.read_json_evidence(review, published, "session.json")
                result = after["assessment"]
                report["attempts"][-1] = result
                reason = interrupted() or after["comparison_issue"]
                if after["rules"] != rules:
                    reason = "profile_changed"
                if not reason and result["verdict"] == "met_checks" and not stop_reason(result):
                    # 新一局达到旧目标时，如果作者还留了意见，先还原，交给作者决定。
                    versions = {**suggestion["feedback_ids"], folder.name: 0}
                    with check_feedback(project, versions):
                        confirm_trial(project, change["id"], original.name, case,
                                      version=change["version"], published=published)
                    report["kept_change"] = change["id"]
                else:
                    # 失败记录也会交给开发者和下一轮模型。证据不完整时停止重试。
                    creation_reviews.check_publication(project, case, published)
                report["reviews"].append(case)
                if reason:
                    report["stopped"] = reason
                    break
                if report["kept_change"] is None:
                    trial = dict(session=folder.name, fields=suggestion["fields"], findings=[f["kind"] for f in result["findings"]],
                                 speed_mps=(result.get("route") or {}).get("speed_mps"))
                    if result.get("hud_heights"):
                        trial["hud_px"] = {key: sample["height_px"] for key, sample in result["hud_heights"].items()}
                    trials.append(trial)
            finally:
                if report["kept_change"] is None:
                    apply(project, change["id"], undo=True, version=change["version"], trial=original.name)
            save()
    except FeedbackChanged:
        report["stopped"] = "feedback_changed"
    except Exception as error:
        report.update(stopped="error", error=str(error))
        raise
    finally:
        save()
    return report
