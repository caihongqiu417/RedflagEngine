"""沿游戏帧核对操作、位移和事件。结果给出帧号，以便回到当时的画面或声音。"""
from collections import Counter
import math

from PIL import Image, ImageChops, ImageStat

from playtest import feedback_notes, read_json, rows
from playtest_exploration import Exploration
from playtest_hud import HudHeights, check_changes
from playtest_route import Route, coordinates
from playtest_speech import check_speech, record_audio, speech_actor


def load_profile(project, name):
    root = (project / "assets/playtests").resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or path.suffix != ".json":
        raise ValueError("请选择项目的试玩配置。")
    profile = read_json(path)
    finish = profile.get("finish_events", [])
    if not isinstance(finish, list) or any(not isinstance(name, str) or not name or name != name.strip() for name in finish):
        raise ValueError('finish_events 请填事件名列表，例如 ["valve_open"]。名称首尾不要留空格。')
    if not isinstance(profile.get("one_field_at_a_time", False), bool):
        raise ValueError("one_field_at_a_time 只能填写 true 或 false。")
    return profile


def finish_event(frame, names):
    # 队友也能完成目标。留下实际发出事件的实体和帧号，回看时可以直接定位。
    for event in frame["events"]:
        if event["kind"] in names:
            return dict(kind=event["kind"], entity=event.get("entity"), seq=frame["seq"])


def percentiles(values):
    values.sort()
    return {k: values[math.ceil(len(values)*p)-1] if values else None
            for k,p in (("p50",.50),("p95",.95),("p99",.99))}


def media_evidence(folder, media, rules, finding, hud):
    pictures, audio = [], {}
    speaker = speech_actor(rules["speech"]) if "speech" in rules else None
    previous = None
    for row in media:
        is_audio = row.get("kind") == "audio"
        name = row.get("file" if is_audio else "image")
        if not name:
            continue
        path = (folder/name).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            finding("missing_recording",row["seq"],row["seq"],file=name)
            continue
        if is_audio:
            record_audio(audio, row, path, speaker, finding)
            continue
        with Image.open(path) as image:
            if hud:
                hud.observe(row, image)
            # 统一缩小后量亮度。举例来说，镜头需要看到地面时，可在项目里为纯黑输出设一个阈值。
            small = image.convert("L").resize((96,54),Image.Resampling.BOX)
        brightness = ImageStat.Stat(small).mean[0]/255
        change = ImageStat.Stat(ImageChops.difference(previous,small)).mean[0]/255 if previous is not None else None
        pictures.append({"seq":row["seq"],"seq_end":row.get("seq_end",row["seq"]),"file":name,
                         "mean_luma":round(brightness,4),"change":round(change,4) if change is not None else None})
        if "min_luma" in rules and brightness < rules["min_luma"]:
            finding("dark_output",row["seq"],row.get("seq_end",row["seq"]),brightness=brightness)
        previous = small
    return pictures, {key: clip for key, clip in audio.items() if clip}


def assess_exposure(readback, expected):
    issues = []
    if readback != expected:
        issues.append({"kind": "exposure_value", "message": f"保存了 {expected:g} EV，回读到 {readback:g} EV。"})
    return {"verdict": "findings" if issues else "met_checks", "findings": issues, "readback_ev": readback}


