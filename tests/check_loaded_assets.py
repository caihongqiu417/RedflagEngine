"""用 NpcTool 检查游戏和编辑器共用的角色加载器。先运行 scripts/redflag_mcp/build_npc_tool.cmd。"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


TOOL = Path(__file__).resolve().parents[1] / "bin-int/Tools/Npc/NpcTool.exe"


def check(project):
    assets = project / "assets/ai"
    assets.mkdir(parents=True)
    run = project / "试玩记录"
    run.mkdir()
    env = dict(os.environ, REDFLAG_PLAYTEST=str(run))
    log = run / "loaded-assets.jsonl"

    npc = assets / "伙伴.yaml"
    npc.write_bytes(b"Name: [")
    command = [TOOL, "inspect", npc]
    failed = subprocess.run(command, cwd=project, env=env, capture_output=True)
    assert failed.returncode and not log.exists()

    # Windows 换行也参与计算。读取文本时自动去掉回车，会使加载记录与原件不同。
    tree = assets / "选择.tree.yaml"
    tree.write_bytes(("Root: 1\r\nNodes: [{ID: 1, Kind: Action, Name: 交谈, "
                      "Position: [1, 1], Action: talk}]\r\nEdges: []\r\n").encode())
    npc.write_bytes(("Name: 伙伴\r\nInstructions: 测试\r\nTree: 选择.tree.yaml\r\n"
                     "Intents: [{Key: talk, Description: 交谈, Target: player}]\r\n").encode())
    subprocess.run(command, cwd=project, env=env, stdout=subprocess.DEVNULL, check=True)

    rows = [json.loads(line) for line in log.read_bytes().splitlines()]
    assert rows == [dict(asset=file.relative_to(project).as_posix(), sha256=hashlib.sha256(file.read_bytes()).hexdigest())
                    for file in (tree, npc)]


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        check(Path(work).resolve())
    print("PASS native NPC and tree, UTF-8 paths, CRLF bytes and failed parse")
