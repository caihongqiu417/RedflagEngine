"""读取项目场景，编辑角色资产，并用本地 Redflag 构建检查结果。"""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from threading import Lock
import json
import base64
import hashlib
import os
import shutil
import subprocess
import sys

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from PIL import Image
from ruamel.yaml import YAML
import npc_assets
import animation_transitions
import montage_assets
import image_assets
import playtest
import playtest_agent
import playtest_hud
import playtest_metrics
import playtest_workflow
import job_timeline
import asset_changes
import render_settings
import project_build
import agent_guide
import component_fields
import creation_reviews
from project import ENGINE, PROJECT, editor_path, has_data, missing_package_files, runtime_files


ROOT = ENGINE
sys.path.insert(0,str(ROOT / "scripts"))
from asset_bundle import AssetBundle
import dev_context
import context_review
FORGE = PROJECT
SCENES = FORGE / "assets/scenes"
EDITOR = editor_path("Debug")
app = MCPServer("redflag", instructions=agent_guide.INSTRUCTIONS)
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
SCENE_EDIT = Lock()
SHARED_FORMATS = {".gltf", ".glb", ".obj", ".fbx", ".bin", ".ply", ".mtl", ".png", ".jpg",
                  ".jpeg", ".tga", ".bmp", ".hdr", ".ktx2", ".ttf", ".otf", ".dll"}


@app.tool()
def lookup_dev_context(query: str, operation: str = "find", task: str = "", limit: int = 4) -> dict[str, object]:
    """find 搜索公开接口。show 按完整名称或文件:行号找源码与可能调用处。填写 task 将本次返回留作审查。"""
    try:
        return dev_context.lookup(ROOT, FORGE, operation, query, limit, task)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool()
def begin_dev_task(intent: str, files: list[str]) -> dict[str, object]:
    """记录指定引擎源码当前的字节，以便和修改后比较。文件名相对于引擎仓库。"""
    try:
        return context_review.begin(ROOT, FORGE, intent, files)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool(annotations=READ_ONLY)
def review_dev_task(task: str = "") -> dict[str, object]:
    """按任务查引用、改动、测试原始输出和人工意见，留空列出最近任务。"""
    try:
        return context_review.review(ROOT, FORGE, task) if task else context_review.tasks(FORGE)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool()
def comment_dev_task(task: str, text: str) -> dict[str, object]:
    """给这次开发留下更正，Forge 和命令行都能看到。"""
    try:
        return context_review.note(FORGE, task, text)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool()
def begin_playtest(scene: str, intent: str, pose_nodes: list[str] | None = None) -> dict[str, object]:
    """在游戏窗口记录输入、状态和画面。检查动作时可填模型的骨骼名，逐帧记录这些关节在场景中的位置。"""
    path = scene_file(scene)
    try:
        return playtest.begin(FORGE, path.relative_to(FORGE).as_posix(), intent, pose_nodes=pose_nodes)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool(annotations=READ_ONLY)
def read_playtest(session: str, offset: int = 0, limit: int = 30) -> dict[str, object]:
    """查看操作权、最近三条批注与逐帧记录。offset 用于增量读取，feedback_id 可随下一步操作交回。"""
    folder = playtest.run_folder(FORGE,session)
    notes = playtest.feedback_notes(folder)
    return {**playtest.current(folder), **playtest.frames(folder,offset,limit),
            "feedback": notes[-3:], "feedback_id": len(notes)}


@app.tool(annotations=READ_ONLY)
def inspect_playtest_profile(profile: str) -> dict[str, object]:
    """读取这个游戏设置的角色、可用操作和评测条件。文件名见 get_capabilities.playtest.profiles。"""
    try:
        return playtest_metrics.load_profile(FORGE, profile)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool(annotations=READ_ONLY)
def read_playtest_image(session: str, seq: int | None = None, region: list[int] | None = None) -> CallToolResult:
    """取指定帧或此前最近的实机 JPEG，省略 seq 取最新一张。看小字时传回原 seq 和 region=[左, 上, 宽, 高]，
    从原图左上角按 image_size 的像素取局部 PNG。hud_text 按布局名提供候选区域，可直接传给 region。
    两次的 image_sha256 应相同。文字可能被遮住，内容以原图为准。"""
    try:
        folder = playtest.run_folder(FORGE, session)
    except ValueError as error:
        raise ToolError(str(error)) from error
    record = None
    for row in playtest_metrics.rows(folder / "media.jsonl"):
        if row.get("image") and (seq is None or row["seq"] <= seq):
            record = row
    if record is None:
        return CallToolResult(content=[TextContent(type="text", text="这一段还没有采集到游戏画面。")])

    path = (folder / record["image"]).resolve()
    if path.parent != folder / "images" or path.suffix.lower() != ".jpg":
        raise ToolError("图片记录指向了本局图片目录以外的文件或未知格式。")

    info = {key: record[key] for key in ("seq", "seq_end", "source", "client_size") if key in record}
    return image_result(path, info, region, session=folder)


