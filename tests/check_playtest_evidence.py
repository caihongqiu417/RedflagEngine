"""用临时帧记录检查试玩报告里的操作归属和取样条件。"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/redflag_mcp"))
from playtest import append_event
from playtest_metrics import assess
from playtest_workflow import stop_reason


def frame(folder, seq, x, owner="agent", generation=1, inputs=(), events=()):
    actors = [] if x is None else [{"id": "2", "position": [x, 0, 0]}]
    append_event(folder / "frames.jsonl", dict(seq=seq, seconds=seq*.01, frame_ms=10,
                 owner=owner, generation=generation, actors=actors, inputs=inputs, events=events))


def key(number, op, name="W"):
    return [dict(owner="agent", op=op, key=name, id=number)]


def handoff(folder, returned):
    folder.mkdir()
    profile = {"actor": "2", "actions": {"walk": {"key": "W"}}, "checks": {"movement": {"walk": .15}}}
    frame(folder, 1, 0)
    frame(folder, 2, 0, inputs=key(1, "hold"))
    frame(folder, 3, 1, "human", 2, [dict(owner="human", op="hold", key="W")])

    # 规划器写下最后一步时，玩家可能已经交还了操作权。
    if returned:
        frame(folder, 4, 1, "agent", 3)
    end = 4 if returned else 3
    append_event(folder / "decisions.jsonl", {"choice": "walk", "input": 1, "from": 1, "to": end})
    report = assess(folder, profile)
    assert report["travel_m"] == 1 and report["measured_moves_m"] == [], report
    assert report["verdict"] == "findings"
    assert any(f["kind"] == "movement_interrupted" and (f["start"], f["end"]) == (1, end)
               for f in report["findings"])

    if returned:
        frame(folder, 5, 1.5, "agent", 3, key(2, "tap"))
        report = assess(folder, profile)
        assert report["measured_moves_m"] == [.5]
        assert [f["kind"] for f in report["findings"]] == ["movement_interrupted"]


def panel_report(folder):
    actions = {"walk": {"key": "W"}, "open": {"key": "E"}, "retreat": {"key": "S"}}
    walk = {"min_m": .15, "until_event": "at_panel"}
    return assess(folder, {"actor": "2", "actions": actions, "checks": {"movement": {"walk": walk}}})


def leave_panel(folder, planned):
    folder.mkdir()
    # 还没松开 W 就进入操作范围。开阀后仍站在原地，再按 W 才算重复。
    frame(folder, 1, 0)
    frame(folder, 2, .75, inputs=key(1, "hold"), events=[dict(kind="at_panel", entity="2")])
    frame(folder, 3, 1.25)
    frame(folder, 4, 1.25, inputs=key(2, "release"))
    frame(folder, 5, 1.25, inputs=key(3, "tap", "E"), events=[dict(kind="valve_open", entity="2")])
    frame(folder, 6, 1.25, inputs=key(4, "hold"), events=[dict(kind="at_panel", entity="2")])
    frame(folder, 7, 1.25, inputs=key(5, "release"))

    # 离开控制台后，第三次前进没有走动。模型和直接按键应得到同一份结果。
    frame(folder, 8, .25, inputs=key(6, "tap", "S"))
    frame(folder, 9, .25, inputs=key(7, "hold"))
    frame(folder, 10, .25, inputs=key(8, "release"))
    if planned:
        for number, start, end in ((1, 1, 4), (4, 5, 7), (7, 8, 10)):
            append_event(folder / "decisions.jsonl", {"choice": "walk", "input": number, "from": start, "to": end})

    report = panel_report(folder)
    assert report["measured_moves_m"] == [1.25, 0, 0], report
    assert report["redundant_inputs"] == [{"from": 5, "to": 7, "action": "walk"}], report
    assert report["verdict"] == "findings", report
    issue, = report["findings"]
    assert (issue["kind"], issue["start"], issue["end"]) == ("no_progress", 8, 10), issue


def delayed_receipt(folder):
    folder.mkdir()
    # 旧客户端在第 1 帧取起点，第 6 帧读到回执。游戏中两次位移都发生在按键之外。
    frame(folder, 1, 0)
    frame(folder, 2, .5)
    frame(folder, 3, .5, inputs=key(1, "hold"))
    frame(folder, 4, .5)
    frame(folder, 5, .5, inputs=key(2, "release"))
    frame(folder, 6, 1)
    direct = panel_report(folder)
    append_event(folder / "decisions.jsonl", {"choice": "walk", "input": 1, "from": 1, "to": 6})
    report = panel_report(folder)

    assert report["travel_m"] == 1 and report["measured_moves_m"] == [0], report
    assert direct["findings"] == report["findings"]
    issue, = report["findings"]
    assert (issue["kind"], issue["start"], issue["end"]) == ("no_progress", 2, 5), issue


def missing_during_walk(folder, planned):
    folder.mkdir()
    # 按住 W 时，第 3 帧没有角色记录。仅凭两端的位置无法确认这一米是怎么走的。
    frame(folder, 1, 0)
    frame(folder, 2, .25, inputs=key(1, "hold"))
    frame(folder, 3, None)
    frame(folder, 4, 1)
    frame(folder, 5, 1, inputs=key(2, "release"))

    # 第二次按键的轨迹完整，仍能量出半米。
    frame(folder, 6, 1.25, inputs=key(3, "hold"))
    frame(folder, 7, 1.5)
    frame(folder, 8, 1.5, inputs=key(4, "release"))
    if planned:
        for number, start, end in ((1, 1, 5), (3, 5, 8)):
            append_event(folder / "decisions.jsonl", {"choice": "walk", "input": number, "from": start, "to": end})

    report = panel_report(folder)
    assert report["verdict"] == "findings" and report["measured_moves_m"] == [.5], report
    issue, = report["findings"]
    assert (issue["kind"], issue["start"], issue["end"]) == ("missing_actor", 1, 5), issue
    assert stop_reason(report) == "missing_actor", report


def lost_arrival(folder):
    folder.mkdir()
    arrival = [dict(kind="at_panel", entity="2")]
    # 即便之后的位置相同，接管或缺失的角色记录都会中断这次观察。
    frame(folder, 1, 1, events=arrival)
    frame(folder, 2, 1, "human", 2)
    frame(folder, 3, 1, generation=3)
    frame(folder, 4, 1, generation=3, inputs=key(1, "tap"))
    frame(folder, 5, 1, generation=3, events=arrival)
    frame(folder, 6, None, generation=3)
    frame(folder, 7, 1, generation=3)
    frame(folder, 8, 1, generation=3, inputs=key(2, "tap"))

    # 队友站到控制台前，也不能替当前角色免去位移检查。
    frame(folder, 9, 1, generation=3, events=[dict(kind="at_panel", entity="3")])
    frame(folder, 10, 1, generation=3, inputs=key(3, "tap"))
    report = panel_report(folder)
    assert not report["redundant_inputs"], report
    assert [(f["kind"], f["end"]) for f in report["findings"]] == [
        ("no_progress", 4), ("no_progress", 8), ("no_progress", 10)]


def frame_gap(folder):
    folder.mkdir()
    frame(folder, 1, 0)
    frame(folder, 3, 1)
    report = assess(folder, {"actor": "2", "checks": {"max_step_m": .5}})
    assert [f["kind"] for f in report["findings"]] == ["timeline_break", "step_not_observed"]


def samples(folder):
    folder.mkdir()
    profile = {"actor": "2", "checks": {"min_luma": .1, "max_step_m": .5}}
    frame(folder, 1, 0)
    frame(folder, 2, None)
    frame(folder, 3, 1)
    report = assess(folder, profile)
    assert report["verdict"] == "findings", report
    assert {f["kind"] for f in report["findings"]} == {"step_not_observed", "missing_channel"}
    assert [f.get("channel") for f in report["findings"] if f["kind"] == "missing_channel"] == ["image"]

    # 相邻两帧位置相同也能量出步长。显式要求截图时，缺图只报一次。
    frame(folder, 4, 1)
    profile["checks"]["required_channels"] = ["image"]
    media = folder / "media.jsonl"
    media.write_bytes(b'{"seq":4,"image":')
    assert [f["kind"] for f in assess(folder, profile)["findings"]] == ["missing_channel"]
    Image.new("L", (8, 8), 128).save(folder / "screen.png")
    with media.open("ab") as stream:
        stream.write(b'"screen.png"}\n')
    assert assess(folder, profile)["verdict"] == "met_checks"

    frame(folder, 5, 2)
    profile["checks"]["min_luma"] = .8
    assert [f["kind"] for f in assess(folder, profile)["findings"]] == ["position_jump", "dark_output"]


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        project = Path(work)
        handoff(project / "human", False)
        handoff(project / "returned", True)
        leave_panel(project / "direct", False)
        leave_panel(project / "model", True)
        delayed_receipt(project / "late")
        missing_during_walk(project / "direct-gap", False)
        missing_during_walk(project / "model-gap", True)
        lost_arrival(project / "lost")
        frame_gap(project / "gap")
        samples(project / "samples")
    print("PASS playtest handoff, resumed input, arrival, departure, step and image evidence")