def assess_transition(measured, value):
    """用保存的两个控制点推算权重，与原生引擎取样对照。每项问题带回它发生的时刻。"""
    issues = []
    expected = value if value is not None else {"Seconds": measured["target_blend"], "Control": [0, 1]}
    actual = [measured["seconds"], *measured["control"]]
    settings = [expected["Seconds"], *expected["Control"]]
    if measured["override"] != (value is not None) or len(actual) != len(settings) or not all(
            math.isclose(x, y, rel_tol=1e-6) for x, y in zip(actual, settings)):
        issues.append({"kind": "transition_settings", "message": "引擎读到的时间或控制点与这次应用的设置不一致。"})

    # 默认曲线、手调曲线都量两端和中间三个时刻。时长为零时，第一帧已经完全切到新姿势。
    duration, a, b = settings
    fractions = (0, .25, .5, .75, 1) if duration else (0,)
    if len(measured["samples"]) != len(fractions):
        issues.append({"kind": "missing_samples", "message": "过渡权重的采样记录不完整。"})
    for t, sample in zip(fractions, measured["samples"]):
        seconds = duration * t
        weight = 3*(1-t)**2*t*a + 3*(1-t)*t**2*b + t**3 if duration else 1
        if not math.isclose(sample["seconds"], seconds, rel_tol=1e-6) or not math.isclose(
                sample["weight"], weight, abs_tol=1e-6):
            issues.append({"kind": "transition_weight", "seconds": seconds, "expected": weight, "actual": sample,
                           "message": f"切换后 {seconds:.3f} 秒的权重与曲线不符。"})
    return {"verdict": "findings" if issues else "met_checks", "findings": issues}


def direct_movements(inputs, keys, decisions):
    planned = {step.get("input") for step in decisions}
    held = {}
    for sample in inputs:
        key = sample.get("key")
        if sample.get("owner") != "agent" or key not in keys:
            continue
        seq = sample["seq"]
        press = (sample["generation"], key)
        if sample["op"] == "release":
            if press in held:
                yield {"choice": keys[key], "from": held.pop(press), "to": seq}
        elif sample.get("id") not in planned:
            # 游戏在处理成功后才把这次按键写入帧。比较按下前一帧与松开时的实际坐标。
            if sample["op"] == "hold":
                held.setdefault(press, seq - 1)
            elif sample["op"] == "tap":
                yield {"choice": keys[key], "from": seq - 1, "to": seq}