def image_result(path, info, region, *, session=None, expected=None):
    # 文件可能在审查期间被替换。核对和返回必须使用同一份数据。
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if expected and digest != expected:
        raise ToolError("图片与发布时的记录不符。")
    info["image_sha256"] = digest
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    with Image.open(BytesIO(data)) as image:
        if image.get_format_mimetype() != mime:
            raise ToolError("图片格式与扩展名不符。")
        info["image_size"] = image.size
        if session:
            info.update(playtest_hud.text_regions(session, info, image.size))

        if region is not None:
            if len(region) != 4:
                raise ToolError("请按 [左, 上, 宽, 高] 填写截图区域。")
            x, y, width, height = region
            if (x < 0 or y < 0 or width <= 0 or height <= 0
                    or x + width > image.width or y + height > image.height):
                raise ToolError(f"请选择 {image.width} × {image.height} 截图内的一块区域，宽和高都要大于零。")

            output = BytesIO()
            image.crop((x, y, x + width, y + height)).save(output, "PNG")
            data = output.getvalue()
            mime = "image/png"
            info["region"] = region

    return CallToolResult(content=[
        TextContent(type="text", text=json.dumps(info, ensure_ascii=False)),
        ImageContent(type="image", mime_type=mime, data=base64.b64encode(data).decode("ascii")),
    ])


@app.tool()
def control_playtest(session: str, generation: int, op: str, key: str = "", owner: str = "",
                     x: float | None = None, y: float | None = None, lease_ms: int | None = None,
                     feedback_id: int | None = None) -> dict[str, object]:
    """返回命令和游戏回执。按住、点按或移动鼠标时传 read_playtest 的 feedback_id，有新批注则先重读。松键和交接照常处理。"""
    folder = playtest.run_folder(FORGE,session)
    if op == "handoff" and owner == "agent" and playtest.read_json(folder/"handoff.json")["owner"] == "human":
        raise ToolError("开发者正在操作，请在 Forge 中交还操作权。")
    try:
        command = playtest.issue(folder,generation,op,key,owner,x,y,lease_ms,feedback_id=feedback_id)
    except ValueError as error:
        raise ToolError(str(error)) from error
    return {"command":command, "receipt":playtest.await_receipt(folder,command["id"])}


@app.tool()
def comment_playtest(session: str, seq: int, text: str, entity: str = "") -> dict[str, object]:
    """给已记录的整帧或其中一个对象留批注。返回的 id 可在 Forge 里核对。"""
    try:
        return playtest.feedback(playtest.run_folder(FORGE,session),seq,entity,text)
    except ValueError as error:
        raise ToolError(str(error)) from error


@app.tool()
def explore_playtest(session: str, profile: str, rounds: int = 4, use_images: bool = True) -> dict[str, object]:
    """让本机模型最多操作 rounds 步。配置了 finish_events 时，finish_event 记录首次命中的事件，空值表示尚未观察到。
    连续两次按同一键都没观察到角色变化时，换个键试一次。probes 保留当时的轨迹摘要和事件。"""
    try:
        return playtest_agent.explore(FORGE,playtest.run_folder(FORGE,session),profile,rounds,see=use_images)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool(annotations=READ_ONLY)
def read_job_timeline(session: str, seq: int, baseline: str = "", baseline_seq: int | None = None) -> dict[str, object]:
    """读取选中帧以前最近收集的一批 CPU 任务。返回源码行、等待、依赖及沿依赖的执行时间，可另选一局对照。"""
    result = {"current": job_timeline.snapshot(playtest.run_folder(FORGE, session), seq)}
    if baseline:
        result["baseline"] = job_timeline.snapshot(playtest.run_folder(FORGE, baseline), seq if baseline_seq is None else baseline_seq)
    return result


@app.tool(annotations=READ_ONLY)
def evaluate_playtest(session: str, profile: str, baseline: str = "") -> dict[str, object]:
    """核对位移、事件和帧耗时。checks.route 按轨迹测速，传 baseline 可看速度变化。checks.speech 核对指定角色的录音与播放进度。
    finish_not_observed 表示还没记录到配置中的目标事件。probes 标出重复按键与换键后的反应。遇到 asset_errors 先查脚本读取的文件。"""
    checks = playtest_metrics.load_profile(FORGE,profile)
    result = {}
    if baseline:
        result["baseline"] = playtest_metrics.assess(playtest.run_folder(FORGE,baseline),checks)
    result["current"] = playtest_metrics.assess(playtest.run_folder(FORGE,session),checks,result.get("baseline"))
    return result


