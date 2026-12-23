"""外部 Agent 按任务取需要的工具和项目笔记。参数与返回类型由 MCP 的 tools/list 提供。"""
from project import ENGINE


INSTRUCTIONS = (
    "先用 get_capabilities 查看当前游戏、已编译的工具和试玩配置，再用 get_workflow(topic) 选与任务相关的操作。"
    "用真实回执和观察结果决定下一步。操作权交给人后停止输入。"
)

# 每项只列出该任务常用的入口。skill 的全文由客户端按需读取。
WORKFLOWS = {
    "source": ("读源码、修改并编译",
               "先查公开接口和调用处。用 begin_dev_task 记录要改的文件，再用客户端的文件工具编辑。"
               "选择对应工程和检查，按 run_id 读取退出码及日志，最后核对源码差异。",
               "lookup_dev_context begin_dev_task build_project run_project_check read_build review_dev_task comment_dev_task", []),
    "scene": ("场景、渲染和组件",
              "从场景名查实体和引用的资源。调数值前读取原值、单位和范围，生成修改提案。"
              "保存后重新开局，用同一机位比较实际画面。",
              "list_scenes inspect_scene scene_dependencies inspect_environment get_render_settings inspect_scene_fields "
              "set_zone_description set_scene_exposure propose_asset_change apply_asset_change check_scene",
              ["redflag-scene", "redflag-frame-check", "redflag-material-bake"]),
    "character": ("角色、语音、行为树与动画",
                  "先从角色定义找行为树、动作和声音。若 npc_tool_exists 为假，用 run_project_check 构建 build_npc_tool。"
                  "调整动作前读原有过渡或蒙太奇事件，试玩时同时看骨骼、输入和事件。",
                  "list_npcs inspect_npc create_npc copy_npc update_npc_role set_npc_voice rewire_npc set_npc_animation "
                  "inspect_animation_transitions set_animation_transition inspect_animation_montage set_montage_event_time begin_playtest", []),
    "ui": ("界面布局与图片",
           "读取布局和当前使用的图片，导入有来源的素材或调用项目配置的生图服务。替换指定控件的图片后在游戏中检查。",
           "list_ui_layouts inspect_ui_layout import_ui_image generate_ui_image set_ui_sprite read_playtest_image", []),
    "playtest": ("用当前 Agent 自己的模型试玩",
                 "先检查 get_capabilities.runtime 列出的默认构建和缺少的文件。游戏脚本由当前项目编译。"
                 "从项目的试玩配置读出动作按键和要观察的事件。开局后读状态和实机图，根据观察输入，"
                 "核对每个命令的回执与下一段位移、事件。由人接管后停止操作。结束后按相同规则评测，可传上一局作比较。"
                 "小字看不清时，用 read_playtest_image 返回的 seq 和 region=[左,上,宽,高] 再看局部。按 image_size 取像素，核对两次 image_sha256 相同。"
                 "有 hud_text 时，按布局文字名找到 region。是否被挡住还要看图。"
                 "checks.hud_min_height_px 按文字名规定截图里的最小高度。遇到 hud_not_observed 先补录。"
                 "checks.hud_changes 用事件前后两张实拍核对同一位置的提示。变化过小时先看两张局部图，再决定改哪项。"
                 "把 read_playtest 的 feedback_id 随下一步传给 control_playtest。批注有变化就重读再选择，已经按住的键仍要松开。"
                 "测速时看 checks.route 指定的角色、路段和目标。没有走完这段路就先补测。"
                 "检查语音时用 checks.speech 指定角色，查看 speech_lines。finish 为 true 时要确认整句播完。"
                 "用 explore_playtest 试玩，revise_playtest 只提议。要让本地模型自动修改和复测，用 iterate_playtest。"
                 "若只缺 finish_events 指定的事件，确认操作权仍在 AI 手里，再继续本局。用 evaluate_playtest 核对 finish_event 和其他检查结果。"
                 "用 reviews 查看每次与原局的对照，kept_change 表示最终保留的修改。遇到 feedback_changed 先读新意见。"
                 "playtest.pending_trials 列出复测未确认的改动，也包含正在试玩的改动。下一轮自动调参先恢复已中断的试改，冲突时核对作者的编辑。",
                 "inspect_playtest_profile begin_playtest read_playtest read_playtest_image control_playtest evaluate_playtest "
                 "comment_playtest read_job_timeline explore_playtest revise_playtest iterate_playtest", ["redflag-async-performance"]),
    "review": ("比较、保存与撤销资产改动",
               "用资产名、字段、原值与新值提出修改，把依据留给作者。按稳定编号选中列表项，保留用于查找的字段。例如按 ID 选行为树节点，改 Name。"
               "接手已有修改时，先用 list_asset_changes 找编号，再用 get_asset_change 核对字段和理由。"
               "应用和撤销都传入刚核对的 version。记录有变化时先重读差异，不能直接用新版本重试。"
               "单局回看时用 publish_creation_review 发布局号和试玩配置。给 get_creation_review 传 input_id 可查一次模型选择的原图、按键和结果。"
               "将 seen 或 result 的 file 交给 read_review_image 查看已发布的图片，也可用 hud_text 中的区域复查局部。"
               "保留修改前后的试玩编号。用 publish_creation_review 的 playtest 选项核对实际加载的场景、界面、角色和行为树，"
               "把两局结果交给 Forge 审阅。撤销时给 apply_asset_change 传原编号和 undo=true。",
               "list_asset_changes get_asset_change propose_asset_change apply_asset_change "
               "list_creation_reviews get_creation_review read_review_image publish_creation_review", []),
    "package": ("打包场景与本机试玩程序",
                "从已保存的场景追查脚本、模型、贴图等引用，准备完成后生成包。"
                "取回档案路径和清单；需要在本机启动时选择带 Debug 运行程序的包。",
                "list_scenes scene_dependencies package_scene", []),
}


def topics():
    return {key: value[0] for key, value in WORKFLOWS.items()}


def read(topic):
    if topic in WORKFLOWS:
        title, steps, tools, skills = WORKFLOWS[topic]
        return {"topic": topic, "title": title, "steps": steps, "tools": tools.split(), "skills": skills}
    if any(topic in skills for _, _, _, skills in WORKFLOWS.values()):
        path = ENGINE / ".agents/skills" / topic / "SKILL.md"
        return {"skill": topic, "source": path.relative_to(ENGINE).as_posix(), "text": path.read_text(encoding="utf-8")}
    raise ValueError("请从 get_capabilities.workflows 选择主题，或填写该主题返回的 skill 名。")
