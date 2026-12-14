"""核对角色的每次语音请求、送去播放的录音，以及设备上报的播放位置。"""
import struct
import wave


def speech_actor(rule):
    if not isinstance(rule, dict) or type(rule.get("actor")) not in (str, int) or not str(rule["actor"]).strip():
        raise ValueError("请在 checks.speech 里填写角色编号 actor。")
    if not isinstance(rule.get("finish", False), bool):
        raise ValueError("请用 true 或 false 指定是否需要整句播完。")
    return str(rule["actor"])


def first_sample(wav):
    # SpeechPlayback::Output::Append 用满幅的 0.5% 区分开头的安静部分。
    if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
        raise wave.Error("游戏语音需要 16 kHz 单声道 PCM16。")
    pcm = wav.readframes(wav.getnframes())
    if len(pcm) != wav.getnframes() * 2:
        raise wave.Error("录音长度和文件头不符。")
    samples = struct.iter_unpack("<h", pcm)
    return next((i for i, (value,) in enumerate(samples) if abs(value) > 164), None)


def record_audio(clips, row, path, speaker, finding):
    actor = str(row.get("entity", ""))
    key = actor, row["id"]
    # 同一句的提交、出声和结束共用一份 WAV。只对需要核对的角色读取波形。
    if key not in clips:
        try:
            with wave.open(str(path), "rb") as wav:
                clip = {"file": row["file"], "samples": wav.getnframes(), "hz": wav.getframerate(), "events": []}
                if actor == speaker:
                    clip.update(id=row["id"], actor=actor, first_sample=first_sample(wav))
            clips[key] = clip
        except (wave.Error, EOFError):
            finding("speech_recording", row["seq"], row["seq"], file=row["file"])
            clips[key] = None

    clip = clips[key]
    if not clip:
        return
    samples = row["device_samples"]
    clip["events"].append({"event": row["event"], "seq": row["seq"], "samples": samples})
    if row["event"] in ("stopped", "finished") and samples is not None:
        clip["played_s"] = samples / clip["hz"]


def check_line(events, clip, finish):
    stages = [row["event"] for row in events if row["event"] != "buffer_gap"]
    if "failed" in stages:
        return "speech_failed"
    if "cancelled" in stages:
        return "speech_cancelled"
    if not clip or "first_voice" not in stages:
        return "speech_unconfirmed"

    # 少了首声之前的请求或提交，就不能把这段声音归给这次请求。
    if stages[:3] != ["requested", "submitted", "first_voice"] or stages[3:] not in ([], ["finished"], ["stopped"]):
        return "speech_sequence"
    if any(b["seq"] < a["seq"] for a, b in zip(events, events[1:])):
        return "speech_sequence"
    if any(row.get("file") != clip["file"] or row.get("rate_hz") != clip["hz"]
           for row in events if row["event"] != "requested"):
        return "speech_recording"

    # 录音从下标 0 数起。设备读过 100 个采样时，刚刚播到下标 99。
    first = clip["first_sample"]
    read = next(row["device_samples"] for row in events if row["event"] == "first_voice")
    if first is None or type(read) is not int or not first < read <= clip["samples"]:
        return "speech_unconfirmed"
    last = events[-1]
    if last["event"] == "stopped" and last["device_samples"] is not None:
        if not read <= last["device_samples"] <= clip["samples"]:
            return "speech_recording"
    if last["event"] == "finished" and last["device_samples"] != clip["samples"]:
        return "speech_recording"
    if finish and last["event"] != "finished":
        return "speech_incomplete"


def check_speech(records, clips, rule, first, last, finding):
    actor = str(rule["actor"])
    lines = {}
    for row in records:
        if str(row["entity"]) == actor:
            lines.setdefault(row["id"], []).append(row)
    if not lines:
        finding("speech_missing", first, last, actor=actor)

    results = []
    for key, events in lines.items():
        clip = clips.get((actor, key))
        problem = check_line(events, clip, rule.get("finish", False))
        start, end = events[0]["seq"], events[-1]["seq"]
        if problem:
            finding(problem, start, end, actor=actor, id=key)
        results.append({"actor": actor, "id": key, "from": start, "to": end,
                        "events": [row["event"] for row in events], "problem": problem})
    return results
