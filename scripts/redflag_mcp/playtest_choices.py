"""把模型收到的图片、实际按键和松键后的实拍按输入编号放在一起。"""
import hashlib
import json
from io import BytesIO

from PIL import Image

from playtest import rows
from playtest_hud import text_regions


def feedback_ref(note):
    # 发布案例时只带上在原局查找批注所需的信息。
    return dict(id=note["id"], seq=note["seq"], entity=note.get("entity", ""))


def sent_feedback(request, notes):
    # 回放时可以继续补写旧帧的意见。按这次请求的原文核对，不能按帧号猜当时收到了哪几条。
    sent = next((item["description"] for item in request.get("observations", [])
                 if item["id"] == "开发者意见"), "[]")
    refs = []
    for note in json.loads(sent):
        if "id" not in note:
            continue
        number = note["id"]
        if not 1 <= number <= len(notes) or notes[number - 1] != note:
            raise ValueError(f"批注 {number} 和模型收到的内容不符。请核对原局。")
        refs.append(feedback_ref(note))
    return refs


def save_image(run, stage, evidence, shot, name, expected=None):
    source = (run / shot["file"]).resolve()
    if not source.is_relative_to(run) or source.suffix.lower() not in (".jpg", ".jpeg", ".png"):
        raise ValueError("请检查这局试玩的截图路径。")

    data = source.read_bytes()
    if expected is not None and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"第 {shot['seq']} 帧的截图和发给模型的图片不一致。")
    file = f"{name}{source.suffix.lower()}"
    (stage / file).write_bytes(data)
    label = "模型收到的画面" if expected else "松键后的画面"
    evidence.append(dict(file=file, label=f"{label} · 第 {shot['seq']} 至 {shot['seq_end']} 帧"))
    result = dict(file=file, seq=shot["seq"], seq_end=shot["seq_end"])
    if (run / "hud.jsonl").is_file():
        with Image.open(BytesIO(data)) as image:
            result.update(text_regions(run, shot, image.size))
    return result


def save_choices(run, stage, session, assessment, evidence):
    requests = {}
    for request in rows(run / "model-inputs.jsonl"):
        if "input" not in request or request.get("actor") != assessment["actor"]:
            continue
        number = request["input"]
        if number in requests:
            raise ValueError(f"输入 {number} 对应多条模型请求，无法确认当时看到的画面。")
        requests[number] = request
    if not requests:
        return

    pictures = sorted(assessment["screens"], key=lambda p: p["seq"])
    choices = {}
    for step in rows(run / "decisions.jsonl"):
        number = step.get("input")
        request = requests.get(number)
        action = assessment["actions"].get(number)
        # 接管中断、同时按键或记录不完整时，无法单独说明这个键产生了什么结果。
        if not request or not action or step.get("actor") != assessment["actor"]:
            continue
        if number in choices:
            raise ValueError(f"输入 {number} 对应多条操作记录。")
        if (action["op"] != "hold" or action["generation"] != request["generation"] or action["generation"] != step["generation"]
                or request["key"] != action["key"] or request["choice"] != step["choice"]
                or step["choice"] not in request["allowed"] or step["image_seq"] != request["image_seq"]
                or not request["seq"] <= step["from"] <= action["from"] < action["to"] <= step["to"]):
            raise ValueError(f"输入 {number} 的模型选择和游戏记录不一致。")

        choice = dict(input=number, choice=step["choice"], key=action["key"], allowed=request["allowed"],
                      state_seq=request["seq"], press=action["from"] + 1, release=action["to"],
                      peak_m=action["peak_m"], events=action["events"], state_changed=action["state_changed"])
        # 旧局只记了游戏帧号，不能用帧数推算等待模型的时间。
        for field in ("wait_ms", "retries"):
            if field in request:
                value = request[field]
                if type(value) is not int or value < 0:
                    raise ValueError(f"输入 {number} 的等待时间或重选次数不正确。")
                choice[field] = value
        feedback = sent_feedback(request, assessment["feedback"])
        if feedback:
            choice["feedback"] = feedback
        if step["image_seq"] is not None:
            matches = [p for p in pictures if p["seq"] == step["image_seq"]]
            if len(matches) != 1 or matches[0]["seq_end"] > action["from"] or not request.get("image_sha256"):
                raise ValueError(f"无法核对输入 {number} 对应的模型原图。")
            choice["seen"] = save_image(run, stage, evidence, matches[0], f"seen-{number}", request["image_sha256"])

        # 截图开始和结束之间，游戏可能又画了几帧。整段采集都要在松键后、下一次输入前。
        result = next((p for p in pictures if action["to"] <= p["seq"] <= p["seq_end"] <= action["through"]), None)
        if result:
            choice["result"] = save_image(run, stage, evidence, result, f"result-{number}")
        choices[number] = choice

    if choices:
        # 原始提问、开发者批注和附近其他角色的详细信息只留在原局。
        record = dict(session=run.name, scene_sha256=session["scene_sha256"], choices=list(choices.values()))
        (stage / "choices.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf8")
        evidence.append(dict(file="choices.json", label="模型选择与实际按键"))
        return record["choices"]
