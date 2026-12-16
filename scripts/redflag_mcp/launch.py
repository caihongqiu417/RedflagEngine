"""首次运行 --setup 安装依赖。客户端平时启动时直接使用本仓库的 Python 环境。"""
import argparse
from pathlib import Path
import subprocess
import sys
import venv

from project import PYTHON, environment_exists


HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", action="store_true", help="安装本仓库需要的包并检查 MCP 连接")
    if parser.parse_args().setup:
        if sys.version_info < (3, 11):
            parser.exit(1, "请使用 Python 3.11 或更新版本。\n")
        if not environment_exists():
            venv.EnvBuilder(with_pip=True).create(PYTHON.parents[1])
        subprocess.run([PYTHON, "-m", "pip", "install", "-r", HERE / "requirements.txt"], check=True)
        return subprocess.call([PYTHON, "-X", "utf8", HERE / "check_connection.py"])

    if not environment_exists():
        parser.exit(1, f'请先运行 python "{HERE / "launch.py"}" --setup\n')
    # 服务的标准输入和输出留给 MCP 客户端。安装日志只在 --setup 时打印。
    return subprocess.call([PYTHON, "-X", "utf8", HERE / "server.py"])


if __name__ == "__main__":
    sys.exit(main())
