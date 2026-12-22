"""在维修站和维修间的副本中由 MCP 提案，用 Forge 的保存入口应用，再由 MCP 撤销。"""
import asyncio
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "scripts/redflag_mcp"
sys.path.insert(0, str(TOOLS))
import forge_review


async def check(project, source, asset, selector, before, after, edit):
    path = project / asset
    path.parent.mkdir(parents=True)
    shutil.copyfile(source / asset, path)
    original = path.read_bytes()
    params = StdioServerParameters(command=sys.executable, args=[str(TOOLS / "server.py")],
                                   env={**os.environ, "REDFLAG_PROJECT": str(project)})
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        key = next(iter(selector[-1]))
        rename = dict(asset=asset, field=selector + [key], before=before, after=after)
        rejected = await client.call_tool("propose_asset_change", dict(intent="测试重命名", operations=[rename]))
        assert rejected.is_error and key in rejected.content[0].text
        assert path.read_bytes() == original and not list(project.glob("captures/changes/*/change.json"))

        field, value, replacement = edit
        operation = dict(asset=asset, field=selector + [field], before=value, after=replacement)
        proposal = await client.call_tool("propose_asset_change", dict(intent="修改选中项", operations=[operation]))
        assert not proposal.is_error, proposal.content
        change = proposal.structured_content["id"]

        # 作者在应用前加了注释，在撤销前又补了一行。
        manual = original + b"\n# author\n"
        path.write_bytes(manual)
        forge_review.execute(dict(action="asset-change", project=str(project), change=change, undo="false"))
        assert path.read_bytes() != manual and path.read_bytes().endswith(b"# author\n")
        path.write_bytes(path.read_bytes() + b"# review\n")
        undone = await client.call_tool("apply_asset_change", dict(change=change, undo=True))
        assert not undone.is_error and path.read_bytes() == manual + b"# review\n"
        print(f"PASS {asset}  protected {key}, changed and restored {field}")


async def main():
    with TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        await check(work / "station", ROOT / "RedflagForge", "assets/ai/watt.tree.yaml",
                    ["Nodes", {"ID": 4}], 4, 5, ("Name", "收集物资", "收集补给"))
        await check(work / "room", ROOT / "examples/valve-room", "assets/ui/panel.yaml",
                    ["Elements", {"Text": "prompt"}], "prompt", "other", ("Font", 26, 28))


if __name__ == "__main__":
    asyncio.run(main())