@app.tool()
def revise_playtest(session: str, profile: str, intent: str) -> dict[str, object]:
    """把试玩结果和作者意见交给模型，返回可以在 Forge 审查的资产修改。"""
    try:
        folder = playtest.run_folder(FORGE, session)
        return playtest_workflow.propose_revision(FORGE, folder, profile, intent, "http://127.0.0.1:8716")
    except ValueError as error:
        raise ToolError(str(error)) from error


@app.tool()
def iterate_playtest(scene: str, profile: str, intent: str, rounds: int = 4, revisions: int = 1) -> dict[str, object]:
    """自动试玩并在项目开放的字段内修改。revisions 为零时只试玩。

    每次都与原局比较，未通过就撤销，遇到作者修改同一字段时停止并报告冲突。
    允许修订时会先恢复上次中断的试改，recovered_changes 列出此次恢复的修改编号。
    reviews 可交给 get_creation_review 回看，kept_change 是保留的修改编号，stopped 说明停止原因。
    """
    try:
        path = scene_file(scene).relative_to(FORGE).as_posix()
        return playtest_workflow.iterate(FORGE, path, intent, profile, rounds, revisions)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool(annotations=READ_ONLY)
def list_asset_changes(offset: int = 0, limit: int = 10) -> dict[str, object]:
    """按最近保存的时间列出 Forge「资产修改」中的记录。offset 从 0 开始，传 id 给 get_asset_change 查看详情。"""
    try:
        return asset_changes.list_changes(FORGE, offset, limit)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool(annotations=READ_ONLY)
def get_asset_change(change: str) -> dict[str, object]:
    """查看这笔修改记录中的原值、新值、理由与版本。应用或撤销时请带上本次核对的 version。"""
    try:
        return asset_changes.get_change(FORGE, change)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool()
def propose_asset_change(intent: str, operations: list[dict]) -> dict[str, object]:
    """预览同一意图涉及的多个资产。每项给出 asset、field、before、after，可附 reason 和 evidence。组件字段可从 inspect_scene_fields 取得。应用时传回 id 和 version。"""
    try:
        return asset_changes.propose(FORGE, intent, operations)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool()
def apply_asset_change(change: str, undo: bool = False, version: str | None = None) -> dict[str, object]:
    """保存或撤销修改。传入刚核对的 version 可防止误用同一编号下的新内容。返回保存后的版本，冲突时用 get_asset_change 重读。"""
    try:
        return asset_changes.apply(FORGE, change, undo, version=version)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


def scene_name(path: Path) -> str:
    # 通常只显示场景目录里的相对路径。若子目录本身也叫 assets/scenes，就用完整资产名区分。
    name = path.relative_to(SCENES).as_posix()
    return path.relative_to(FORGE).as_posix() if name.startswith("assets/scenes/") else name


def scene_files() -> dict[str, Path]:
    scenes = {}
    if SCENES.resolve() != SCENES:
        return scenes

    for folder, dirs, files in os.walk(SCENES):
        parent = Path(folder)
        # 避开目录链接和 Windows 联接点，不要在另一个项目里查找或改写场景。
        dirs[:] = [d for d in dirs if (parent / d).resolve() == parent / d]
        for file in files:
            path = parent / file
            if path.suffix == ".redflag" and not path.is_symlink() and path.is_file():
                scenes[path.relative_to(FORGE).as_posix()] = path
    return scenes


def scene_file(name: str) -> Path:
    # 试玩配置和依赖清单返回资产名。两种写法都只匹配项目里实际列出的文件。
    key = name.replace("\\", "/")
    if not key.startswith("assets/scenes/"):
        key = "assets/scenes/" + key
    path = scene_files().get(key)
    if path is None:
        raise ToolError("找不到这个场景，请使用 list_scenes 中的名称或 assets/scenes/ 下的完整资产名。")
    return path


@app.tool(annotations=READ_ONLY)
def inspect_scene_fields(scene: str, entity: str, component: str,
                         proposed: dict | None = None) -> dict[str, object]:
    """读取磁盘场景中一个实体的组件字段、单位、约束与项目取值记录。proposed 可预览一组候选值，返回可供创作审查的 operations。运行中或暂停的游戏仍使用自己的场景副本。"""
    try:
        return component_fields.inspect(FORGE, scene_file(scene), entity, component, proposed)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool(annotations=READ_ONLY)
def scene_dependencies(scene: str, search: str = "", offset: int = 0, limit: int = 80) -> dict[str, object]:
    """从保存的场景追到模型、贴图、UI、NPC 定义和行为树。每项含直接使用它的文件，与打包器采用相同的引用。"""
    path = scene_file(scene)
    bundle = AssetBundle(FORGE)
    bundle.scene(path)
    query = search.casefold()
    edges = [{"asset":key,"used_by":sorted(refs)} for key,(_,refs) in sorted(bundle.files.items())
             if query in key.casefold() or any(query in ref.casefold() for ref in refs)]
    entities = [{"entity":str(e["Entity"]),"name":e.get("TagComponent",{}).get("Tag",""),
                 "components":[k for k in e if k.endswith("Component")]}
                for e in read_yaml(path).get("Entities",[])]
    return {"scene":scene,"count":len(edges),"assets":edges[max(0,offset):max(0,offset)+min(300,max(1,limit))],
            "entities":[e for e in entities if not search or query in json.dumps(e,ensure_ascii=False).casefold()]}


