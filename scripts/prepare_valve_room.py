"""在 tmp 下创建一份可用 Forge 试玩的维修间，保留样例原有的走速和字号。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp


ROOT = Path(__file__).resolve().parents[1]
FORGE = ROOT / "RedflagForge"
CORE = FORGE / "Resources/Scripts/Redflag-ScriptCore.dll"


def prepare_runtime(project):
    """为已复制的维修间编译游戏脚本，并带上独立的 Mono 和着色器文件。"""
    scripts = project / "Resources/Scripts"
    scripts.mkdir(parents=True)
    core = shutil.copy2(CORE, scripts)

    # Forge 按 Sandbox.dll 加载游戏脚本。这里编译维修间自己的操作员，不能复制主游戏的程序集。
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([compiler, "/nologo", "/target:library", f"/out:{scripts / 'Sandbox.dll'}",
                    f"/reference:{core}", project / "ValveRoom.cs"], check=True)

    for name in ("mono", "assets/shaders"):
        shutil.copytree(FORGE / name, project / name)


def prepare_project():
    if not CORE.is_file() or not CORE.stat().st_size:
        raise FileNotFoundError(f"请先构建 Redflag-ScriptCore，生成 {CORE.relative_to(ROOT)}。")

    (ROOT / "tmp").mkdir(exist_ok=True)
    project = Path(mkdtemp(prefix="harness-valve-", dir=ROOT / "tmp"))
    shutil.copytree(ROOT / "examples/valve-room", project, dirs_exist_ok=True)
    prepare_runtime(project)
    return project


if __name__ == "__main__":
    try:
        project = prepare_project()
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"维修间准备失败。{error}")

    print(project)
    print("在仓库根目录检查运行文件，或为这个副本生成 MCP 配置")
    print(f'python scripts/redflag_mcp/check_connection.py --project "{project.relative_to(ROOT)}" --require-runtime')
    print(f'python scripts/redflag_mcp/connect.py --project "{project.relative_to(ROOT)}"')
