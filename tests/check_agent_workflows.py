"""用仓库的 Claude Code 配置连接服务，在临时游戏中读取工作流和试玩画面。"""
import asyncio
import base64
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters, stdio_client
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]


async def check(project):
    config = json.loads((ROOT / ".mcp.json").read_bytes())["mcpServers"]["redflag"]
    # 从子目录发起连接，和开发者在引擎某个模块中打开 Claude Code 一样。
    server = StdioServerParameters(command=config["command"], args=config["args"], cwd=ROOT / "scripts",
                                   env=dict(os.environ, REDFLAG_PROJECT=str(project)))
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        handshake = await client.initialize()
        assert "get_workflow" in handshake.instructions
        tools = {tool.name for tool in (await client.list_tools()).tools}

        async def call(tool, **args):
            result = await client.call_tool(tool, args)
            assert not result.is_error, result.content
            return result

        caps = (await call("get_capabilities")).structured_content
        assert Path(caps["project"]) == project and caps["playtest"]["profiles"] == ["test.json"]
        covered = {"get_workflow", "get_capabilities"}
        for topic in caps["workflows"]:
            guide = (await call("get_workflow", topic=topic)).structured_content
            covered.update(guide["tools"])
            for name in guide["skills"]:
                note = (await call("get_workflow", topic=name)).structured_content
                assert note["text"] == (ROOT / note["source"]).read_text(encoding="utf-8")
        assert tools == covered, tools ^ covered
        profile = await call("inspect_playtest_profile", profile="test.json")
        assert profile.structured_content == {"actor": "41"}

        folder = project / "captures/playtests/test"
        originals = {seq: (folder / f"images/{seq}.jpg").read_bytes() for seq in (4, 20)}

        async def image(seq, **options):
            return (await call("read_playtest_image", session="test", seq=seq, **options)).content

        def check_source(info, expected):
            data = json.loads(info.text)
            assert (data["seq"], data["seq_end"]) == (expected, expected + 1)
            assert data["source"] == "game client" and data["client_size"] == [1920, 1080]
            assert data["image_size"] == [13, 9]
            assert data["image_sha256"] == hashlib.sha256(originals[expected]).hexdigest()
            return data

        assert [block.type for block in await image(3)] == ["text"]
        for seq, expected in [(5, 4), (19, 4), (20, 20), (None, 20)]:
            info, photo = await image(seq)
            data = check_source(info, expected)
            assert "hud_text" not in data and "hud_seq" not in data
            assert photo.type == "image" and photo.mime_type == "image/jpeg"
            assert base64.b64decode(photo.data) == originals[expected]

        # 区域按 JPEG 的像素选取。对照解码后的原图，避免把 JPEG 压缩误差算成裁剪错误。
        async def check_region(seq, expected, region):
            info, photo = await image(seq, region=region)
            data = check_source(info, expected)
            assert data["region"] == region
            assert photo.type == "image" and photo.mime_type == "image/png"
            x, y, width, height = region
            png = base64.b64decode(photo.data)
            with Image.open(BytesIO(originals[expected])) as source, Image.open(BytesIO(png)) as part:
                assert part.format == "PNG" and part.size == (width, height)
                assert part.convert("RGB").tobytes() == source.crop((x, y, x + width, y + height)).tobytes()
            return data

        await check_region(19, 4, [3, 2, 5, 4])
        await check_region(None, 20, [12, 8, 1, 1])

        def write_hud(*changes):
            with (folder / "hud.jsonl").open("wb") as stream:
                for seq, labels in changes:
                    row = dict(seq=seq, size=[32, 27], text=labels)
                    stream.write(json.dumps(row).encode() + b"\n")
                stream.write(b'{"seq":')  # 游戏还在写下一次变化。

        # 查第 19 帧只能取到第 4 帧的图。第 6 帧文字已经移到右下角，不能用它来裁旧图。
        before = [["key", 8, 9, 11, 18], ["key", 20, 9, 24, 18], ["角标", 0, 0, 4, 5]]
        after = [["key", 28, 22, 32, 27]]
        write_hud((3, before), (6, after))

        # 第 4 帧两段同名文字合起来高 3 像素，四周各留 2 像素。靠近边角时只取图内的部分。
        cases = [
            (19, 4, 3, {"key": [1, 1, 11, 7], "角标": [0, 0, 3, 3]}),
            (None, 20, 6, {"key": [10, 6, 3, 3]}),
        ]
        for seq, expected, change, labels in cases:
            info, _ = await image(seq)
            data = check_source(info, expected)
            assert data["hud_seq"] == change and data["hud_text"] == labels

            part = await check_region(data["seq"], expected, data["hud_text"]["key"])
            assert part["hud_seq"] == change and part["hud_text"] == labels

        unavailable = [
            (4, [(3, before), (5, after)]),  # 采集结束那一帧文字移了位置。
            (20, [(6, after), (20, [])]),    # 文字已经隐藏。
            (4, [(6, after)]),               # 截图时文字还没出现。
        ]
        for expected, changes in unavailable:
            write_hud(*changes)
            info, _ = await image(expected)
            data = check_source(info, expected)
            assert "hud_text" not in data and "hud_seq" not in data

        for region in ([12, 0, 2, 1], [0, 8, 1, 2], [-1, 0, 1, 1], [0, -1, 1, 1],
                       [0, 0, 0, 1], [0, 0, 1, 0], [0, 0, -1, 1], [0, 0, 1, -1],
                       [0.5, 0, 1, 1], [], [0, 0, 1], [0, 0, 1, 1, 2]):
            result = await client.call_tool("read_playtest_image", {"session": "test", "region": region})
            assert result.is_error, region
        for seq, original in originals.items():
            assert (folder / f"images/{seq}.jpg").read_bytes() == original

        result = await client.call_tool("read_playtest_image", {"session": "../test-other"})
        assert result.is_error

        (folder.parent.parent / "file.jpg").write_bytes(originals[4])
        (folder / "media.jsonl").write_text('{"seq":30,"image":"../../file.jpg"}\n', encoding="utf-8")
        for options in ({}, {"region": [0, 0, 1, 1]}):
            result = await client.call_tool("read_playtest_image", {"session": "test", **options})
            assert result.is_error
        print(f"PASS  {len(tools)} tools, {len(caps['workflows'])} workflows, profile, JPEG and HUD regions over stdio")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        project = Path(temp).resolve() / "样例 Game"
        profiles = project / "assets/playtests"
        profiles.mkdir(parents=True)
        (profiles / "test.json").write_text('{"actor":"41"}', encoding="utf-8")
        folder = project / "captures/playtests/test"
        (folder / "images").mkdir(parents=True)
        (folder / "session.json").write_text("{}", encoding="utf-8")
        with (folder / "media.jsonl").open("wb") as stream:
            for seq in (4, 20):
                name = f"images/{seq}.jpg"
                photo = Image.new("RGB", (13, 9))
                photo.putdata([(x * 17, y * 25, seq * 10) for y in range(9) for x in range(13)])
                photo.save(folder / name)
                record = dict(seq=seq, seq_end=seq + 1, image=name, source="game client", client_size=[1920, 1080])
                stream.write(json.dumps(record).encode() + b"\n")
            stream.write(b'{"seq":')  # 采集进程还没有写完下一条记录。
        asyncio.run(check(project))