def add_local_player(bundle):
    missing = missing_package_files(FORGE)
    if missing:
        raise ValueError("本机试玩包缺少文件或文件为空：" + "、".join(missing))

    # 场景的引用已经逐项限定在 assets 中。接下来只从固定构建位置添加播放器和运行库。
    bundle.assets_only = False
    bundle.runtime(EDITOR)
    # 测试项目常把 Mono 和着色器目录链接到引擎副本。沿用原文件名，只接受同一位置的引擎文件。
    for name, (source, _) in bundle.files.items():
        if name.startswith(("mono/", "assets/shaders/")):
            if source not in (FORGE / name, ROOT / "RedflagForge" / name):
                raise ValueError(f"{name} 链接到了其他位置。")
        elif name.startswith(("assets/", "Resources/Scripts/")):
            if source != FORGE / name:
                raise ValueError(f"{name} 不是当前项目中的文件。")
        elif source.is_relative_to(FORGE):
            raise ValueError(f"试玩包不能包含这个项目文件：{name}")


@app.tool()
def package_scene(scene: str, include_runtime: bool = False) -> dict[str, object]:
    """把一个已保存的场景及引用的资产打成 ZIP。include_runtime 会附上本机 Debug x64 播放器和本项目的程序集。"""
    path = scene_file(scene)
    packages = FORGE / "output/packages"
    if packages.resolve() != packages:
        raise ToolError("项目的 output/packages 目录指向了其他位置。")
    try:
        bundle = AssetBundle(FORGE, assets_only=True)
        entry = bundle.scene(path)
        if include_runtime:
            add_local_player(bundle)
        packages.mkdir(parents=True, exist_ok=True)
        folder = Path(mkdtemp(prefix=path.stem + "-", dir=packages))
        archive = folder / (path.stem + ".zip")
        try:
            manifest = bundle.write(archive, entry)
        except Exception:
            folder.rmdir()
            raise
        return {"kind": "local_player_debug" if include_runtime else "scene_assets",
                "id": folder.name, "archive": str(archive), "scene": entry,
                "manifest": "asset-manifest.json", "files": len(manifest["files"]), "bytes": archive.stat().st_size}
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


def sidecar(scene: Path, suffix: str) -> Path:
    path = scene.with_name(scene.name + suffix)
    if path.is_symlink() or path.resolve().parent != scene.parent:
        raise ToolError("The scene sidecar must be a regular project file.")
    return path


def read_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8-sig") as stream:
        data = YAML(typ="safe").load(stream)
    if not isinstance(data, dict):
        raise ToolError(f"Expected a YAML mapping in {path.name}.")
    return data


