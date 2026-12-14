"""核对首次连接、正式试玩和打包各自需要的文件。这里不启动游戏。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/redflag_mcp"))
import playtest
import project


def connection(game, *args):
    check = ROOT / "scripts/redflag_mcp/check_connection.py"
    return subprocess.run([sys.executable, "-X", "utf8", check, "--project", game, *args],
                          capture_output=True, encoding="utf8", timeout=60)


def check_files(root, game):
    # 空的 exe 不能证明构建完成。Debug 与 Release 也不能互相借用着色器编译库。
    editor = project.editor_path("Debug")
    editor.parent.mkdir(parents=True)
    editor.touch()
    files = project.runtime_files(game, "Debug")
    assert editor.relative_to(root).as_posix() in files["missing_engine"]
    assert len(files["missing_engine"]) == 3 and len(files["missing_scripts"]) == 2

    for name in files["missing_engine"]:
        (root / name).write_bytes(b"test")
    for name in files["missing_project"]:
        (game / name).parent.mkdir(parents=True)
        (game / name).write_bytes(b"test")
    assert not project.runtime_files(game, "Debug")["missing_engine"]
    assert any(name.endswith("/shaderc_shared.dll") for name in project.runtime_files(game, "Release")["missing_engine"])

    # 原生场景无需游戏脚本，带操作员的维修间需要自己的 Sandbox.dll。
    scene = game / "assets/scenes/Valve.redflag"
    native = ROOT / "RedflagForge/assets/scenes/Physics-Workshop.redflag"
    project.check_playtest_files(game, native, "Debug", None)
    custom = game / "RedflagForge.exe"
    custom.write_bytes(b"test")
    gaps = project.runtime_files(game, "Debug", custom)["missing_engine"]
    assert len(gaps) == 2 and any(name.endswith("/mono-2.0-sgen.dll") for name in gaps)
    (game / "mono-2.0-sgen.dll").write_bytes(b"test")
    (game / "shaderc_shared.dll").write_bytes(b"test")
    project.check_playtest_files(game, native, "Debug", custom)
    try:
        project.check_playtest_files(game, scene, "Debug", None)
    except ValueError as error:
        assert "Sandbox.dll" in str(error)
    else:
        raise AssertionError("漏报了维修间缺失的游戏脚本")
    assert "assets/shaders/*.glsl" in project.missing_package_files(game)


def check_interval():
    with patch.dict(os.environ):
        os.environ.pop("REDFLAG_CAPTURE_EVERY", None)
        assert playtest.capture_interval() == 1.5
        os.environ["REDFLAG_CAPTURE_EVERY"] = "0.25"
        assert playtest.capture_interval() == 0.25
        for value in ("0", "-1", "nan", "inf", "unknown"):
            os.environ["REDFLAG_CAPTURE_EVERY"] = value
            try:
                playtest.capture_interval()
            except ValueError as error:
                assert "REDFLAG_CAPTURE_EVERY" in str(error)
            else:
                raise AssertionError(value)


def check_paused_capture(folder):
    import playtest_capture as capture
    from PIL import Image

    # 暂停在第 42 帧。第一次没读到窗口，重试时画面仍是第 42 帧。
    playtest.write_json(folder / "session.json", {"capture_interval_s": 0.25})
    window = Mock(side_effect=[OSError("测试窗口暂不可读"), Image.new("RGB", (12, 8))])
    wait = capture.win32con.WAIT_TIMEOUT
    process = Mock()
    process.WaitForSingleObject.side_effect = [wait, wait, wait, capture.win32con.WAIT_OBJECT_0]
    with patch.multiple(capture, win32event=process, win32api=Mock(), win32process=Mock(GetExitCodeProcess=lambda _: 0),
                        game_window=Mock(return_value=1),
                        client_image=window, current=Mock(return_value={"frame": {"seq": 42, "seconds": 1.0}})):
        with patch.object(capture.time, "monotonic", side_effect=range(20)):
            capture.record(folder, 1)
    assert window.call_count == 2
    assert playtest.read_json(folder / "status.json")["seq"] == 42
    assert [row["seq"] for row in playtest.rows(folder / "media.jsonl")] == [42]


if __name__ == "__main__":
    if Path(sys.executable) != project.PYTHON:
        sys.exit(subprocess.call([project.PYTHON, "-X", "utf8", __file__]))
    check_interval()
    with TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        game = root / "新游戏"
        invalid = connection(game)
        assert invalid.returncode == 1 and "assets" in invalid.stderr and not game.exists()
        shutil.copytree(ROOT / "examples/valve-room", game)
        assert connection(game).returncode == 0
        strict = connection(game, "--require-runtime")
        assert strict.returncode == 1 and "Sandbox.dll" in strict.stdout, strict
        with patch.object(project, "ENGINE", root):
            check_files(root, game)
        if os.name == "nt":
            check_paused_capture(root)
    print("PASS project path, source-only connection, missing scripts, native scenes, build variants and capture interval")
