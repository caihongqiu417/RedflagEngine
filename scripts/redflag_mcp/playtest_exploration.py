"""逐帧观察一次按键期间的角色。试玩选下一步和事后评测读取相同的游戏回执。"""
import math

from playtest_route import coordinates


def action_keys(profile):
    # 外部客户端只传按键。同一个键有几种用法时，保留按键，不猜动作名。
    choices = {}
    for name, action in profile.get("actions", {}).items():
        key = action["key"]
        choices[key] = name if key not in choices else None
    return choices


class Exploration:
    """试玩和回看共用同一段轨迹，跟踪角色到达的位置和重复操作的结果。"""

    def __init__(self, profile):
        self.actor = str(profile["actor"])
        self.keys = action_keys(profile)
        movement = profile.get("checks", {}).get("movement", {})
        self.goals = {name: rule["until_event"] for name, rule in movement.items()
                      if isinstance(rule, dict) and rule.get("until_event")}
        self.arrivals = {}
        self.probes = []
        self.previous = None
        self.held = set()
        self.reset()

    def reset(self):
        self.current = None
        self.first = None
        self.pending = None

    def track_arrivals(self, frame, moved):
        # 进入操作范围时 W 可能还没松开。这一步可以继续走，松键后再移动就要重新确认到达。
        if moved and self.arrivals:
            goal = self.goals.get(self.current["choice"]) if self.current else None
            hit = self.arrivals.get(goal)
            self.arrivals = {}
            if hit and hit["seq"] > self.current["from"]:
                self.arrivals[goal] = hit

        for event in frame["events"]:
            name = event["kind"]
            if name in self.arrivals or name not in self.goals.values() or str(event.get("entity")) != self.actor:
                continue

            # 原地重复触发时保留第一次到达的帧号。旧帧和正在等回复的请求仍持有上一份记录。
            self.arrivals = {**self.arrivals, name: dict(kind=name, entity=self.actor, seq=frame["seq"])}

    def observe(self, frame, actor):
        seq = frame["seq"]
        generation = frame.get("generation", 1)
        previous = self.previous
        self.previous = None
        if (frame.get("owner", "agent") != "agent" or "seconds" not in frame or
                not actor or not coordinates(actor.get("position"), 3)):
            self.held.clear()
            self.arrivals = {}
            self.reset()
            return

        now = frame["seconds"]
        self.previous = (seq, generation, now, actor)
        if not previous or previous[0] + 1 != seq or previous[1] != generation or previous[2] > now:
            self.held.clear()
            self.arrivals = {}
            self.reset()
            self.track_arrivals(frame, moved=False)
            return

        before = previous[3]
        if self.goals:
            self.track_arrivals(frame, before["position"] != actor["position"])

        # 同时按两个键时，无法把这一步的变化归到某一个键上。等全部松开再看下一步。
        inputs = frame.get("inputs", [])
        was_held = bool(self.held)
        for item in inputs:
            if item["op"] == "hold":
                self.held.add(item.get("key"))
            elif item["op"] == "release":
                self.held.discard(item.get("key"))

        if inputs:
            item = inputs[0]
            key, op = item.get("key"), item["op"]
            if len(inputs) != 1 or item.get("owner") != "agent" or key not in self.keys:
                self.reset()
                return
            if op in ("hold", "tap") and not was_held and "id" in item:
                self.current = {"key": key, "choice": self.keys[key], "op": op, "input": item["id"],
                                "from": seq - 1, "generation": generation, "before": before["position"],
                                "peak_m": 0., "state_changed": False, "events": []}
            elif op != "release" or not self.current or self.current["key"] != key:
                self.reset()
                return

        events = [e["kind"] for e in frame["events"] if e["kind"] not in ("frame_cost", "lease_expired")
                  and str(e.get("entity", "")) in ("", self.actor)]
        if not self.current:
            # 等模型回答时发生的开门、重生或位置变化，也会结束上一组尝试。
            if events or actor != before:
                self.reset()
            return

        # 角色可能先走出去又回到原地，或者捡起东西后站着不动。
        step = self.current
        step["peak_m"] = max(step["peak_m"], math.dist(step["before"], actor["position"]))
        if actor != before:
            step["state_changed"] |= any(actor.get(k) != before.get(k) for k in actor.keys() | before.keys()
                                         if k != "position")
        for event in events:
            if event not in step["events"]:
                step["events"].append(event)
        if not self.held:
            step.update(to=seq, after=actor["position"])
            self.finish(step)
            return step

    def finish(self, step):
        self.current = None
        if self.pending:
            # 只比较紧接着的那一步。外部客户端若第三次仍按原键，之后的换键不再归到这里。
            if step["key"] != self.pending["attempts"][0]["key"]:
                self.pending["alternative"] = step
            self.pending = None

        if step["peak_m"] or step["state_changed"] or step["events"]:
            self.first = None
        elif self.first and self.first["key"] == step["key"] and self.first["op"] == step["op"]:
            self.pending = {"attempts": [self.first, step], "alternative": None}
            self.probes.append(self.pending)
            self.first = None
        else:
            self.first = step
