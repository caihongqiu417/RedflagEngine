"""用临时试玩记录核对重复按键和换键后的实际反应。"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/redflag_mcp"))
from playtest_metrics import assess


def frame(seq, op=None, key=None, command=None):
    actor = dict(id="102", position=[0, 0, 0], health=100, inventory={"medkit": 1})
    inputs = []
    if op:
        inputs.append(dict(owner="agent", op=op, key=key))
        if command is not None:
            inputs[0]["id"] = command
    return dict(seq=seq, seconds=seq * .01, frame_ms=10, owner="agent", generation=1,
                actors=[actor], inputs=inputs, events=[])


def report(folder, frames):
    with (folder / "frames.jsonl").open("w", encoding="utf-8") as stream:
        for row in frames:
            stream.write(json.dumps(row) + "\n")
    actions = {"walk": {"key": "W"}, "open": {"key": "E"}, "close": {"key": "E"}}
    return assess(folder, {"actor": "102", "actions": actions})


def two_holds():
    return [frame(1), frame(2, "hold", "W", 1), frame(3), frame(4, "release", "W"),
            frame(5), frame(6, "hold", "W", 2), frame(7), frame(8, "release", "W")]


def open_valve(folder):
    frames = two_holds()
    frames[2]["events"] = [dict(entity="", kind="frame_cost", text="scripts 0.1"),
                            dict(entity="103", kind="move", text="")]
    result = report(folder, frames)
    assert result["verdict"] == "observed" and not result["findings"], result
    probe, = result["probes"]
    assert probe["alternative"] is None
    assert [(a["input"], a["from"], a["to"]) for a in probe["attempts"]] == [(1, 1, 4), (2, 5, 8)]
    for step in probe["attempts"]:
        assert (step["key"], step["choice"], step["op"], step["generation"]) == ("W", "walk", "hold", 1)
        assert step["before"] == step["after"] == [0, 0, 0] and step["peak_m"] == 0
        assert not step["state_changed"] and not step["events"]

    # 站在原地也能开阀。开与关都用 E，具体操作从游戏事件中确认。
    frames.append(frame(9, "tap", "E", 3))
    frames[-1]["events"] = [dict(entity="102", kind="valve_open", text="")]
    updated, = report(folder, frames)["probes"]
    assert updated["attempts"] == probe["attempts"]
    other = updated["alternative"]
    assert (other["key"], other["choice"], other["op"], other["input"]) == ("E", None, "tap", 3)
    assert (other["from"], other["to"], other["events"]) == (8, 9, ["valve_open"])


def repeated_taps(folder):
    frames = [frame(1), frame(2, "tap", "E", 1), frame(3), frame(4, "tap", "E", 2),
              frame(5, "hold", "W", 3), frame(6), frame(7, "release", "W")]
    frames[5]["actors"][0].update(position=[.3, 0, .4], health=90)
    probe, = report(folder, frames)["probes"]
    assert [(a["from"], a["to"]) for a in probe["attempts"]] == [(1, 2), (3, 4)]
    other = probe["alternative"]
    assert other["before"] == other["after"] and other["peak_m"] == .5 and other["state_changed"]


def skip_inconclusive(folder):
    # 专门改动按住 W 的中间帧，松开时所有数值都已经恢复。
    for change in (dict(position=[1, 0, 0]), dict(health=90), dict(inventory={"medkit": 0})):
        frames = two_holds()
        frames[2]["actors"][0].update(change)
        assert not report(folder, frames)["probes"], change

    for change in (dict(events=[dict(entity="102", kind="at_panel", text="")]),
                   dict(inputs=[dict(owner="agent", op="tap", key="E", id=3)]),
                   dict(owner="human"), dict(actors=[])):
        frames = two_holds()
        frames[2].update(change)
        assert not report(folder, frames)["probes"], change

    frames = two_holds()
    del frames[2]
    assert not report(folder, frames)["probes"]

    frames = two_holds()
    for row in frames[4:]:
        row["generation"] = 3
    assert not report(folder, frames)["probes"]

    # 第三次按原键成功，之后按 E 不能算在前两次尝试上。
    frames = two_holds() + [frame(9, "tap", "W", 3), frame(10, "tap", "E", 4)]
    frames[-2]["events"] = [dict(entity="102", kind="arrived")]
    probe, = report(folder, frames)["probes"]
    assert probe["alternative"] is None

    # 再发一次 hold 能延长按住的时间，两条输入仍然只对应一次按键。
    frames = [frame(1), frame(2, "hold", "W", 1), frame(3, "hold", "W", 2), frame(4, "release", "W")]
    assert not report(folder, frames)["probes"]

    frames = two_holds()[:4] + [frame(5, "tap", "W", 2)]
    assert not report(folder, frames)["probes"]


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        folder = Path(work)
        open_valve(folder)
        repeated_taps(folder)
        skip_inconclusive(folder)
    print("PASS playtest repeated inputs, alternatives and interrupted observations")
