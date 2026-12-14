"""玩家站着不动时，按同伴经过两条线的时刻核对实际走速。"""
import csv
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/redflag_mcp"))
from playtest import append_event
from playtest_metrics import assess
from playtest_route import Route
from creation_reviews import read


def frames(xs):
    for seq, x in enumerate(xs, 1):
        player = dict(id="1101", name="玩家", position=[0, 0, 0])
        companion = dict(id="1102", name="同伴", position=[x, 0, 0])
        yield dict(seq=seq, seconds=seq * 2, game_seconds=seq, frame_ms=2000,
                   actors=[player, companion], owner="agent", generation=1, inputs=[], events=[])


def measure(records, baseline=None, **settings):
    route = dict(actor="1102", start_xz=[0, 0], end_xz=[2, 0], half_width_m=.5,
                 max_step_m=1.5, speed_mps=1., tolerance_mps=.05)
    route.update(settings)
    with TemporaryDirectory() as work:
        folder = Path(work)
        for row in records:
            append_event(folder / "frames.jsonl", row)
        return assess(folder, {"actor": "1101", "checks": {"route": route}}, baseline)


class RouteTests(unittest.TestCase):
    def test_interpolate_crossings_and_measure_the_companion(self):
        report = measure(frames([-1.25, -.25, .75, 1.75, 2.75, 3.75]))
        self.assertEqual(report["verdict"], "met_checks")
        self.assertEqual(report["travel_m"], 0)
        route = report["route"]
        self.assertEqual((route["actor"], route["actor_name"]), ("1102", "同伴"))

        # 第 2.25 秒进，4.25 秒出。录制时钟走得比游戏快一倍。
        self.assertEqual((route["from"], route["to"]), (2, 5))
        self.assertAlmostEqual(route["distance_m"], 2)
        self.assertAlmostEqual(route["game_seconds"], 2)
        self.assertAlmostEqual(route["seconds"], 4)
        self.assertAlmostEqual(route["speed_mps"], 1)

    def test_bends_count_in_the_ground_plane(self):
        # 沿负 Z 前进，每走 1 米向左或向右偏 0.3 米，忽略地面高度的变化。
        rows = list(frames([-.25, .75, 1.75, 2.75]))
        for index, row in enumerate(rows):
            point = row["actors"][1]["position"]
            point[:] = [3 + .3 * (index % 2), index, -1 - point[0]]
        report = measure(rows, start_xz=[3, -1], end_xz=[3, -3])
        self.assertEqual(report["verdict"], "met_checks")
        self.assertAlmostEqual(report["route"]["distance_m"], 2 * math.hypot(1, .3))

    def test_stop_exactly_on_a_diagonal_finish_line(self):
        rows = list(frames([0, .5, 1]))
        for row in rows:
            point = row["actors"][1]["position"]
            point[2] = point[0]
        report = measure(rows, end_xz=[1, 1], speed_mps=math.sqrt(2) / 2)
        self.assertEqual(report["verdict"], "met_checks")
        self.assertAlmostEqual(report["route"]["distance_m"], math.sqrt(2))

    def test_stop_counts_toward_elapsed_time(self):
        report = measure(frames([-.5, .5, .5, 1.5, 2.5]))
        self.assertEqual(report["verdict"], "findings")
        self.assertEqual(report["findings"][0]["kind"], "route_speed")
        self.assertFalse(report["route"]["within_target"])
        self.assertAlmostEqual(report["route"]["game_seconds"], 3)
        self.assertAlmostEqual(report["route"]["speed_mps"], 2 / 3)

    def test_compare_same_route(self):
        before = measure(frames([-.5, .5, 1.5, 2.5]))
        after = measure(frames([-.5, .5, .5, 1.5, 2.5]), before)
        self.assertAlmostEqual(after["route"]["baseline_mps"], 1)
        self.assertAlmostEqual(after["route"]["delta_mps"], -1 / 3)
        same = measure(frames([-.5, .5, 1.5, 2.5]), before)
        self.assertEqual(same["route"]["delta_mps"], 0)

    def test_missing_game_clock_cannot_supply_a_baseline(self):
        rows = list(frames([-.5, .5, 1.5, 2.5]))
        for row in rows:
            del row["game_seconds"]
        old = measure(rows)
        self.assertEqual(old["findings"][0]["kind"], "route_clock")
        self.assertIsNone(old["route"])
        new = measure(frames([-.5, .5, 1.5, 2.5]), old)
        self.assertNotIn("delta_mps", new["route"])

    def test_invalid_settings(self):
        for settings in (dict(actor=""), dict(end_xz=[0, 0]), dict(start_xz=[1]), dict(half_width_m=0),
                         dict(max_step_m=-1), dict(tolerance_mps=math.inf), dict(speed_mps=True),
                         dict(speed_mps="fast"), dict(half_width_m=None)):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                measure(frames([-.5, .5, 1.5, 2.5]), **settings)

    def assert_unmeasured(self, rows):
        report = measure(rows)
        self.assertEqual(report["verdict"], "findings")
        self.assertIsNone((report.get("route") or {}).get("speed_mps"))

    def test_incomplete_or_wrong_way(self):
        for xs in ([2.5, 1.5, .5, -.5], [.5, 1.5, 2.5], [-.5, .5, 1.5], [-.5, .1, 1.9, 2.5]):
            with self.subTest(xs=xs):
                self.assert_unmeasured(frames(xs))

    def test_interrupted_crossing(self):
        for problem in ("handoff", "generation", "missing_actor", "missing_frame", "off_route",
                        "missing_position", "missing_time", "frozen_time"):
            with self.subTest(problem=problem):
                rows = list(frames([-.5, .5, 1., 1.5, 2.5]))
                if problem == "handoff":
                    rows[2]["owner"] = "human"
                elif problem == "generation":
                    for row in rows[2:]:
                        row["generation"] = 3
                elif problem == "missing_actor":
                    rows[2]["actors"].pop()
                elif problem == "missing_frame":
                    del rows[2]
                elif problem == "off_route":
                    rows[2]["actors"][1]["position"][2] = .6
                elif problem == "missing_position":
                    rows[2]["actors"][1]["position"] = None
                elif problem == "missing_time":
                    rows[2]["game_seconds"] = None
                else:
                    rows[2]["game_seconds"] = rows[1]["game_seconds"]
                self.assert_unmeasured(rows)


