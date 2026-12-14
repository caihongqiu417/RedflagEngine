"""按实际绘制位置核对提示的高度和事件前后的画面变化。"""
from bisect import bisect_left, bisect_right
from math import ceil, isfinite
from operator import itemgetter

from PIL import Image, ImageChops, ImageStat

from playtest import rows


#========== 从窗口坐标换算到截图像素 ==========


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


#========== 实测字高与试改字号 ==========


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


#========== 游戏事件前后的提示 ==========


def measure_change(folder, changes, name, before, after):
    images, boxes = [], []
    for shot in (before, after):
        layout = layout_at(changes, shot)
        if not layout:
            return
        with Image.open(folder / shot["file"]) as source:
            image = source.convert("L")
        matches = [box for key, box in pixel_boxes(layout, image.size) if key == name]
        if len(matches) != 1 or image.crop(matches[0]).getcolors(maxcolors=1) is not None:
            return
        images.append(image)
        boxes.append(matches[0])

    if images[0].size != images[1].size:
        return

    # “打开阀门”和“阀门已打开”宽度不同。两张图取完全相同的位置，不拉伸任何一行字。
    a, b = boxes
    if a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]:
        return
    box = min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])
    x, y, w, h = region(box, images[0].size)
    area = (box[2] - box[0]) * (box[3] - box[1])
    if area == w * h:
        return

    # 画面一起变亮时，字外面的背景也会变。用外圈的平均灰度差估计这部分变化。
    outer = x, y, x + w, y + h
    diff = ImageChops.difference(images[0].crop(outer), images[1].crop(outer))
    ink = diff.crop((box[0] - x, box[1] - y, box[2] - x, box[3] - y))
    total = ImageStat.Stat(ink).sum[0]
    background = (ImageStat.Stat(diff).sum[0] - total) / (w * h - area)
    return dict(before=before["seq"], after=after["seq"], region=[x, y, w, h], box=list(box),
                inside=total / area, outside=background, delta=max(0., total / area - background))


def event_pictures(pictures, clock, events, index, sample):
    """截到事件发生那一帧时，窗口可能还在显示上一帧。只用完全位于事件两侧的实拍。"""
    seq, now = events[index]["seq"], events[index]["seconds"]
    left = bisect_left(pictures, seq, key=itemgetter("seq_end")) - 1
    right = bisect_right(pictures, seq, key=itemgetter("seq"))
    if left < 0 or right >= len(pictures):
        return

    start, end = pictures[left]["seq"], pictures[right]["seq_end"]
    if start not in clock or end not in clock:
        return
    # 两次同类事件之间没拍到图时，不能把同一对图片算成两次成功。
    if index and events[index - 1]["seq"] >= start:
        return
    if index + 1 < len(events) and events[index + 1]["seq"] <= end:
        return

    # 记录采集最早和最晚的时间。即使两张图相隔太久，也能知道应该补录哪一侧。
    sample.update(before_s=now - clock[start], after_s=clock[end] - now)
    if max(sample["before_s"], sample["after_s"]) > sample["within_s"]:
        return
    return pictures[left], pictures[right]


def check_changes(folder, rules, events, pictures, clock, finding):
    changes = list(rows(folder / "hud.jsonl"))
    result = []
    if not isinstance(rules, list) or not rules:
        raise ValueError("hud_changes 需要填写一组事件和对应的文字名。")
    for rule in rules:
        if not isinstance(rule, dict) or not all(isinstance(rule.get(k), str) and rule[k].strip() for k in ("event", "text")):
            raise ValueError("每项 hud_changes 都要有 event 和 text。")
        limit, seconds = rule.get("min_delta"), rule.get("within_s")
        if type(limit) not in (int, float) or not 0 < limit <= 255:
            raise ValueError("min_delta 是截图的灰度差，须大于 0 且不超过 255。")
        if type(seconds) not in (int, float) or not isfinite(seconds) or seconds <= 0:
            raise ValueError("within_s 是事件前后各允许相隔的秒数，须为正数。")

        name, kind = rule["text"], rule["event"]
        matches = [e for e in events if e["kind"] == kind and
                   ("entity" not in rule or str(e["entity"]) == str(rule["entity"]))]
        if not matches:
            finding("hud_change_not_observed", None, None, text=name, event=kind)
        for i, event in enumerate(matches):
            seq = event["seq"]
            entry = dict(event=kind, seq=seq, text=name, entity=event["entity"], min_delta=limit, within_s=seconds)
            result.append(entry)
            pair = event_pictures(pictures, clock, matches, i, entry)
            sample = measure_change(folder, changes, name, *pair) if pair else None
            if not sample:
                finding("hud_change_not_observed", seq, seq, **entry)
                continue
            entry.update(sample)
            if sample["delta"] < limit:
                finding("hud_change_too_small", pair[0]["seq"], pair[1]["seq_end"], event=kind, seq=seq, text=name,
                        delta=sample["delta"], min_delta=limit)
    return result
