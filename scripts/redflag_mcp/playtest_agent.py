"""从当前一帧选择下一步操作。每次让模型重新看到动作后的世界与开发者留下的意见。"""
import base64
import hashlib
import json
import math
from pathlib import Path
import time
from urllib.request import Request, urlopen
from urllib.error import URLError

from playtest import append_event, await_receipt, current, frames, issue, read_json, writer_lock
from playtest_exploration import Exploration
from playtest_metrics import load_profile


def last_rows(path, count):
    if not path.is_file():
        return []
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        size = 4096
        while end:
            start = max(0, end-size)
            stream.seek(start)
            rows = stream.read(end-start).split(b"\n")[:-1]
            if start and rows:
                rows = rows[1:]
            if not start or len(rows) >= count:
                return [json.loads(row) for row in rows[-count:]]
            size *= 2
    return []


def position(frame, actor):
    return next((a.get("position") for a in frame["actors"] if str(a["id"]) == actor), None)


def latest_picture(folder, after_seq, active):
    # 截图和游戏分别写文件。最多等 3 秒，没拍到时仍可用角色状态继续试玩。
    deadline = time.monotonic() + 3
    while active() and time.monotonic() < deadline:
        for row in reversed(last_rows(folder / "media.jsonl", 40)):
            if row.get("image") and row["seq"] >= after_seq:
                return row
        time.sleep(.08)


def ask_model(endpoint, request, active, route="decisions"):
    url = endpoint.rstrip("/") + "/v1/" + route
    data = json.dumps(request,ensure_ascii=False).encode("utf8")
    with urlopen(Request(url,data,{"Content-Type":"application/json"}), timeout=8) as response:
        job = json.load(response)["id"]
    url += "/" + job
    try:
        deadline = time.monotonic() + 35
        while active() and time.monotonic() < deadline:
            with urlopen(url, timeout=5) as response:
                answer = json.load(response)
            if answer["status"] == "completed":
                return answer["choice" if route == "decisions" else "text"]
            if answer["status"] != "pending":
                raise RuntimeError(answer.get("error","模型无法选择操作"))
            time.sleep(.06)
        if active():
            raise TimeoutError("模型在本轮试玩中没有及时回答。")
        return None
    finally:
        try:
            with urlopen(Request(url,method="DELETE"),timeout=5):
                pass
        except URLError:
            pass


def explore(project: Path, folder: Path, profile: str, rounds: int, endpoint="http://127.0.0.1:8716", see=True, generation=None):
    with writer_lock(folder, ".planner", wait=False):
        return play_rounds(project, folder, profile, rounds, endpoint, see, generation)


def input_frame(folder, command, active):
    # 游戏在帧开始时确认按键，更新完角色才写这一帧。回执中的帧号可能还没出现在记录里。
    receipt = await_receipt(folder, command["id"])
    if not receipt["ok"]:
        raise RuntimeError(receipt["reason"])

    deadline = time.monotonic() + 12
    while True:
        frame = current(folder)["frame"]
        if frame["seq"] >= receipt["seq"] or not active():
            return frame
        if time.monotonic() > deadline:
            raise TimeoutError(f"已收到按键回执，但还没有第 {receipt['seq']} 帧。")
        time.sleep(.01)


def available_actions(controls, recent, events):
    offered = dict(controls["actions"])
    if not recent or len(offered) < 2:
        return offered
    last = recent[-1]
    move = last["choice"]
    movement = controls.get("checks", {}).get("movement", {})
    if move not in movement or move not in offered:
        return offered

    # 上一步已经走到目标时，这一步先做别的操作。离开后仍能重新走过去。
    rule = movement[move]
    until = rule.get("until_event") if isinstance(rule, dict) else None
    arrived = until and any(e["kind"] == until and str(e["entity"]) == str(controls["actor"])
                            and last["from"] < e["seq"] <= last["to"] for e in events)
    if arrived:
        del offered[move]
    return offered


