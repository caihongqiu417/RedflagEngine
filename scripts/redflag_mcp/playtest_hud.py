"""把本局实际画出的 HUD 文字位置换算到截图上。只提供查找位置，遮挡和内容仍要看图。"""
from math import ceil

from playtest import rows


def text_regions(folder, shot, image_size):
    # 游戏只在文字范围改变时记一行。采集途中发生变化，无法确定截图对应哪次绘制。
    current = None
    for change in rows(folder / "hud.jsonl"):
        if change["seq"] > shot.get("seq_end", shot["seq"]):
            break
        if change["seq"] > shot["seq"]:
            return {}
        current = change
    if not current or not current["text"]:
        return {}

    width, height = image_size
    view_width, view_height = current["size"]
    boxes = {}
    for name, x1, y1, x2, y2 in current["text"]:
        # 同一段文字可能出现在多处。先合并范围，再向外取整到完整像素。
        left, top, right, bottom = boxes.get(name, (x1, y1, x2, y2))
        boxes[name] = min(left, x1), min(top, y1), max(right, x2), max(bottom, y2)

    regions = {}
    for name, (x1, y1, x2, y2) in boxes.items():
        left, top = x1 * width // view_width, y1 * height // view_height
        right, bottom = ceil(x2 * width / view_width), ceil(y2 * height / view_height)

        # 四周多留半行，便于对照文字周围的背景。这个余量不计入字高。
        margin = ceil((bottom - top) / 2)
        left, top = max(0, left - margin), max(0, top - margin)
        right, bottom = min(width, right + margin), min(height, bottom + margin)
        regions[name] = [left, top, right - left, bottom - top]
    return dict(hud_seq=current["seq"], hud_text=regions)
