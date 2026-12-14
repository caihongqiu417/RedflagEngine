"""用临时试玩记录核对提示文字在截图上占几行像素。"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/redflag_mcp"))
from playtest_metrics import assess
from playtest_hud import font_hints
from playtest_workflow import stop_reason


def write_rows(path, rows):
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


def hud(seq, *boxes):
    return dict(seq=seq, size=[320, 180], text=boxes)


def check(folder):
    actor = dict(id="102", position=[0, 0, 0])
    frames = [dict(seq=i, seconds=i * .01, frame_ms=10, actors=[actor], inputs=[], events=[])
              for i in range(1, 10)]
    write_rows(folder / "frames.jsonl", frames)
    profile = dict(actor="102", actions={})
    rule = dict(profile, checks={"hud_min_height_px": {"prompt": 12}})

    def report(changes, shots, blank=()):
        if changes is None:
            (folder / "hud.jsonl").unlink(missing_ok=True)
        else:
            write_rows(folder / "hud.jsonl", changes)
        media = []
        for start, end in shots:
            name = f"images/{start}.jpg"
            picture = Image.new("RGB", (160, 90), "white")
            if start not in blank:
                picture.paste("black", (18, 0, 24, 90))
            picture.save(folder / name)
            media.append(dict(seq=start, seq_end=end, image=name, client_size=[320, 180]))
        write_rows(folder / "media.jsonl", media)
        return assess(folder, rule)

    # 截图缩小一半，纵向 9 到 31 映射为 4.5 到 15.5。向外取整得到 12 像素，正好达标。
    normal = ["prompt", 20, 9, 130, 31]
    small = ["prompt", 20, 80, 130, 96]
    changed = [hud(1, small), hud(4, normal)]

    # 没有证据时应补录。第 3 至 4 帧的截图跨过字号变化，不能归到其中任一帧。
    for changes, shots in [
        (None, [(2, 3)]),
        ([hud(1, normal)], []),
        ([hud(4, normal)], [(2, 3)]),
        ([hud(1, normal), hud(2)], [(2, 3)]),
        ([hud(1, ["other", 20, 9, 130, 31])], [(2, 3)]),
        (changed, [(3, 4)]),
    ]:
        result = report(changes, shots)
        assert any(issue["kind"] == "hud_not_observed" for issue in result["findings"]), result
        assert stop_reason(result) == "hud_not_observed", result

    result = report(changed, [(3, 4), (5, 6)])
    assert result["verdict"] == "met_checks", result
    sample = result["hud_heights"]["prompt"]
    assert (sample["seq"], sample["height_px"], sample["minimum_px"]) == (5, 12, 12), sample

    # 窗口尚未显示第一帧。位置记录正确也不能用白屏验收。
    result = report([hud(1, normal)], [(1, 2)], blank=[1])
    assert stop_reason(result) == "hud_not_observed", result
    result = report([hud(1, normal)], [(1, 2), (4, 5)], blank=[1])
    assert result["hud_heights"]["prompt"]["seq"] == 4

    # 同名提示出现在两处时，要找出最小的那一行。两行之间的空白和看图时加的留白都不计入字高。
    for boxes in [(normal, small), (small, normal)]:
        changes = [hud(1, normal), hud(4, *boxes), hud(7, normal)]
        result = report(changes, [(2, 3), (4, 5), (8, 9)])
        sample = result["hud_heights"]["prompt"]
        assert (sample["seq"], sample["height_px"], sample["minimum_px"]) == (4, 8, 12), sample
        assert [issue["kind"] for issue in result["findings"]] == ["hud_too_small"], result
        assert result["verdict"] == "findings" and stop_reason(result) is None, result

    result = assess(folder, profile)
    assert "hud_heights" not in result and not result["findings"], result

    # 先用初始字号测得的比例。下一轮用上次真实测量，即使文件已经还原。
    fields = {"label": dict(field=["Elements", {"Text": "prompt"}, "Font"], current=12, range=[10, 48]),
              "walk": dict(field=["Speed"], current=2)}
    samples = {"prompt": dict(height_px=9, minimum_px=16)}
    first, = font_hints(fields, samples, [])
    assert "22" in first
    second, = font_hints(fields, samples, [dict(fields={"label": 22}, hud_px={"prompt": 13})])
    assert "28" in second
    assert not font_hints(fields, {}, [])
    assert not font_hints(fields, {"prompt": dict(height_px=16, minimum_px=16)}, [])


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        folder = Path(work)
        (folder / "images").mkdir()
        check(folder)
    print("PASS  HUD text height, hidden text and changes during capture")
