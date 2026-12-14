"""比较声卡实际读过的采样和同一句话的播放事件。"""
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/redflag_mcp"))
from playtest import append_event
from playtest_metrics import assess


LINE = [("requested", None), ("submitted", 0), ("first_voice", 160), ("finished", 320)]


def recording(path, voice, truncate):
    # 16 kHz 单声道。前 80 个采样静音，设备读到第 81 个采样才算出声。
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(bytes(80 * 2) + struct.pack("<h", voice) * 240)
    if truncate:
        # 头部仍声明 320 个采样，实际只写完一半。
        path.write_bytes(path.read_bytes()[:-320])


class SpeechTests(unittest.TestCase):
    def check(self, expected, events=LINE, *, speaker="42", voice=-800, truncate=False, split=False, **rule):
        with TemporaryDirectory() as work:
            folder = Path(work)
            for seq, (event, samples) in enumerate(events, 1):
                append_event(folder / "frames.jsonl", dict(seq=seq, seconds=seq / 100, frame_ms=10,
                             actors=[dict(id="1", position=[0, 0, 0])], events=[], inputs=[]))

                # 拆成两句时，两份 WAV 都有效，但没有一句从提交一直记录到出声。
                line = 2 if split and seq >= 3 else 1
                key = f"1-{speaker}-{line}"
                file = f"speech-{key}.wav" if samples is not None else None
                if file and not (folder / file).exists():
                    recording(folder / file, voice, truncate)
                append_event(folder / "media.jsonl", dict(kind="audio", id=key, entity=speaker, event=event,
                             seq=seq, seconds=seq / 100, generation=1, rate_hz=16000, file=file, device_samples=samples))

            result = assess(folder, {"actor": "1", "checks": {"speech": dict(actor="42", **rule)}})
            self.assertEqual(result["verdict"], expected, result["findings"])
            self.assertEqual(bool(result["findings"]), expected == "findings")

    def test_finished(self):
        self.check("met_checks", finish=True)
        self.check("met_checks", events=LINE[:3] + [("buffer_gap", 200), LINE[-1]], finish=True)
        self.check("findings", events=LINE[:3] + [("finished", 200)], finish=True)

    def test_no_voice_reached_device(self):
        self.check("findings", voice=0)
        self.check("findings", events=LINE[:2])
        self.check("findings", events=[("requested", None), ("failed", None)])
        self.check("findings", events=LINE[:2] + [("first_voice", 80), ("finished", 320)])
        self.check("findings", events=LINE[:2] + [("first_voice", 321), ("finished", 320)])
        self.check("findings", events=[("requested", None), ("cancelled", None)])

    def test_wrong_setting_type(self):
        with self.assertRaises(ValueError):
            self.check("findings", finish="false")

    def test_interrupted_after_first_sound(self):
        stopped = LINE[:3] + [("stopped", 200)]
        self.check("met_checks", events=stopped)
        self.check("findings", events=stopped, finish=True)

    def test_wrong_actor_or_different_line(self):
        self.check("findings", speaker="43")
        self.check("findings", split=True, finish=True)

    def test_truncated_recording(self):
        self.check("findings", truncate=True, finish=True)


if __name__ == "__main__":
    unittest.main()
