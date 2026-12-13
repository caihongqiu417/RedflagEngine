"""用临时帧记录检查试玩报告里的操作归属和取样条件。"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/redflag_mcp"))
from playtest import append_event
from playtest_metrics import assess


def frame(folder, seq, x, owner="agent", generation=1, inputs=()):
    actors = [] if x is None else [{"id": "2", "position": [x, 0, 0]}]
    append_event(folder / "frames.jsonl", dict(seq=seq, seconds=seq*.01, frame_ms=10,
                 owner=owner, generation=generation, actors=actors, inputs=inputs, events=[]))


def handoff(folder, returned):
    folder.mkdir()
    profile = {"actor": "2", "actions": {"walk": {"key": "W"}}, "checks": {"movement": {"walk": .15}}}
    frame(folder, 1, 0)
    frame(folder, 2, 0, inputs=[dict(owner="agent", op="hold", key="W", id=1)])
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
        frame(folder, 5, 1.5, "agent", 3, [dict(owner="agent", op="tap", key="W", id=2)])
        report = assess(folder, profile)
        assert report["measured_moves_m"] == [.5]
        assert [f["kind"] for f in report["findings"]] == ["movement_interrupted"]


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
        frame_gap(project / "gap")
        samples(project / "samples")
    print("PASS playtest handoff, resumed input, step and image evidence")