def play_rounds(project, folder, profile, rounds, endpoint, see, generation=None):
    if not 1 <= rounds <= 100:
        raise ValueError("每次可试玩 1 到 100 步。")
    controls = load_profile(project,profile)
    actor = str(controls["actor"])
    actions = controls["actions"]
    if any(not 0 < a["seconds"] <= 8 or not a["key"] for a in actions.values()):
        raise ValueError("每步须提供按键和 0 到 8 秒之间的持续时间。")
    start = current(folder)
    if generation is not None and start["control"] != {"owner": "agent", "generation": generation}:
        return {"steps": [], "control": start["control"]}
    if not start["frame"] or start["control"]["owner"] != "agent":
        raise ValueError("等待游戏首帧，并在 Forge 中将操作权交给 AI。")
    generation = start["control"]["generation"]
    def active():
        control = read_json(folder / "handoff.json")
        status = folder / "status.json"
        return (control["generation"] == generation and control["owner"] == "agent" and
                (not status.exists() or read_json(status)["state"] not in ("exited","ended","stopped","crashed")))

    steps = []
    exploration = Exploration(controls)
    offset = 0
    history = []
    last_action = last_rows(folder/"decisions.jsonl",1)
    after_seq = last_action[0]["to"] if last_action else 0
    if not actions and not controls.get("finish_events"):
        raise ValueError("只观察角色时，请在 finish_events 指定观察到哪个事件结束。")

    def reached_goal():
        nonlocal offset, after_seq
        while True:
            batch = frames(folder,offset,600)
            offset = batch["offset"]
            for item in batch["frames"]:
                if actions:
                    # 人接管过，或另一个客户端先按了键，上一张截图就不能代表这次操作后的状态。
                    if item.get("generation", 1) != generation or item.get("owner", "agent") != "agent":
                        after_seq = item["seq"] + 1
                    elif item.get("inputs"):
                        after_seq = item["seq"]
                    target = next((a for a in item["actors"] if str(a["id"]) == actor), None)
                    exploration.observe(item, target)
                # 每 60 帧写一次的耗时会挤掉“已经到达”等提示。评测仍读取完整帧记录。
                history.extend(dict(event, seq=item["seq"]) for event in item["events"]
                               if event["kind"] != "frame_cost")
            if len(batch["frames"]) < 600:
                break
        finished = any(e["kind"] in controls.get("finish_events", ()) for e in history)
        del history[:-16]
        return finished

    observe_until = time.monotonic() + 90
    while len(steps) < rounds and active():
        frame = current(folder)["frame"]
        if reached_goal():
            break
        # 队友可以自己行动。没有玩家按键时，等游戏报告结束事件，最长等 90 秒。
        if not actions:
            if time.monotonic() >= observe_until:
                break
            time.sleep(.1)
            continue
        character = next((a for a in frame["actors"] if str(a["id"]) == actor), {})
        nearby = sorted((a for a in frame["actors"] if a.get("position") and str(a["id"]) != actor),
                        key=lambda a: math.dist(a["position"],character["position"]))[:12] if character.get("position") else []
        nearby = [dict(a,distance_m=round(math.dist(a["position"],character["position"]),2)) for a in nearby]
        recent = [step for step in last_rows(folder/"decisions.jsonl",4)
                  if step.get("generation") == generation and step.get("actor") == actor]
        facts = {"角色":character, "周围":nearby, "最近事件":history,
                 "最近操作":recent,"开发者意见":last_rows(folder/"feedback.jsonl",3)}
        offered = available_actions(controls, recent, history)
        # 只换一次操作。换键后即使角色仍在原地，也允许模型重新选择原来的键。
        probe = exploration.pending
        if probe:
            key = probe["attempts"][0]["key"]
            alternatives = {name: a for name, a in offered.items() if a["key"] != key}
            if not alternatives:
                break
            offered = alternatives
            facts["换个操作"] = f"连续两次按 {key}，角色位置和记录的属性都没变，也没有收到相关事件。请结合当前目标换个键试一次。"
        play_request = folder/"play-goal.json"
        goal = read_json(play_request)["text"] if play_request.exists() else start["session"]["intent"]
        latest = history[-1]["text"].rstrip("。") if history else "尚无事件"
        ask = {"prompt":f"目标：{goal}\n此刻的情况：{latest}。要达到目标，接下来使用哪个操作？",
               "instructions":"你在实际操作游戏。根据现在位置和最新游戏事件，选一个还需要执行的操作。只考虑当前局的操作，修改游戏参数由编辑器负责。",
               "observations":[{"id":key,"description":json.dumps(value,ensure_ascii=False)} for key,value in facts.items()],
               "candidates":[{"id":key,"description":value["description"]} for key,value in offered.items()]}
        last_input = after_seq
        photo = None
        digest = None
        if see:
            media = latest_picture(folder, after_seq, active)
            if not active():
                break
            if media:
                path = (folder / media["image"]).resolve()
                if path.is_relative_to(folder) and path.is_file():
                    photo = media["seq"]
                    jpeg = path.read_bytes()
                    digest = hashlib.sha256(jpeg).hexdigest()
                    ask["images"] = [{"id":"game","mime":"image/jpeg","data":base64.b64encode(jpeg).decode("ascii")}]

        choice = ask_model(endpoint,ask,active)
        # 等模型回答的几秒内，角色可能已经做完了这件事。
        if not choice or not active() or reached_goal():
            break
        if probe is not exploration.pending or last_input != after_seq:
            # 模型思考期间如果已经有了反应，按新情况重新选。
            continue
        if choice not in offered:
            raise ValueError(f"这一步没有提供操作 {choice}。")
        action = actions[choice]
        start_frame = current(folder)["frame"]
        pressed = issue(folder,generation,"hold",key=action["key"],lease_ms=int(1000 * action["seconds"]) + 2000)
        try:
            # 按游戏时钟推进。同样的 W 在低帧率下可能只经过两帧，实际距离由角色状态给出。
            clock = input_frame(folder, pressed, active)["seconds"]
            # 输入编号由试玩会话分配。只有这次真正发给模型的图片才有指纹。
            append_event(folder/"model-inputs.jsonl", {
                "input": pressed["id"], "actor": actor, "generation": generation, "key": action["key"],
                "seq": frame["seq"], "image_seq": photo, "image_sha256": digest,
                "allowed": list(offered), "choice": choice, "prompt": ask["prompt"], "observations": ask["observations"]})
            deadline = time.monotonic() + action["seconds"] + 12.
            while active() and current(folder)["frame"]["seconds"] - clock < action["seconds"]:
                if time.monotonic() > deadline:
                    raise TimeoutError("游戏的帧记录停止了。")
                time.sleep(.03)
        finally:
            if active():
                released = issue(folder,generation,"release",key=action["key"])
                after = input_frame(folder, released, active)
            else:
                after = current(folder)["frame"]
        a,b = position(start_frame,actor), position(after,actor)
        step = {"choice":choice, "from":start_frame["seq"], "to":after["seq"], "image_seq":photo, "actor":actor,
                "generation":generation,
                "before":a, "after":b, "distance_m":math.dist(a,b) if a and b else None, "input":pressed["id"]}
        append_event(folder/"decisions.jsonl",step)
        steps.append(step)
        after_seq = after["seq"]
    # 最后一步没有下一轮提问帮它等画面。外部 Agent 返回后可能立即结束游戏。
    if see and steps:
        latest_picture(folder, steps[-1]["to"], active)
    reached_goal()
    return {"steps":steps, "control":read_json(folder/"handoff.json"), "probes":exploration.probes}
