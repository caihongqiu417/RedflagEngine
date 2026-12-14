"""用两条横穿道路的线测一名角色的速度。坐标和路程用米，时间用秒。"""
import math


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def coordinates(point, count):
    return isinstance(point, list) and len(point) == count and all(map(number, point))


class Route:
    """只跟踪第一次正向通过。保留相邻两帧，转弯时逐段累加实际走过的路。"""

    def __init__(self, rule):
        if not isinstance(rule, dict) or type(rule.get("actor")) not in (str, int) or not str(rule["actor"]).strip():
            raise ValueError("请在路段配置中指定角色编号 actor。")
        self.rule = rule
        self.actor = str(rule["actor"])
        self.start = rule.get("start_xz")
        end = rule.get("end_xz")
        if not coordinates(self.start, 2) or not coordinates(end, 2):
            raise ValueError("路段起点和终点各填两个坐标 [X, Z]。")
        self.length = math.dist(self.start, end)
        if not self.length:
            raise ValueError("路段起点和终点不能重合。")
        for key in ("half_width_m", "max_step_m", "speed_mps", "tolerance_mps"):
            if not number(rule.get(key)) or rule[key] < 0 or (key != "tolerance_mps" and not rule[key]):
                raise ValueError(f"请检查路段的 {key}。")

        self.dx = (end[0] - self.start[0]) / self.length
        self.dz = (end[1] - self.start[1]) / self.length
        self.previous = self.begin = self.result = self.problem = None
        self.distance = self.game = self.elapsed = 0.0

    def observe(self, frame):
        if self.result or self.problem:
            return
        self.end = frame["seq"]
        actor = next((a for a in frame["actors"] if str(a["id"]) == self.actor), None)
        if not actor or not coordinates(actor.get("position"), 3):
            if self.begin is not None:
                self.problem = "missing_actor"
            self.previous = None
            return

        # along 是沿道路前进的距离，side 是偏离道路中心线的距离。
        x, _, z = actor["position"]
        x -= self.start[0]
        z -= self.start[1]
        along = x * self.dx + z * self.dz
        side = z * self.dx - x * self.dz
        # 斜向路段的终点投影可能比路长少一个浮点舍入误差。
        if math.isclose(along, self.length):
            along = self.length
        previous = self.previous
        self.previous = frame, along, side
        if previous is None:
            return

        last, old, offset = previous
        # 正好站在起点时，从迈出第一步算起。中途停下来等待的时间仍计入全程。
        if self.begin is None:
            if not old <= 0 < along:
                return
            self.begin = last["seq"]
            self.name = actor.get("name", "")
            first = -old / (along - old)
        else:
            first = 0.0

        step = math.hypot(along - old, side - offset)
        self.problem = self.check_step(last, frame, step)
        if self.problem:
            return

        # 角色通常在两帧之间越线。时间和路程都只取落在两条线之间的那一段。
        arrived = along >= self.length
        stop = (self.length - old) / (along - old) if arrived else 1.0
        if along < 0 or any(abs(offset + (side - offset) * t) > self.rule["half_width_m"] for t in (first, stop)):
            self.problem = "route_left"
            return

        fraction = stop - first
        self.game += (frame["game_seconds"] - last["game_seconds"]) * fraction
        self.elapsed += (frame["seconds"] - last["seconds"]) * fraction
        self.distance += step * fraction
        if not arrived:
            return

        speed = self.distance / self.game
        target, tolerance = self.rule["speed_mps"], self.rule["tolerance_mps"]
        self.result = {"actor": self.actor, "actor_name": self.name, "from": self.begin, "to": frame["seq"],
                       "distance_m": self.distance, "game_seconds": self.game, "seconds": self.elapsed, "speed_mps": speed,
                       "target_mps": target, "tolerance_mps": tolerance, "within_target": target - tolerance <= speed <= target + tolerance}
        if not self.result["within_target"]:
            self.problem = "route_speed"

    def check_step(self, last, frame, step):
        if frame["seq"] != last["seq"] + 1:
            return "timeline_break"
        if (last.get("owner", "agent") != "agent" or frame.get("owner", "agent") != "agent"
                or last.get("generation", 1) != frame.get("generation", 1)):
            return "movement_interrupted"
        if step > self.rule["max_step_m"]:
            return "position_jump"
        for key in ("game_seconds", "seconds"):
            if not number(last.get(key)) or not number(frame.get(key)):
                return "route_clock"
            if frame[key] < last[key] or (step and frame[key] == last[key]):
                return "route_clock"
