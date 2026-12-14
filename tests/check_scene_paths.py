"""在维修间项目副本里通过 MCP 发现、修改、打包和撤销同名场景。"""
import asyncio
from functools import partial
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from mcp import ClientSession, StdioServerParameters, stdio_client


ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "scripts/redflag_mcp"
sys.path.insert(0, str(MODULE))
import server


def prepare(project):
    shutil.copytree(ROOT / "examples/valve-room/assets", project / "assets")
    scenes = project / "assets/scenes"
    for area in ("East", "West", "assets/scenes"):
        directory = scenes / area
        directory.mkdir(parents=True)
        shutil.copyfile(scenes / "Valve.redflag", directory / "Room.redflag")
        (directory / "Room.redflag.render.yaml").write_text("ExposureEV: 0\n", encoding="utf8")

    # 外面的文件确实存在。目录链接、绝对路径和上级路径都不能把它变成本项目的场景。
    outside = project.parent / "outside"
    outside.mkdir()
    shutil.copyfile(scenes / "Valve.redflag", outside / "Other.redflag")
    if os.name == "nt":
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", scenes / "link", outside], check=True, capture_output=True)
    else:
        (scenes / "link").symlink_to(outside, target_is_directory=True)


async def exercise(project):
    service = StdioServerParameters(command=sys.executable, args=["-X", "utf8", str(MODULE / "server.py")],
                                    env=dict(os.environ, REDFLAG_PROJECT=str(project)))
    async with stdio_client(service) as streams, ClientSession(*streams) as client:
        await client.initialize()

        async def call(tool, **args):
            result = await client.call_tool(tool, args)
            assert not result.is_error, result.content
            return result.structured_content

        # 原来的短名称、试玩配置中的资产名、依赖清单里的路径都能直接交给下一项操作。
        names = (await call("list_scenes"))["scenes"]
        assert names == ["East/Room.redflag", "Valve.redflag", "West/Room.redflag", "assets/scenes/assets/scenes/Room.redflag"]
        profile = await call("inspect_playtest_profile", profile="valve.json")
        asset = profile["editable"]["walk_speed"]["asset"]
        original_scene = await call("inspect_scene", scene="Valve.redflag")
        assert (await call("inspect_scene", scene=asset))["title"] == original_scene["title"]
        for name in names:
            edges = (await call("scene_dependencies", scene=name))["assets"]
            entry = next(row["asset"] for row in edges if "scene" in row["used_by"])
            assert (await call("scene_dependencies", scene=entry))["assets"] == edges

        # 只改东区，打包时按设定保存子目录。撤销后和原文件逐字节对照。
        east = project / "assets/scenes/East/Room.redflag"
        original = east.read_bytes()
        fields = await call("inspect_scene_fields", scene="East/Room.redflag", entity="102",
                            component="ScriptComponent", proposed={"WalkSpeed": 3.0})
        change = await call("propose_asset_change", intent="只调东区的步速", operations=fields["operations"])
        await call("apply_asset_change", change=change["id"])
        assert east.read_bytes() != original
        assert (project / "assets/scenes/West/Room.redflag").read_bytes() == original
        package = await call("package_scene", scene=fields["asset"])
        with ZipFile(package["archive"]) as archive:
            assert archive.read(fields["asset"]) == east.read_bytes()
            assert fields["asset"] + ".render.yaml" in archive.namelist()
        await call("apply_asset_change", change=change["id"], undo=True)
        assert east.read_bytes() == original

        await call("set_scene_exposure", scene=fields["asset"], original=0, value=.75)
        settings = await call("get_render_settings", scene=r"East\Room.redflag")
        assert settings["file"] == "East/Room.redflag.render.yaml" and settings["settings"]["ExposureEV"] == .75
        assert (await call("get_render_settings", scene="West/Room.redflag"))["settings"]["ExposureEV"] == 0

        for bad in ("Room.redflag", "link/Other.redflag", "../../../outside/Other.redflag",
                    str(project.parent / "outside/Other.redflag"), "assets/scenes/East/../West/Room.redflag"):
            assert (await client.call_tool("inspect_scene", {"scene": bad})).is_error, bad


def check_copy(project):
    # 只检查交给编辑器的路径与副本，截住进程调用，不启动游戏。
    asset = "assets/scenes/East/Room.redflag"
    (project / (asset + ".rfprobes")).write_bytes(b"probe")
    for folder in ("Resources", "mono"):
        (project / folder).mkdir()

    def inspect(command, cwd, **kwargs):
        target = Path(command[command.index("--scene") + 1])
        assert target == cwd / asset
        for suffix in ("", ".render.yaml", ".rfprobes"):
            assert (cwd / (asset + suffix)).read_bytes() == (project / (asset + suffix)).read_bytes()
        return subprocess.CompletedProcess(command, 0, f"Editor: Opened {target.as_posix()}".encode())

    with patch.multiple(server, ROOT=project, FORGE=project, SCENES=project / "assets/scenes", EDITOR=Path(sys.executable)):
        with patch.object(server.playtest, "begin", partial(server.playtest.begin, launch=False)):
            assert server.begin_playtest(asset, "测试东区")["scene"] == asset
            assert server.begin_playtest("East/Room.redflag", "测试东区")["scene"] == asset
        with patch.object(subprocess, "run", inspect):
            assert server.check_scene(asset)["status"] == "completed"


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        project = Path(work).resolve() / "Workshop"
        prepare(project)
        asyncio.run(exercise(project))
        if os.name == "nt":
            check_copy(project)
    print("PASS scene names, asset paths, same-name edits, package, undo and project isolation")