def assess(folder, profile, baseline=None, *, collect_actions=False):
    rules = profile.get("checks", {})
    media = list(rows(folder/"media.jsonl"))
    # 截图可能跨几帧。核对事件时，只需记下采集开始和结束两帧的时间。
    shot_frames = set()
    if "hud_changes" in rules:
        for shot in media:
            if "image" in shot:
                shot_frames.update((shot["seq"], shot.get("seq_end", shot["seq"])))
    shot_times = {}
    route = Route(rules["route"]) if "route" in rules else None
    actor = str(profile["actor"])
    actor_name = ""
    timings, events, inputs, issues = [], [], [], []
    finish = profile.get("finish_events")
    completed = None
    first = last = prev_time = previous = None
    continuous_from = None
    decisions = list(rows(folder / "decisions.jsonl"))
    planned = {step["input"]: step for step in decisions if "input" in step}
    exploration = Exploration(profile)
    actions = {}
    last_action = None
    movement = rules.get("movement", {})
    keys = {key: name for key, name in exploration.keys.items() if name in movement}
    movement_keys = {action["key"] for name, action in profile.get("actions", {}).items() if name in movement}
    endpoints = {step[key] for step in decisions for key in ("from","to")}
    positions = {}
    observed = 0
    step_observed = False
    travelled = 0.

    def finding(kind, start, end, **values):
        issues.append(dict(kind=kind, start=start, end=end, **values))

    for frame in rows(folder / "frames.jsonl"):
        if route:
            route.observe(frame)
        seq, now = frame["seq"], frame["seconds"]
        if seq in shot_frames:
            shot_times[seq] = now
        if first is None:
            first = seq
        if last is not None and (seq != last+1 or now < prev_time):
            finding("timeline_break", last, seq)
        before = last
        last, prev_time = seq, now
        ms = frame["frame_ms"]
        if math.isfinite(ms) and ms >= 0:
            timings.append(ms)
        else:
            finding("invalid_frame_time", seq, seq)
        events.extend(dict(item, seq=seq, seconds=now) for item in frame["events"])
        if finish and completed is None:
            completed = finish_event(frame, finish)
        generation = frame.get("generation", 1)
        inputs.extend(dict(item, seq=seq, seconds=now, generation=generation)
                      for item in frame["inputs"])
        movement_input = any(i.get("owner") == "agent" and i.get("key") in movement_keys for i in frame["inputs"])
        if movement_input and before == seq - 1 and previous is not None:
            positions[before] = previous

        target = next((a for a in frame["actors"] if str(a["id"]) == actor), None)
        step = exploration.observe(frame, target)
        # 旧局记录的是客户端读到回执的时间。用同一输入编号找到游戏实际按下和松开的帧。
        if step and step["input"] in planned:
            decision = planned[step["input"]]
            action = profile["actions"].get(decision["choice"])
            if action and action["key"] == step["key"]:
                decision.update({"from": step["from"], "to": step["to"]})

        if collect_actions:
            # 松键后的实拍只能取到下一次操作之前。即使没有按键，人工接管也会结束这段时间。
            if step:
                last_action = dict(step, through=seq)
                actions[step["input"]] = last_action
            elif last_action:
                if (frame["inputs"] or not target or frame.get("owner", "agent") != "agent"
                        or generation != last_action["generation"]):
                    last_action = None
                else:
                    last_action["through"] = seq
        if target and not actor_name:
            actor_name = target.get("name", "")
        pos = target.get("position") if target else None
        if target and not coordinates(pos, 3):
            finding("invalid_position", seq, seq, actor=actor)
            pos = None
        if pos is None:
            previous = None
            continue

        observed += 1
        if previous is not None and before == seq - 1:
            step_observed = True
            delta = math.dist(previous[0], pos)
            travelled += delta
            if "max_step_m" in rules and delta > rules["max_step_m"]:
                finding("position_jump", seq-1, seq, metres=delta)
        else:
            continuous_from = seq

        # 玩家走过的路也计入总路程。只给 AI 控制的帧保留操作权编号。
        agent_generation = generation if frame.get("owner", "agent") == "agent" else None
        previous = (pos, agent_generation, exploration.arrivals, continuous_from)
        if seq in endpoints or movement_input:
            positions[seq] = previous

    if "max_step_m" in rules and not step_observed:
        finding("step_not_observed", first, last, actor=actor)

    if route and first is not None and (route.problem or not route.result):
        start = first if route.begin is None else route.begin
        finding(route.problem or "route_not_observed", start, route.end, actor=route.actor)

    # 同一个按键可能既有游戏回执又有模型决策，只计算一次。
    measured, redundant = [], []
    for step in decisions + list(direct_movements(inputs, keys, decisions)):
        if step["choice"] not in movement:
            continue
        start, end = step["from"], step["to"]
        if start not in positions or end not in positions:
            finding("missing_actor", start, end, actor=actor)
            continue

        # 规划器发现接管后仍会记录最后一步。玩家交还操作权时，游戏会再次递增 generation。
        a, start_generation, _, _ = positions[start]
        b, end_generation, arrivals, continuous_from = positions[end]
        if start_generation is None or start_generation != end_generation:
            finding("movement_interrupted", start, end, action=step["choice"])
            continue

        # 角色消失后可能从别处重新出现。两段位置之间的距离不能算成这次移动。
        if continuous_from > start:
            finding("missing_actor", start, end, actor=actor)
            continue

        distance = math.dist(a,b)
        measured.append(distance)
        rule = movement[step["choice"]]
        if isinstance(rule,dict):
            # 到达后原地再按一次才算重复。退开后再尝试，即使也走了零米，仍要检查位移。
            hit = arrivals.get(rule.get("until_event"))
            if hit and hit["seq"] <= start and distance == 0:
                redundant.append({"from":start,"to":end,"action":step["choice"]})
                continue
            minimum = rule["min_m"]
        else:
            minimum = rule
        if distance < minimum:
            finding("no_progress", start, end, action=step["choice"], metres=distance, minimum_m=minimum)
    if movement and not measured:
        finding("movement_not_observed", first, last)

    # 按事件的先后配对。第二次开始不能替第一次补上后来才出现的结束事件。
    for rule in rules.get("transitions", []):
        queue, count = [], 0
        for event in events:
            if rule.get("entity") and str(rule["entity"]) != str(event["entity"]):
                continue
            if event["kind"] == rule["from"]:
                queue.append(event)
            elif event["kind"] == rule["to"] and queue:
                before = queue.pop(0)
                elapsed = event["seconds"] - before["seconds"]
                count += 1
                if elapsed > rule["within_s"]:
                    finding("late_transition",before["seq"],event["seq"],seconds=elapsed,rule=rule)
        for before in queue:
            finding("unfinished_transition",before["seq"],last,rule=rule)
        if not count and not queue and rule.get("required", True):
            finding("transition_not_observed",first,last,rule=rule)

    limits = rules.get("hud_min_height_px", {})
    if not isinstance(limits, dict) or any(not name or type(n) is not int or n <= 0 for name, n in limits.items()):
        raise ValueError("hud_min_height_px 需要按布局中的文字名填写正整数，单位是截图像素。")
    hud = HudHeights(folder, limits) if limits else None
    pictures, clips = media_evidence(folder, media, rules, finding, hud)
    if hud:
        hud.check(first, last, finding)
    if "hud_changes" in rules:
        changes = check_changes(folder, rules["hud_changes"], events, pictures, shot_times, finding)
    speech = [r for r in media if r.get("kind") == "audio"]
    if "speech" in rules:
        lines = check_speech(speech, clips, rules["speech"], first, last, finding)
    channels = dict(state=observed, input=len(inputs), event=len(events), image=len(pictures), audio=len(clips), performance=len(timings))
    required = list(rules.get("required_channels", []))
    if "min_luma" in rules and "image" not in required:
        required.append("image")
    for channel in required:
        if not channels[channel]:
            finding("missing_channel",first,last,channel=channel)
    if first is None:
        finding("no_frames",None,None)
    metrics = percentiles(timings)
    if timings and "p95_ms" in rules and metrics["p95"] > rules["p95_ms"]:
        finding("slow_frames", first,last,p95_ms=metrics["p95"],budget_ms=rules["p95_ms"])
    status = read_json(folder/"status.json") if (folder/"status.json").is_file() else {}
    if status.get("state") == "exited" and status.get("exit_code") != 0:
        finding("game_exited",last,last,exit_code=status.get("exit_code"))

    # 按键和位移都正常，游戏也可能还在等玩家执行下一步。
    if finish and completed is None:
        kind = "observation_incomplete" if profile.get("actions") == {} else "finish_not_observed"
        finding(kind, first, last, expected=finish)
    rejected = []
    for receipt in sorted((folder/"receipts").glob("*.json")):
        ack = read_json(receipt)
        if not ack["ok"]:
            rejected.append(ack)
            finding("input_rejected", ack["seq"], ack["seq"], input=ack["id"], reason=ack["reason"])
    result = {"session":folder.name,"actor":actor,"actor_name":actor_name,"from":first,"to":last,"status":status.get("state"),
            "verdict":"findings" if issues else ("observed" if not rules else "met_checks"),
            "channels":channels,"events":dict(Counter(e["kind"] for e in events)), "frame_ms":metrics,
            "audio_events":dict(Counter(r["event"] for r in speech)),
            "screens":pictures,"speech":list(clips.values()),
            "travel_m":travelled,"measured_moves_m":measured,"rejected_inputs":rejected,
            "redundant_inputs":redundant, "probes":exploration.probes,
            "feedback":feedback_notes(folder),"findings":issues}
    if finish:
        result["finish_event"] = completed

    # 可选文件缺失时游戏仍可运行。保留脚本收到的错误，调参前先核对测试项目。
    if result["events"].get("script_asset_error"):
        result["asset_errors"] = [{"seq": e["seq"], "message": e["text"]}
                                  for e in events if e["kind"] == "script_asset_error"]
    if collect_actions:
        result["actions"] = actions
    if hud:
        result["hud_heights"] = hud.samples
    if "hud_changes" in rules:
        result["hud_changes"] = changes
    if "speech" in rules:
        result["speech_lines"] = lines
    if route:
        result["route"] = route.result
        if route.result and baseline and baseline.get("route"):
            old = baseline["route"]
            route.result["baseline_mps"] = old["speed_mps"]
            route.result["delta_mps"] = route.result["speed_mps"] - old["speed_mps"]
    return result