class RecordedRoutes(unittest.TestCase):
    def test_recompute_from_forge_evidence(self):
        project = Path(__file__).resolve().parents[1]
        for case, speeds in (("ai-route-walk", (1.5, 1.5)), ("ai-route-crouch", (1.5, 1.0)),
                             ("ai-route-operator", (2., 1.5))):
            read(project, case)  # 先核对证据文件指纹。
            folder = project / "output/validation" / case
            for key, speed in zip(("baseline", "session"), speeds):
                with self.subTest(case=case, key=key):
                    receipt = json.loads((folder / f"{key}.json").read_bytes())
                    route = Route(receipt["rules"]["checks"]["route"])
                    with (folder / f"{key}.csv").open(encoding="utf8") as file:
                        for row in csv.DictReader(file):
                            actor = dict(id=row["id"], position=[float(row[axis]) for axis in "xyz"])
                            route.observe(dict(seq=int(row["seq"]), actors=[actor], seconds=float(row["seconds"]),
                                               game_seconds=float(row["game_seconds"])))
                    saved = receipt["assessment"]["route"]
                    for name in ("from", "to", "within_target"):
                        self.assertEqual(route.result[name], saved[name])
                    for name in ("distance_m", "game_seconds", "speed_mps"):
                        self.assertAlmostEqual(route.result[name], saved[name])
                    self.assertAlmostEqual(route.result["speed_mps"], speed, places=4)


if __name__ == "__main__":
    unittest.main()
