"""独立维修间里，区分站在阀门前重复按 W 和退回后无法前进。"""
import os
import shutil
from pathlib import Path
from tempfile import mkdtemp

from check_playtest_hud_return import ROOT, play
import creation_reviews
import playtest
from playtest_agent import position
from playtest_metrics import assess, load_profile
from playtest_workflow import finish_play
from prepare_valve_room import prepare_runtime


def prepare_blocked_room():
    (ROOT / "tmp").mkdir(exist_ok=True)
    project = Path(mkdtemp(prefix="harness-return-", dir=ROOT / "tmp"))
    shutil.copytree(ROOT / "examples/valve-room", project, dirs_exist_ok=True)

    # 只在测试副本里模拟开阀后前进失效。后退、提示和抵达事件沿用原脚本。
    script = project / "ValveRoom.cs"
    source = script.read_text("utf8")
    forward = "Input.IsKeyDown(KeyCode.W)"
    assert source.count(forward) == 1
    script.write_text(source.replace(forward, "!opened && " + forward), encoding="utf8")
    prepare_runtime(project)
    return project


def main():
    os.environ["REDFLAG_CAPTURE_EVERY"] = "0.25"
    project = prepare_blocked_room()
    profile = load_profile(project, "valve.json")
    run = playtest.begin(project, "assets/scenes/Valve.redflag", "在控制台前重试前进。开阀后退开，再试一次前进。",
                         executable=ROOT / "bin/Release-windows-x86_64/RedflagForge/RedflagForge.exe")
    folder = playtest.run_folder(project, run["session"])
    print(folder, flush=True)
    try:
        shots = play(folder, profile, ("walk", "walk", "open", "retreat", "walk"))
    finally:
        finish_play(folder)

    report = assess(folder, profile)
    assert report["verdict"] == "findings" and not report["rejected_inputs"], report
    assert report["finish_event"]["kind"] == "valve_open", report
    repeat, = report["redundant_inputs"]
    problem, = report["findings"]
    assert problem["kind"] == "no_progress" and problem["metres"] == 0, problem
    assert repeat["to"] < report["finish_event"]["seq"] < problem["start"], report

    # 截图都在松键后采集。核对三次前进的终点，并确认中间的后退确实改变了位置。
    frames = {frame["seq"]: frame for frame in playtest.rows(folder / "frames.jsonl")}
    xs = [position(frames[shot["seq"]], profile["actor"])[0] for shot in shots]
    assert xs[0] == xs[1] == xs[2] and xs[3] == xs[4] < xs[0] - problem["minimum_m"], xs

    request = dict(session=folder.name, profile="valve.json")
    creation_reviews.publish(project, "return", {"playtest": request})
    review = creation_reviews.read(project, "return")
    assert "位移不足" in review["title"], review
    print("PASS", xs, repeat, problem)


if __name__ == "__main__":
    main()
