"""只保留 Forge 的创作记录，检查外部助手还能否通过 MCP 查看原图和局部。"""
import asyncio
import base64
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters, stdio_client
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]


async def check(project):
    case = "panel"
    folder = project / "output/validation" / case
    (folder / "实拍").mkdir(parents=True)
    (project / "assets").mkdir()

    # 同一个位置在修改前后颜色不同，能发现读错图或裁偏一个像素。
    before, after = "实拍/before.jpg", "实拍/after.png"
    picture = Image.new("RGB", (13, 9))
    picture.putdata([(x * 17, y * 25, 80) for y in range(9) for x in range(13)])
    picture.save(folder / before)
    picture.putalpha(129)
    picture.save(folder / after)
    (folder / "note.txt").write_text("作者核对过字号。", encoding="utf-8")
    originals = {name: (folder / name).read_bytes() for name in (before, after)}

    record = dict(title="操作提示", intent="放大提示文字",
                  systems=[dict(name="界面", change="增大字号")],
                  steps=[dict(action="打开面板", expect="文字完整")],
                  evidence=[dict(file=before, label="修改前"), dict(file=after, label="修改后"),
                            dict(file="note.txt", label="审阅意见")])
    server = StdioServerParameters(command=sys.executable, args=[str(ROOT / "scripts/redflag_mcp/server.py")],
                                   env=dict(os.environ, REDFLAG_PROJECT=str(project)))
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()

        async def call(tool, **args):
            result = await client.call_tool(tool, args)
            assert not result.is_error, result.content
            return result

        async def rejected(file, **options):
            result = await client.call_tool("read_review_image", dict(case=case, file=file, **options))
            assert result.is_error and not any(item.type == "image" for item in result.content), file

        await call("publish_creation_review", case=case, description=record)
        review = (await call("get_creation_review", case=case)).structured_content
        assert not (project / "captures/playtests").exists()
        for item in review["evidence"][:2]:
            name = item["file"]
            raw = originals[name]
            assert item["sha256"] == hashlib.sha256(raw).hexdigest()
            for options in ({}, {"region": [3, 2, 5, 4]}):
                result = await call("read_review_image", case=case, file=name, **options)
                info, photo = result.content
                data = json.loads(info.text)
                assert (data["case"], data["file"]) == (case, name)
                assert data["image_sha256"] == item["sha256"] and data["image_size"] == [13, 9]
                assert photo.type == "image"
                received = base64.b64decode(photo.data)
                if not options:
                    assert photo.mime_type == ("image/jpeg" if name == before else "image/png")
                    assert received == raw
                    continue

                # JPEG 必须先解码再对照，PNG 的透明度也要保留。
                assert photo.mime_type == "image/png" and data["region"] == options["region"]
                with Image.open(BytesIO(raw)) as source, Image.open(BytesIO(received)) as part:
                    assert part.format == "PNG" and part.size == (5, 4)
                    assert part.convert("RGBA").tobytes() == source.crop((3, 2, 8, 6)).convert("RGBA").tobytes()

            assert (folder / name).read_bytes() == raw

        # 仅有同样的图片内容不够，文件名也要出现在证据清单中。
        (folder / "other.jpg").write_bytes(originals[before])
        await rejected("other.jpg")
        await rejected("note.txt")
        await rejected(after, region=[12, 8, 2, 1])

        path = folder / before
        picture.convert("RGB").transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(path)
        assert path.read_bytes() != originals[before]
        await rejected(before)
        await rejected(before, region=[0, 0, 1, 1])

        # 让清单的哈希与替换后的数据一致，单独检查把 PNG 改名为 JPG 的情况。
        path.write_bytes(originals[after])
        review["evidence"][0]["sha256"] = hashlib.sha256(originals[after]).hexdigest()
        (folder / "creation.review.json").write_text(json.dumps(review), encoding="utf-8")
        await rejected(before)
        print("PASS  MCP review images without a live session, original bytes, pixels and evidence checks")


if __name__ == "__main__":
    with TemporaryDirectory() as scratch:
        asyncio.run(check(Path(scratch).resolve() / "独立样例"))
