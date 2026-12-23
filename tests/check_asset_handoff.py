"""让两个独立的 MCP 客户端交接同一笔资产修改，验证过期版本不能应用或撤销。"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]


async def call(client, tool, **args):
    result = await client.call_tool(tool, args)
    assert not result.is_error, result.content
    return result.structured_content


async def check(project):
    tree = Path("assets/ai/watt.tree.yaml")
    panel = Path("assets/ui/panel.yaml")
    for folder, asset in (("RedflagForge", tree), ("examples/valve-room", panel)):
        (project / asset).parent.mkdir(parents=True)
        shutil.copyfile(ROOT / folder / asset, project / asset)

    edits = [
        dict(asset=tree.as_posix(), field=["Nodes", {"ID": 4}, "Name"], before="收集物资", after="寻找补给"),
        dict(asset=panel.as_posix(), field=["Elements", {"Text": "prompt"}, "Font"], before=26, after=28),
    ]
    params = StdioServerParameters(command=sys.executable, args=["-B", str(ROOT / "scripts/redflag_mcp/server.py")],
                                   env={**os.environ, "REDFLAG_PROJECT": str(project)})
    async with stdio_client(params) as a, ClientSession(*a) as author:
        await author.initialize()
        proposal = await call(author, "propose_asset_change", intent="调整收集提示", operations=edits)

    change = proposal["id"]
    record = project / "captures/changes" / change / "change.json"
    tree, panel = project / tree, project / panel
    async with stdio_client(params) as b, ClientSession(*b) as reviewer:
        await reviewer.initialize()
        page = await call(reviewer, "list_asset_changes", offset=0, limit=1)
        row, = page["changes"]
        assert page["total"] == 1 and row["id"] == change and row["state"] == "proposed"
        assert row["intent"] == proposal["intent"] and "operations" not in row
        assert "寻找补给" not in json.dumps(page, ensure_ascii=False)
        view = await call(reviewer, "get_asset_change", change=change)
        assert view["operations"] == edits and view["version"] == proposal["version"]

        # 作者改了别的节点，还为界面补了一行注释，两处都应保留。
        manual = tree.read_bytes().replace("分享物资".encode(), "分发物资".encode())
        assert manual != tree.read_bytes()
        tree.write_bytes(manual)
        annotated = panel.read_bytes() + b"\n# author\n"
        panel.write_bytes(annotated)

        for undo, size in ((False, 32), (True, 40)):
            assert view["version"] == hashlib.sha256(record.read_bytes()).hexdigest()
            data = json.loads(record.read_bytes())
            assert "version" not in data
            data["operations"][1]["after"] = size
            record.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
            if undo:
                # 另一工具也已写入新版字号。仅核对字段值会让旧客户端撤销别人刚应用的版本。
                panel.write_bytes(panel.read_bytes().replace(b"Font: 32", b"Font: 40"))
                assert b"Font: 40" in panel.read_bytes()

            files = (tree, panel, record)
            snapshot = [path.read_bytes() for path in files]
            old = await reviewer.call_tool("apply_asset_change", dict(change=change, undo=undo, version=view["version"]))
            assert old.is_error and "修改记录已更新" in old.content[0].text, old.content
            assert [path.read_bytes() for path in files] == snapshot

            fresh = await call(reviewer, "get_asset_change", change=change)
            assert fresh["version"] != view["version"] and fresh["operations"][1]["after"] == size
            view = await call(reviewer, "apply_asset_change", change=change, undo=undo, version=fresh["version"])
            assert view["version"] == hashlib.sha256(record.read_bytes()).hexdigest()
            assert view["state"] == ("undone" if undo else "applied")
            if not undo:
                assert b"Font: 32" in panel.read_bytes() and "寻找补给" in tree.read_text("utf8")
        assert "version" not in json.loads(record.read_bytes())
        assert tree.read_bytes() == manual and panel.read_bytes() == annotated


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        asyncio.run(check(Path(work).resolve()))
    print("PASS MCP handoff, stale apply and undo, refreshed versions and manual edits")
