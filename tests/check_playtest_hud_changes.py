"""用灰度已知的两张图，检查一次游戏事件前后的提示变化。"""
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from check_playtest_hud_height import hud, write_rows
from playtest_metrics import assess
from playtest_workflow import stop_reason


def check(folder):
    actor = dict(id="102", position=[0, 0, 0])
    profile = dict(actor="102", actions={})
    rule = dict(text="prompt", event="valve_open", entity="102", within_s=0.5, min_delta=15)
    checks = dict(profile, checks={"hud_changes": [rule]})

    # 截图是窗口的一半。文字占 20 × 10 像素，左右两半交换深浅代表提示更新。
    box = ["prompt", 40, 40, 80, 60]
    initial = hud(1, box)

    def shot(start, end, *, right=False, ink=120, background=20, size=(160, 90)):
        picture = Image.new("L", size, background)
        x = 30 if right else 20
        picture.paste(background + ink, (x, 20, x + 10, 30))
        name = f"{start}-{end}-{x}-{ink}-{background}-{size[0]}.png"
        picture.save(folder / name)
        return dict(seq=start, seq_end=end, image=name, client_size=[320, 180])

    def report(shots, events=(8,), layouts=(initial,)):
        frames = [dict(seq=i, seconds=i / 10, frame_ms=100, actors=[actor], inputs=[], events=[])
                  for i in range(1, 17)]
        for seq in events:
            frames[seq - 1]["events"].append(dict(kind="valve_open", entity="102"))
        write_rows(folder / "frames.jsonl", frames)
        write_rows(folder / "hud.jsonl", layouts)
        write_rows(folder / "media.jsonl", shots)
        return assess(folder, checks)

    before = shot(5, 6)
    after = shot(10, 11, right=True)
    result = report([before, after])
    assert result["verdict"] == "met_checks", result
    change, = result["hud_changes"]
    assert (change["seq"], change["before"], change["after"]) == (8, 5, 10), change
    assert round(change["before_s"], 2) == round(change["after_s"], 2) == .3
    assert change["delta"] == 120 and change["region"] == [15, 15, 30, 20], change

    # 文字框变宽后多了 10 列未变的像素。两张图都量 30 列，平均差为 120 × 20 / 30。
    wider = hud(8, ["prompt", 40, 40, 100, 60])
    change, = report([before, after], layouts=[initial, wider])["hud_changes"]
    assert change["delta"] == 80 and change["region"] == [15, 15, 40, 20], change

    # 第二张图整体亮了 40 级时，扣掉背景变化后，文字本身没有变。
    for shots, expected in [
        ([shot(4, 5, ink=6), shot(9, 10, right=True, ink=6)], 6),
        ([before, shot(9, 10, background=60)], 0),
        ([before, shot(9, 10)], 0),
    ]:
        result = report(shots)
        assert result["hud_changes"][0]["delta"] == expected, result
        assert stop_reason(result) == "hud_change_too_small", result

    # 第 8 帧开阀。截图必须完整落在事件一侧，采集时提示的位置也不能变。
    for shots, layouts in [
        ([before], [initial]),
        ([shot(7, 9), after], [initial]),
        ([before, shot(8, 8)], [initial]),
        ([before, shot(14, 15)], [initial]),
        ([before, after], [initial, hud(6, ["prompt", 42, 40, 82, 60])]),
        ([before, after], [initial, hud(8, box, ["prompt", 40, 80, 80, 100])]),
        ([before, shot(12, 13, ink=0)], [initial]),
        ([before, shot(12, 13, right=True, size=(180, 90))], [initial]),
    ]:
        result = report(shots, layouts=layouts)
        assert stop_reason(result) == "hud_change_not_observed", result

    # 第 11 帧就已开始截图，但第 14 帧才采完。应以较晚的一端判定超时。
    result = report([before, shot(11, 14, right=True)])
    late, = result["findings"]
    assert late["kind"] == "hud_change_not_observed" and round(late["after_s"], 2) == .6

    # 中间没有实拍时，两个事件不能拿同一对截图各通过一次。
    result = report([before, after], events=(7, 9))
    assert stop_reason(result) == "hud_change_not_observed", result
    result = report([before, shot(9, 10, right=True), shot(13, 14)], events=(7, 11))
    assert result["verdict"] == "met_checks", result
    assert [(c["before"], c["after"]) for c in result["hud_changes"]] == [(5, 9), (9, 13)]

    result = assess(folder, profile)
    assert "hud_changes" not in result and not result["findings"], result


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        check(Path(work))
    print("PASS  HUD changes, ambient brightness and event boundaries")
