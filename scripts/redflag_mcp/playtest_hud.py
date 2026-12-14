"""核对截图中的 HUD。量的是字形和阴影的范围，遮挡和内容仍要看图。"""
from bisect import bisect_right
from math import ceil
from operator import itemgetter

from playtest import rows


def layout_at(changes, shot):
    # 采集途中位置发生变化，无法确定截图对应哪次绘制。
    end = shot.get("seq_end", shot["seq"])
    index = bisect_right(changes, end, key=itemgetter("seq")) - 1
    if index >= 0 and changes[index]["seq"] <= shot["seq"]:
        return changes[index]


def pixel_boxes(layout, image_size):
    width, height = image_size
    view_width, view_height = layout["size"]
    for name, x1, y1, x2, y2 in layout["text"]:
        left, top = x1 * width // view_width, y1 * height // view_height
        right, bottom = ceil(x2 * width / view_width), ceil(y2 * height / view_height)
        yield name, (left, top, right, bottom)


def region(box, image_size):
    # 四周多留半行，便于对照文字周围的背景。这个余量不计入字高。
    left, top, right, bottom = box
    margin = ceil((bottom - top) / 2)
    left, top = max(0, left - margin), max(0, top - margin)
    right, bottom = min(image_size[0], right + margin), min(image_size[1], bottom + margin)
    return [left, top, right - left, bottom - top]


def text_regions(folder, shot, image_size):
    layout = layout_at(list(rows(folder / "hud.jsonl")), shot)
    if not layout or not layout["text"]:
        return {}

    # 同名提示可能出现在不同位置。查看时把它们一起框出，验收字高时分开测量。
    boxes = {}
    for name, box in pixel_boxes(layout, image_size):
        x1, y1, x2, y2 = box
        left, top, right, bottom = boxes.get(name, box)
        boxes[name] = min(left, x1), min(top, y1), max(right, x2), max(bottom, y2)
    regions = {name: region(box, image_size) for name, box in boxes.items()}
    return dict(hud_seq=layout["seq"], hud_text=regions)


class HudHeights:
    """一局只读一次位置记录。每个指定的提示保留字最小时的截图位置。"""

    def __init__(self, folder, limits):
        self.limits = limits
        self.changes = list(rows(folder / "hud.jsonl"))
        self.samples = {}

    def observe(self, shot, image):
        layout = layout_at(self.changes, shot)
        if not layout:
            return
        for name, box in pixel_boxes(layout, image.size):
            if name not in self.limits:
                continue
            height = box[3] - box[1]
            if name in self.samples and height >= self.samples[name]["height_px"]:
                continue

            # 第一帧可能已提交文字，窗口仍是白屏。整块只有一种颜色时看不到字，另找一张实拍。
            if image.crop(box).getcolors(maxcolors=1) is not None:
                continue
            self.samples[name] = dict(seq=shot["seq"], seq_end=shot.get("seq_end", shot["seq"]),
                                      image_size=list(image.size), region=region(box, image.size),
                                      height_px=height, minimum_px=self.limits[name])

    def check(self, first, last, finding):
        for name, minimum in self.limits.items():
            sample = self.samples.get(name)
            if not sample:
                finding("hud_not_observed", first, last, text=name)
            elif sample["height_px"] < minimum:
                finding("hud_too_small", sample["seq"], sample["seq_end"], text=name,
                        height_px=sample["height_px"], minimum_px=minimum)


def font_hints(fields, samples, trials):
    """按同一段文字上一次实测的比例估算字号。只有项目明确开放的 Font 字段才能调整。"""
    hints = []
    for key, field in fields.items():
        path = field["field"]
        if len(path) < 2 or path[-1] != "Font" or not isinstance(path[-2], dict):
            continue
        name = path[-2].get("Text")
        if name not in samples:
            continue

        sample = samples[name]
        target, height = sample["minimum_px"], sample["height_px"]
        size = field["current"]
        for trial in trials or []:
            if key in trial["fields"] and name in trial.get("hud_px", {}):
                size, height = trial["fields"][key], trial["hud_px"][name]
        if height >= target:
            continue

        # 字体大小与截图中的字高单位不同。缩放和像素取整会造成误差，必须再进游戏实测。
        estimate = ceil(size * target / height)
        if "range" in field:
            estimate = min(estimate, field["range"][1])
        hints.append(f"{key} 上次字号为 {size}，截图中的 {name} 只有 {height} 像素高。"
                     f"目标是截图中至少 {target} 像素，按比例估算可试字号 {estimate}，以复测为准。")
    return hints
