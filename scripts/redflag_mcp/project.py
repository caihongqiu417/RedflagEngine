"""一个工具进程服务一个项目。引擎提供编辑器和 SDK，游戏提供 assets 目录。"""
import os
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
PROJECT = Path(os.environ.get("REDFLAG_PROJECT") or ENGINE / "RedflagForge").resolve()
PYTHON = ENGINE / "bin-int/redflag-mcp" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def editor_path(build):
    return ENGINE / f"bin/{build}-windows-x86_64/RedflagForge/RedflagForge.exe"


def has_data(path):
    return path.is_file() and path.stat().st_size > 0


def environment_exists():
    # 还原工程后可能只剩 python.exe。缺了这份配置，解释器连 pip 也启动不了。
    return has_data(PYTHON) and has_data(PYTHON.parents[1] / "pyvenv.cfg")


def runtime_files(project, build, executable=None):
    """检查磁盘上的文件。游戏是否加载了正确的脚本，还得看开局后的事件。"""
    editor = Path(executable).resolve() if executable else editor_path(build)
    if executable:
        # 测试可把任一构建复制到独立目录，文件夹名不再含版本。
        if editor == editor_path("Debug"):
            build = "Debug"
        elif editor == editor_path("Release"):
            build = "Release"
        else:
            build = "custom"
    folder = editor.parent
    shader = "shaderc_sharedd.dll" if build == "Debug" else "shaderc_shared.dll"
    if build == "custom" and has_data(folder / "shaderc_sharedd.dll"):
        shader = "shaderc_sharedd.dll"
    binaries = [editor, folder / "mono-2.0-sgen.dll", folder / shader]
    mono = "mono/lib/mono/4.5/mscorlib.dll"
    scripts = ["Resources/Scripts/Redflag-ScriptCore.dll", "Resources/Scripts/Sandbox.dll"]
    return {
        "build": build,
        "missing_engine": [p.as_posix() if executable else p.relative_to(ENGINE).as_posix()
                           for p in binaries if not has_data(p)],
        "missing_project": [] if has_data(project / mono) else [mono],
        "missing_scripts": [name for name in scripts if not has_data(project / name)],
    }


def check_playtest_files(project, scene, build, executable):
    files = runtime_files(project, build, executable)
    missing = files["missing_engine"] + files["missing_project"]

    # 没装游戏脚本时仍可打开纯原生场景。带脚本的角色即使能显示，也无法响应按键。
    if files["missing_scripts"]:
        try:
            from ruamel.yaml import YAML
        except ModuleNotFoundError as error:
            raise ValueError(f"检查场景中的脚本需要 ruamel.yaml，请用 {PYTHON} 运行。") from error
        doc = YAML(typ="safe").load(scene.read_bytes())
        if any(entity.get("ScriptComponent", {}).get("Class") for entity in doc.get("Entities") or []):
            missing.extend(files["missing_scripts"])
    if missing:
        raise ValueError("试玩缺少文件或文件为空：" + "、".join(missing))


def missing_package_files(project):
    # 本机试玩包固定带 Debug 播放器，另带 Mono 配置和 OpenGL 的着色器源码。
    files = runtime_files(project, "Debug")
    missing = files["missing_engine"] + files["missing_project"] + files["missing_scripts"]
    config = "mono/etc/mono/4.5/machine.config"
    if not has_data(project / config):
        missing.append(config)
    if not any(has_data(path) for path in (project / "assets/shaders").glob("*.glsl")):
        missing.append("assets/shaders/*.glsl")
    return missing
