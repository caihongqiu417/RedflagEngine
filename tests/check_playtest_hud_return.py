"""在独立维修间的 Release 副本开阀、离开再返回，核对位置、事件和实机提示。"""
import os
import time

from PIL import Image

from check_playtest_iteration import ROOT, prepare
import playtest
from playtest_agent import input_frames, position
from playtest_hud import text_regions
from playtest_metrics import assess, load_profile
from playtest_workflow import finish_play, still_in_control


def wait_for(folder, read):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        state = playtest.current(folder)
        if not still_in_control(folder):
            raise RuntimeError("操作权已转交，停止回归。")
        if state["status"]["state"] in ("stopped", "ended", "exited"):
            raise RuntimeError(f"游戏提前退出，日志在 {folder}")
        result = read(state["frame"])
        if result:
            return result
        time.sleep(.04)
    raise TimeoutError(f"等待游戏推进或截图超时，记录在 {folder}")


def play(folder, profile, steps=("walk", "open", "retreat", "walk")):
    def picture(after):
        def read(_):
            for row in playtest.rows(folder / "media.jsonl"):
                if row.get("image") and row["seq"] > after:
                    return row
        return wait_for(folder, read)

    shots = []
    picture(0)
    for name in steps:
        action = profile["actions"][name]
        key, seconds = action["key"], action["seconds"]

        # 按游戏时钟计算按键时长。和自动试玩一样，客户端失联时最多再按两秒。
        hold = playtest.issue(folder, 1, "hold", key, lease_ms=int(1000 * seconds) + 2000)
        _, start = input_frames(folder, hold, lambda: still_in_control(folder))
        wait_for(folder, lambda frame: frame["game_seconds"] - start["game_seconds"] >= seconds)
        release = playtest.issue(folder, 1, "release", key)
        _, end = input_frames(folder, release, lambda: still_in_control(folder))

        # 截图必须在松键后才开始采集，采集完成后才能进行下一步。
        shots.append(picture(end["seq"]))
        print(f"{key} 松键后取图，第 {shots[-1]['seq']} 帧", flush=True)
    return shots


def check_prompt(folder, shots):
    boxes, pictures = [], []
    for shot in shots:
        with Image.open(folder / shot["image"]) as image:
            hud = text_regions(folder, shot, image.size)
            assert "prompt" in hud.get("hud_text", {}), (shot, hud)
            x, y, width, height = hud["hud_text"]["prompt"]
            boxes.append((x, y, x + width, y + height))
            dark, bright = image.crop(boxes[-1]).convert("L").getextrema()
            assert dark < bright, (shot, "提示区域只有一种亮度")
            pictures.append(image.convert("RGB"))

    # 两句提示的宽度不同。在同一位置比较像素，避免只因框变宽就判定文字变了。
    before, opened, away, returned = boxes
    assert opened == away == returned, boxes
    area = (min(before[0], opened[0]), min(before[1], opened[1]),
            max(before[2], opened[2]), max(before[3], opened[3]))
    pixels = [image.crop(area).tobytes() for image in pictures]
    assert pixels[0] != pixels[1], "开阀前后提示没有变化"
    assert pixels[1] == pixels[2] == pixels[3], "纯色背景上的开阀提示在离开或返回时发生了变化"


def main():
    os.environ["REDFLAG_CAPTURE_EVERY"] = "0.25"
    project, exe = prepare(ROOT / "bin/Release-windows-x86_64/RedflagForge/RedflagForge.exe")
    profile = load_profile(project, "valve.json")
    session = playtest.begin(project, "assets/scenes/Valve.redflag", "开阀、离开，再回来查看提示。", executable=exe)
    folder = playtest.run_folder(project, session["session"])
    print(folder, flush=True)
    try:
        shots = play(folder, profile)
    finally:
        finish_play(folder)

    report = assess(folder, profile)
    assert report["verdict"] == "met_checks" and not report["rejected_inputs"], report
    assert report["events"]["at_panel"] == report["events"]["valve_open"] == 1, report["events"]

    # 用第一次触发到达事件时的 X 核对退回距离，再看回来时能否走到原先的位置。
    frames = {frame["seq"]: frame for frame in playtest.rows(folder / "frames.jsonl")}
    arrival = next(frame for frame in frames.values() if any(e["kind"] == "at_panel" for e in frame["events"]))
    threshold = position(arrival, profile["actor"])[0]
    xs = [position(frames[shot["seq"]], profile["actor"])[0] for shot in shots]
    minimum = profile["checks"]["movement"]["walk"]["min_m"]
    assert xs[2] + minimum < threshold <= xs[0] == xs[1] == xs[3], xs
    check_prompt(folder, shots)
    print("PASS", xs, report["events"], report["verdict"])


if __name__ == "__main__":
    main()