def json_ids(value):
    # JavaScript 的 number 无法精确保存全部 64 位编号。普通数值仍按原类型返回。
    if isinstance(value, list):
        return [json_ids(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key == "Lights" and isinstance(item, list):
            result[key] = [str(light) for light in item]
            continue
        is_id = key.endswith("ID") or key == "Entity" or (key == "Value" and value.get("Type") == "Entity")
        result[key] = str(item) if is_id and type(item) is int else json_ids(item)
    return result


@app.tool(annotations=READ_ONLY)
def get_capabilities() -> dict[str, object]:
    """查看本机可用的检查工具、可编辑的资产和数据来源。"""
    return {"source": "saved project files", "project": FORGE.as_posix(), "scene_directory": "assets/scenes",
            "editor": EDITOR.relative_to(ROOT).as_posix(), "editor_exists": has_data(EDITOR),
            "runtime": runtime_files(FORGE, playtest.DEFAULT_BUILD),
            "live_editor": False, "can_edit": True, "workflows": agent_guide.topics(),
            "dev_context": ["lookup_dev_context", "begin_dev_task", "review_dev_task", "comment_dev_task"],
            "playtest":{"tools":["begin_playtest","read_playtest","control_playtest","explore_playtest","evaluate_playtest",
                                "comment_playtest","revise_playtest","iterate_playtest","read_job_timeline",
                                "inspect_playtest_profile","read_playtest_image"],
                        "profiles": sorted(p.relative_to(FORGE/"assets/playtests").as_posix() for p in (FORGE/"assets/playtests").rglob("*.json")),
                        "human_control":"Forge / F6","native_events":"Redflag.Playtest.Record",
                        "pending_trials": asset_changes.pending_trials(FORGE)},
            "environment": {"source": "saved scene", "tools": ["inspect_environment", "set_zone_description"]},
            "render_settings": {"source": "saved scene", "tools": ["get_render_settings", "set_scene_exposure"]},
            "packaging": {"tools": ["package_scene"], "kinds": ["scene_assets", "local_player_debug"],
                          "output": "output/packages", "missing_debug_files": missing_package_files(FORGE)},
            "component_fields": {"components": list(component_fields.component_types()), "scope": "saved_scene",
                                 "tools": ["inspect_scene_fields", "list_asset_changes", "get_asset_change",
                                           "propose_asset_change", "apply_asset_change"]},
            "editable_assets": ["environment zone descriptions", "UI layouts", "UI images and source records"] +
                              (["NPC profile", "NPC behavior links", "NPC animation states"] if npc_assets.TOOL.is_file() else []),
            "npc_tool": npc_assets.TOOL.relative_to(ROOT).as_posix(), "npc_tool_exists": npc_assets.TOOL.is_file(),
            "build": {"tools": ["build_project", "run_project_check", "read_build"], "projects": list(project_build.PROJECTS),
                      "checks": list(project_build.CHECKS), "configuration": "Debug x64"},
            "check_backend": "Vulkan", "check_frames": 2}


@app.tool(annotations=READ_ONLY)
def get_workflow(topic: str) -> dict[str, object]:
    """按 get_capabilities.workflows 中的主题找操作顺序。传其返回的 skill 名可读项目笔记。"""
    try:
        return agent_guide.read(topic)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


# 编译

@app.tool()
def build_project(project: str, wait_seconds: float = 0) -> dict[str, object]:
    """改完源码后用 Debug x64 编译一个工程。超过 wait_seconds 秒仍在编译时返回 running，再用 read_build 查看。"""
    try:
        return project_build.start(ROOT, project, project_build.PROJECTS, wait_seconds)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise ToolError(str(error)) from error


@app.tool(annotations=READ_ONLY)
def read_build(project: str, wait_seconds: float = 0, run_id: str = "") -> dict[str, object]:
    """读取构建或检查的退出码和日志摘要。project 填工程或检查名；run_id 留空取最近一次。"""
    try:
        return project_build.read(ROOT, project, wait_seconds, run_id)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool()
def run_project_check(check: str, wait_seconds: float = 0) -> dict[str, object]:
    """运行 get_capabilities.build.checks 中的一项。用返回的名称和编号向 read_build 取完整结果。"""
    try:
        return project_build.start(ROOT, check, project_build.CHECKS, wait_seconds)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


# Forge 创作审查

@app.tool(annotations=READ_ONLY)
def list_creation_reviews() -> dict[str, object]:
    """列出当前项目中可在 Forge「窗口 → 创作审查」打开的案例。"""
    return {"cases": creation_reviews.cases(FORGE)}


@app.tool(annotations=READ_ONLY)
def get_creation_review(case: str, input_id: int | None = None) -> dict[str, object]:
    """读取改动和复测证据。传 input_id 查看本次选择、实拍和按键结果。新记录的 wait_ms 含排队时间，retries 为按键前的重选次数。"""
    try:
        return creation_reviews.read(FORGE, case, input_id)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool()
def publish_creation_review(case: str, description: dict[str, object]) -> dict[str, object]:
    """发布到 Forge。单局回看重复按键与换键结果时，description 传 {"playtest":{"session":"局号","profile":"配置文件名"}}。
    比较场景、游戏界面、角色配置或行为树的修改时，description 传
    {"playtest":{"change":"修改编号","baseline":"原局","session":"复测局","profile":"配置文件名"}}。
    也可以在案例目录准备好证据并传入 title、intent、systems、steps 和 evidence。"""
    try:
        return creation_reviews.publish(FORGE, case, description)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


# 美术离线工具

@app.tool()
def import_ui_image(collection: str, name: str, file: str, creator: str = "", prompt: str = "",
                    model: str = "", original: str = "", processing: str = "") -> dict[str, object]:
    """把本地 PNG 登记到当前项目 assets/ui/图集。已加工图片可另附原图路径与加工说明。"""
    try:
        return image_assets.import_png(FORGE, collection, name, file, creator, prompt, model, original, processing)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool()
def generate_ui_image(collection: str, name: str, prompt: str) -> dict[str, object]:
    """调用用户配置的 Images 服务，并把返回的 PNG 及提示词登记到当前项目。"""
    try:
        return image_assets.generate(FORGE, collection, name, prompt)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


def ui_file(name: str, extensions: tuple[str, ...]) -> Path:
    folder = (FORGE / "assets/ui").resolve()
    path = (FORGE / name).resolve()
    if not path.is_relative_to(folder) or path.suffix.lower() not in extensions or not path.is_file():
        raise ToolError("请选择当前项目 assets/ui 里的文件。")
    return path


@app.tool(annotations=READ_ONLY)
def list_ui_layouts() -> dict[str, list[str]]:
    """列出当前项目的 HUD 布局。返回的路径可以直接用于 inspect_ui_layout。"""
    layouts = []
    folder = FORGE / "assets/ui"
    for path in folder.rglob("*"):
        if path.suffix.lower() not in (".yml", ".yaml") or path.name.endswith(".rfsource.yaml"):
            continue
        if path.resolve().is_relative_to(folder) and "Elements" in read_yaml(path):
            layouts.append(path.relative_to(FORGE).as_posix())
    return {"layouts": sorted(layouts)}


@app.tool(annotations=READ_ONLY)
def inspect_ui_layout(layout: str) -> dict[str, object]:
    """读取界面中的文字字段、图片、位置、进度条和显示条件。"""
    path = ui_file(layout, (".yaml", ".yml"))
    values = read_yaml(path)
    if "Elements" not in values:
        raise ToolError("这份文件没有用 Elements 定义游戏界面。")
    return {"layout": path.relative_to(FORGE).as_posix(), **values}


@app.tool()
def set_ui_sprite(layout: str, key: str, previous: str, image: str) -> dict[str, str]:
    """替换 Sprites 里的一张图。previous 是上次读取的原值，image 使用从项目根目录开始的 PNG 路径。"""
    path = ui_file(layout, (".yaml", ".yml"))
    texture = ui_file(image, (".png",))
    value = Path(os.path.relpath(texture, path.parent)).as_posix()
    with SCENE_EDIT:
        original = npc_assets.read(path)
        root = npc_assets.fields(YAML(typ="safe").compose(original))
        sprites = npc_assets.fields(root["Sprites"]) if "Sprites" in root else {}
        if key not in sprites:
            raise ToolError("在这份布局的 Sprites 中找不到该名称。")
        if sprites[key].value != previous:
            raise ToolError("这张图的引用已经改变，请重新读取布局。")
        if previous != value:
            edited = npc_assets.replace_value(original, sprites[key], value)
            npc_assets.replace_file(path, original, edited)
    return {"layout": layout, "sprite": key, "value": value}


# 角色表和行为树

@app.tool(annotations=READ_ONLY)
def list_npcs() -> dict[str, list[str]]:
    """列出项目角色表中的文件名，可直接用于 inspect_npc。"""
    return {"files": npc_assets.list_roles()}


@app.tool()
def create_npc(new_file: str, display_name: str) -> dict[str, object]:
    """新建可交谈的角色和独立行为树。文件名以 .npc.yaml 结尾，同名文件会保留。"""
    return npc_assets.create(new_file, display_name)


@app.tool(annotations=READ_ONLY)
def inspect_npc(npc: str) -> dict[str, object]:
    """查看已保存的角色设定、音色、节点及连线，以及每个候选在本机构建中走过的节点。"""
    return npc_assets.inspect(npc)


@app.tool()
def copy_npc(npc: str, new_file: str, display_name: str) -> dict[str, object]:
    """复制为独立角色。new_file 使用新的 *.npc.yaml 文件名，复制后的角色拥有独立的行为树。"""
    return npc_assets.copy(npc, new_file, display_name)


@app.tool()
def update_npc_role(npc: str, name: str | None = None, instructions: str | None = None,
                    leader_relationship: str | None = None, persona: str | None = None) -> dict[str, object]:
    """修改名称、行动说明、队友约定或交谈时的角色设定。只写入提供的字段。"""
    return npc_assets.update(npc, {k: v for k, v in (("Name", name), ("Instructions", instructions),
                            ("LeaderRelationship", leader_relationship), ("Persona", persona)) if v is not None})


@app.tool(annotations=READ_ONLY)
def read_review_image(case: str, file: str, region: list[int] | None = None) -> CallToolResult:
    """读取已发布的审查图片，不需要原试玩目录。file 取 get_creation_review 清单里的图片文件名。
    region=[左, 上, 宽, 高] 按原图像素取局部，可用对应操作中 seen 或 result 的 hud_text 区域。"""
    try:
        review = creation_reviews.read(FORGE, case)
        item = next((row for row in review["evidence"] if row["file"] == file), None)
        if not item or Path(file).suffix.lower() not in creation_reviews.IMAGE:
            raise ToolError("请选择这份审查清单中的图片。")
        path = creation_reviews.directory(FORGE, case) / file
        return image_result(path, dict(case=case, file=file), region, expected=item["sha256"])
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@app.tool()
def set_npc_voice(npc: str, voice: str) -> dict[str, object]:
    """更换角色的 Voice 字段。可用音色取决于实际连接的语音服务。"""
    return npc_assets.update(npc, {"Voice": voice})


@app.tool()
def rewire_npc(npc: str, source: int, key: str, target: int) -> dict[str, object]:
    """将已有连线接到另一个节点。source 和 target 是图中的节点编号，key 是该连线的候选键。"""
    return npc_assets.update_links(npc, {(source, key): target})


@app.tool()
def set_npc_animation(npc: str, state: str, clip: str | None = None, loop: bool | None = None,
                      blend: float | None = None, contact: float | None = None, seconds: float | None = None) -> dict[str, object]:
    """按状态 ID 编辑动画。blend、seconds 以秒计，contact 是本段动作的接触时刻（0 到 1）。"""
    fields = {"Clip": clip, "Loop": loop, "Blend": blend, "Contact": contact, "Seconds": seconds}
    return npc_assets.edit_states(npc, {state: {k: v for k, v in fields.items() if v is not None}})


@app.tool(annotations=READ_ONLY)
def inspect_animation_transitions(animator: str) -> dict[str, object]:
    """查看动作表里的状态和过渡。例如 ai/watt.animator.yaml；时间用秒，Control 是两个控制点的纵坐标。"""
    return animation_transitions.inspect(animation_transitions.asset(animator))


@app.tool(annotations=READ_ONLY)
def inspect_animation_montage(montage: str) -> dict[str, object]:
    """读取已保存的原片、骨骼、播放段、动作通知和混合设置，例如 ai/montages/land.montage.yaml。"""
    return montage_assets.inspect(montage)


@app.tool()
def set_montage_event_time(montage: str, event: str, field: str, original: float, seconds: float) -> dict[str, object]:
    """修改现有动作通知的一个时刻。field 可选 At、Start、End，original 填上次读到的秒数。"""
    return montage_assets.set_event_time(montage, event, field, original, seconds)


@app.tool()
def set_animation_transition(animator: str, source: str, target: str, original: dict | None, value: dict | None) -> dict[str, object]:
    """按起止状态保存一条过渡。original、value 均为 {Seconds, Control}；新建时 original 传 null，删除时 value 传 null。"""
    path = animation_transitions.asset(animator)
    check = animation_transitions.apply(path, source, target, original, value)
    return {**animation_transitions.read_settings(path), **check}


@app.tool(annotations=READ_ONLY)
def list_scenes() -> dict[str, list[str]]:
    """列出 .redflag 场景，保留子目录。同一场景可用列表中的名称或资产路径，如 yard/Main.redflag 和 assets/scenes/yard/Main.redflag。"""
    return {"scenes": sorted(scene_name(path) for path in scene_files().values())}


@app.tool(annotations=READ_ONLY)
def inspect_scene(scene: str, offset: int = 0, limit: int = 50) -> dict[str, object]:
    """查看天空、环境图和实体组件。offset 从 0 开始，limit 为 1 到 100。"""
    if offset < 0 or not 1 <= limit <= 100:
        raise ToolError("Use an offset >= 0 and a limit between 1 and 100.")
    data = read_yaml(scene_file(scene))
    entities = data.get("Entities") or []
    page = []
    for entity in entities[offset:offset + limit]:
        page.append({"id": str(entity["Entity"]), "name": entity.get("TagComponent", {}).get("Tag", ""),
                     "components": {k: json_ids(v) for k, v in entity.items() if k.endswith("Component") and k != "TagComponent"}})
    return {"scene": scene, "title": data["Scene"], "sky_visible": data.get("SkyVisible", True),
            "environment": data.get("Environment"), "total_entities": len(entities), "entities": page,
            "next_offset": offset + limit if offset + limit < len(entities) else None}


@app.tool(annotations=READ_ONLY)
def inspect_environment(scene: str) -> dict[str, object]:
    """列出已保存的地形、环境区域和灯。实际运行中的亮度、遮挡和队友照片需在局内查看。"""
    entities = read_yaml(scene_file(scene))["Entities"]
    groups = {"terrains": [], "zones": [], "lights": []}
    kinds = {"TerrainComponent": "terrains", "EnvironmentZoneComponent": "zones",
             "PointLightComponent": "lights", "DirectionalLightComponent": "lights"}
    for entry in entities:
        for component, group in kinds.items():
            if component in entry:
                groups[group].append({"id": str(entry["Entity"]), "name": entry.get("TagComponent", {}).get("Tag", ""),
                                      "transform": entry.get("TransformComponent"), "component": component,
                                      "settings": json_ids(entry[component])})
    return {"scene": scene, "source": "saved scene", **groups}


@app.tool()
def set_zone_description(scene: str, entity: str, field: str, previous: str, text: str) -> dict[str, str]:
    """编辑区域的地貌、植被或地标。previous 填读到的原文，尚未填写的项传空字符串。"""
    if field not in ("Landform", "Vegetation", "Landmark"):
        raise ToolError("可修改地貌 Landform、植被 Vegetation 或地标 Landmark。")
    with SCENE_EDIT:
        return edit_zone_text(scene_file(scene), entity, field, previous, text)


def edit_zone_text(path: Path, entity: str, field: str, previous: str, text: str) -> dict[str, str]:
    original = npc_assets.read(path)
    parsed = YAML(typ="safe").compose(original)
    for item in npc_assets.fields(parsed)["Entities"].value:
        fields = npc_assets.fields(item)
        if fields["Entity"].value != entity or "EnvironmentZoneComponent" not in fields:
            continue
        node = fields["EnvironmentZoneComponent"]
        zone = npc_assets.fields(node)
        if (zone[field].value if field in zone else "") != previous:
            raise ToolError("区域说明已变化，请重新读取。")
        if field in zone:
            edited = npc_assets.replace_value(original, zone[field], text)
        else:
            attribute = field + ": " + json.dumps(text, ensure_ascii=False)
            if node.flow_style:
                at = node.end_mark.index - 1
                insert = (", " if zone else "") + attribute
            else:
                start = node.start_mark
                at = start.index
                newline = "\r\n" if "\r\n" in original else "\n"
                insert = attribute + newline + " " * start.column
            edited = original[:at] + insert + original[at:]
        npc_assets.replace_file(path, original, edited)
        return {"scene": scene_name(path), "entity": entity, "field": field, "value": text}
    raise ToolError("所选实体没有环境区域组件。")


@app.tool(annotations=READ_ONLY)
def get_render_settings(scene: str) -> dict[str, object]:
    """读取场景旁的 .render.yaml。缺少文件时返回空设置，未写的项目沿用引擎默认值。"""
    path = sidecar(scene_file(scene), ".render.yaml")
    if not path.is_file():
        return {"scene": scene, "file": None, "settings": {}}
    return {"scene": scene, "file": scene_name(path), "settings": read_yaml(path)}


@app.tool()
def set_scene_exposure(scene: str, original: float, value: float) -> dict[str, object]:
    """按 EV 调整一份已保存的场景配置。original 是上次读到的曝光，旧配置省略该项时填 0。"""
    path = sidecar(scene_file(scene), ".render.yaml")
    try:
        return render_settings.apply_exposure(path, original, value)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


def copy_asset(source, destination):
    # 启动检查只读取模型、贴图、字体和程序集。场景、元数据及其他可写文件保留独立副本。
    if Path(source).suffix.lower() in SHARED_FORMATS:
        try:
            os.link(source, destination)
            return
        except OSError:
            pass  # 文件系统不支持硬链接时仍可运行。
    shutil.copy2(source, destination)


@app.tool()
def check_scene(scene: str) -> dict[str, object]:
    """用独立的 Debug Vulkan 编辑器打开已保存的场景副本，运行两帧并返回退出码和日志摘录。"""
    path = scene_file(scene)
    result = {"scene": scene, "frames_requested": 2, "exit_code": None, "diagnostics": []}
    if not EDITOR.is_file():
        return {**result, "status": "missing_editor", "diagnostics": ["Build RedflagForge for Debug x64 first."]}
    scratch = ROOT / "bin-int/redflag-mcp-runs"
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="check-", dir=scratch) as directory:
        work = Path(directory)
        # 编辑器会在当前目录保存 ImGui 布局、计时记录和资源缓存。在副本里启动也保护了模型旁的元数据。
        for name in ("Resources", "mono"):
            source = FORGE / name
            if not source.is_dir():
                source = ROOT / "RedflagForge" / name
            shutil.copytree(source, work / name, copy_function=copy_asset)
        shutil.copytree(FORGE / "assets", work / "assets", ignore=shutil.ignore_patterns("scenes", "cache"),
                        copy_function=copy_asset)
        # 沿用已核对的资产路径，保证试玩副本里场景与它的渲染配置仍在同一目录。
        target = work / path.relative_to(FORGE)
        target.parent.mkdir(parents=True)
        shutil.copyfile(path, target)
        for suffix in (".render.yaml", ".rfprobes"):
            file = sidecar(path, suffix)
            if file.is_file():
                shutil.copyfile(file, target.parent / file.name)

        command = [str(EDITOR), "--hidden", "--vulkan", "--scene", str(target), "--frames", "2"]
        try:
            run = subprocess.run(command, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            return {**result, "status": "timeout", "diagnostics": ["The editor did not finish within 120 seconds."]}
        lines = run.stdout.decode("utf-8", errors="replace").splitlines()
        markers = ("opened ", "lighting preview", "cannot", "could not", "missing", "failed", "error", "warning")
        diagnostics = [line for line in lines if any(word in line.lower() for word in markers)]
        if run.returncode != 0:
            diagnostics.extend(line for line in lines[-5:] if line not in diagnostics)
        opened = any(line.endswith("Editor: Opened " + target.as_posix()) for line in lines)
        return {**result, "status": "completed" if run.returncode == 0 and opened else "failed",
                "exit_code": run.returncode, "diagnostics": diagnostics[-20:]}


if __name__ == "__main__":
    app.run(transport="stdio")
