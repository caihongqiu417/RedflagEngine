"""在含中文和空格的 Git 目录中，按仓库的四份配置启动 MCP。用本项目的 MCP 虚拟环境运行。"""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib

from mcp import ClientSession, StdioServerParameters, stdio_client


ROOT = Path(__file__).resolve().parents[1]


def check_repair(root):
    # 模拟工程还原后只丢了配置。修复时沿用已安装的包，断网也能复测。
    env = root / "bin-int/redflag-mcp"
    (env / "pyvenv.cfg").unlink()
    marker = env / "keep.txt"
    marker.write_bytes(b"keep")

    launch = ["python", "-X", "utf8", "scripts/redflag_mcp/launch.py"]
    options = dict(cwd=root, input="", capture_output=True, encoding="utf8",
                   env=dict(os.environ, REDFLAG_PROJECT="", PIP_NO_INDEX="1", PYTHONUTF8="1"))
    missing = subprocess.run(launch, timeout=10, **options)
    assert missing.returncode and "--setup" in missing.stderr, missing.stderr

    setup = subprocess.run([*launch, "--setup"], timeout=90, **options)
    assert setup.returncode == 0 and "Valve.redflag" in setup.stdout, (setup.stdout, setup.stderr)
    assert marker.read_bytes() == b"keep"
    print("PASS offline repair  Valve.redflag")


async def check(root, config, name):
    args = [arg.replace("${workspaceFolder}", str(root)) for arg in config["args"]]
    # 编辑器也可能在子目录运行。Git 要找回当前仓库，不能打开开发机上的另一份工程。
    project = root / "RedflagForge"
    server = StdioServerParameters(command=config["command"], args=args, cwd=project)
    print(f"Checking {name}", flush=True)
    async with asyncio.timeout(45), stdio_client(server) as streams, ClientSession(*streams) as client:
        assert (await client.initialize()).server_info.name == "redflag"
        caps = await client.call_tool("get_capabilities", {})
        assert not caps.is_error and Path(caps.structured_content["project"]) == project, caps.content
        scenes = await client.call_tool("list_scenes", {})
        assert not scenes.is_error and "Valve.redflag" in scenes.structured_content["scenes"], scenes.content
    print(f"PASS {name}  Valve.redflag")


async def main(root):
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
    shutil.copytree(ROOT / "scripts", root / "scripts")
    shutil.copytree(ROOT / "bin-int/redflag-mcp", root / "bin-int/redflag-mcp")
    shutil.copytree(ROOT / "examples/valve-room", root / "RedflagForge")
    fields = Path("Redflag/src/Redflag/Scene/ComponentFields.json")
    (root / fields).parent.mkdir(parents=True)
    shutil.copyfile(ROOT / fields, root / fields)
    check_repair(root)

    for name, key in ((".mcp.json", "mcpServers"), (".cursor/mcp.json", "mcpServers"),
                      (".vscode/mcp.json", "servers"), (".codex/config.toml", "mcp_servers")):
        text = (ROOT / name).read_text(encoding="utf-8")
        data = tomllib.loads(text) if name.endswith(".toml") else json.loads(text)
        await check(root, data[key]["redflag"], name)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="Redflag 试玩 ") as temp:
        asyncio.run(main(Path(temp).resolve()))
