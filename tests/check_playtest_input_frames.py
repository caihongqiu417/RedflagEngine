"""在维修间里延迟读取松键回执，检查松键后的位移是否算到了按键上。"""
import os
import shutil
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

from check_playtest_hud_return import ROOT, wait_for
import creation_reviews
import playtest
from playtest_agent import explore
from playtest_metrics import assess, load_profile
from playtest_workflow import finish_play
from prepare_valve_room import prepare_runtime


def prepare_room():
    (ROOT / "tmp").mkdir(exist_ok=True)
    project = Path(mkdtemp(prefix="harness-frames-", dir=ROOT / "tmp"))
    shutil.copytree(ROOT / "examples/valve-room", project, dirs_exist_ok=True)

    # 只在副本里制造一次独立位移。按住 W 时停在原地，松键后的下一帧向前推半米。
    script = project / "ValveRoom.cs"
    source = script.read_text("utf8")
    walk = "position.X = Math.Min(goal, position.X + WalkSpeed * seconds);"
    assert source.count(walk) == 1
    source = source.replace("void OnUpdate(", "private int delay;\n\n        void OnUpdate(")
    source = source.replace(walk, """delay = 2;
            else if (delay > 0 && --delay == 0)
            {
                position.X += 0.5f;
                Playtest.Record(Id, "push", "松键后向前移动半米");
            }""")
    script.write_text(source, encoding="utf8")
    prepare_runtime(project)

    profile = load_profile(project, "valve.json")
    del profile["finish_events"], profile["checks"]["transitions"]
    playtest.write_json(project / "assets/playtests/walk.json", profile)
    return project, profile


def main():
    os.environ["REDFLAG_CAPTURE_EVERY"] = "0.25"
    project, profile = prepare_room()
    run = playtest.begin(project, "assets/scenes/Valve.redflag", "按住 W，核对松键时的位置。",
                         executable=ROOT / "bin/Release-windows-x86_64/RedflagForge/RedflagForge.exe")
    folder = playtest.run_folder(project, run["session"])
    print(folder, flush=True)

    def late_receipt(folder, number):
        receipt = playtest.await_receipt(folder, number)
        if number == 2:
            wait_for(folder, lambda frame: frame["seq"] > receipt["seq"])
        return receipt

    try:
        wait_for(folder, lambda frame: frame)
        # 固定模型选择，游戏照常读取按键、更新位置并写回执。
        with patch("playtest_agent.ask_model", return_value="walk"), \
             patch("playtest_agent.await_receipt", side_effect=late_receipt):
            step, = explore(project, folder, "walk.json", 1)["steps"]
    finally:
        finish_play(folder)

    frames = list(playtest.rows(folder / "frames.jsonl"))
    press, release = [f["seq"] for f in frames if f["inputs"]]
    push, = [f["seq"] for f in frames for event in f["events"] if event["kind"] == "push"]
    result = assess(folder, profile)
    print(press, release, push, step, result["measured_moves_m"], result["verdict"])
    assert push == release + 1 and result["travel_m"] == .5
    assert (step["from"], step["to"], step["distance_m"]) == (press - 1, release, 0)
    assert result["measured_moves_m"] == [0] and not result["rejected_inputs"]
    assert [issue["kind"] for issue in result["findings"]] == ["no_progress"]

    request = dict(session=folder.name, profile="walk.json")
    creation_reviews.publish(project, "frames", {"playtest": request})
    choice = creation_reviews.read(project, "frames", step["input"])
    assert (choice["press"], choice["release"], choice["peak_m"]) == (press, release, 0)
    print("PASS", result["findings"])


if __name__ == "__main__":
    main()
