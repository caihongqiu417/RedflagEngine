# 在 Forge 里审查一次改动

打开 Vulkan 版 Forge，选择 **窗口 → 创作审查**。下拉框里的每个案例都对应一次可以复查的改动。“改动与复测”写明这次想做什么、各系统改在哪里，以及怎样重复这次操作。“图片”可以点击放大，“文字回执”显示测试工具实际写下的内容，也可复制到自己的排错笔记。

例如，打开“主角的落地恢复时间”，看图片中蓝色和橙色的角色骨架，再到回执页选“修改后的 C# 事件”。角色 1992 在 0.30 秒收到了恢复结束通知。角色 1993 刚开始就改播待机，结束通知的最后一个值为 True，表示期间发生了打断。这样可以分别检查改动在编辑器里长什么样，以及游戏脚本读到了什么。

“活动角色的方向光阴影”使用 RenderDoc 回放导出的两张图。两张图的相机和角色位置相同，分别关闭和开启人物阴影。可以先看脚下的地面，再打开数值回执查看有多少像素受到遮挡。回执里还保留了程序版本和帧号，便于回到同一次采集。

![同一机位，左图关闭、右图开启人物投影](../output/validation/creation-review/animated-shadows.png)

这是正式 Vulkan 编辑器打开阴影记录的窗口截图。角色脚边向右伸出的灰影只出现在右图。点「放大」可看原始画幅。动作案例的左图则能看见保存时与草稿时的骨架姿势。[动作记录的窗口截图](../output/validation/creation-review/animation-events.png)

## 试玩和回放

检查脚步或出拳时，调用 MCP 的 `begin_playtest`，给 `pose_nodes` 填入模型里要看的骨骼名，例如维修员的 `foot.L`、`toe.L` 和 `hand.L`。游戏每帧把这些关节的世界坐标连同剪辑名、播放时间写进角色记录。脚尖相对地面的变化能用来查滑步，拳头相对肩膀的变化能用来查手臂有没有伸出。普通游玩省略这个参数即可。[维修站实拍与逐帧数据](../output/validation/packaged-watt/animation/README.md)

选择「试玩回放」，下拉框里是当前项目录过的各局游戏。每局显示场景、试玩目的、运行状态和谁在操作。游戏由 AI 操作时，可点「接管操作」自己玩，再点「交给 AI」。如果试玩在另一个进程运行，编辑器先显示等待消息，收到那一局游戏的回执后才显示新的操作权。

想检查玩家卡在哪里，可以取消「跟随最新帧」，拖动「本局进度」，或用「上一张截图」「下一张截图」寻找画面。角色位置和按键逐帧记录，窗口截图的间隔更长。截图上方标着采集的帧号范围。查一个动作时，请同时看选中帧的时间、输入和事件。展开「角色与交互物体」可读位置、生命值、当前动作及物品。录音会注明请求、设备首次读到人声、开始前取消或中途停止。「回听已播放部分」只播到那一帧设备实际读过的位置，「试听合成整句」则打开完整 WAV。例如维修站中角色 1102 的一句话已合成 2.16 秒，设备在第 12 帧停在第 14700 个采样。以每秒 16000 个采样计算，当时只播了 0.919 秒。[录音与设备回执](../output/validation/playtest-audio/station/media.jsonl)

「设为对照帧」固定当前的画面，再拖动进度条就能看同一局的前后变化。若改过关卡再试一遍，在「对照试玩」选修改前的那局。左图显示对照局，右图显示本局。两条进度可以各自拖动。「对齐经过时间」按游戏已运行的秒数寻找对照帧，遇到两次操作时刻不同的情况，可以再手动选准。想留下具体意见，在「本帧批注」选整帧或场景物体，输入现象，点「保存到这一帧」。开始输入后，画面会停在正在评论的帧。之后用「跳到批注」找到它。

![维修间的两局真实游戏在 Forge 并排回放](../output/validation/creation-review/forge-playtest.png)

在这张图里，蓝绿色物体是操作员，橙色物体是阀门。左图采于修改前第 2677 至 2682 帧，按 W 后操作员仍留在原地。右图采于修改后第 2520 至 2526 帧，操作员已走到阀门前，左上方提示阀门已打开。两局各自的帧号和经过时间都能在图上找到。原始会话包含按键回执、每帧的位置和从游戏窗口取得的图片。[两局原始记录](../output/validation/harness-valve)

## 试玩目标与完成时间

　　在 Forge 的「窗口 → 创作审查」打开「Valve · 到达控制台与开阀」，选择输入编号 1。操作员按 W 走了 1.25 米，左上角提示「E 打开阀门」。换到编号 3，模型按了 E，操作员留在原地，提示已变成「阀门已打开」。编号 2 是松开 W 的回执。两次操作中，走路改变了位置，开阀改变了任务状态。[实机操作对照](../output/validation/ai-probe-finish) · [带放大图的排错记录](../output/pdf/Redflag-Playtest-Finish.pdf)

　　如果你也要让 Agent 检查一扇门或一个开关，先找到游戏确认操作成功时发出的事件。维修间的 [Operator.OnUpdate](../examples/valve-room/ValveRoom.cs) 会先检查玩家能否够到阀门，打开后才发出 `valve_open`。[试玩配置](../examples/valve-room/assets/playtests/valve.json) 把它写在 `finish_events` 中。列出多个名字时，任意一个出现就结束试玩，队友也可以先完成。若目标有明确的执行人、顺序或时限，再用 `checks.transitions` 限定角色和前后事件。成功和失败应取不同的事件名，工具只按名字匹配。

　　调用 `explore_playtest` 时，`rounds` 表示这次最多操作几步。先让模型走一步，再用 `evaluate_playtest` 读 `current`。如果 `finish_event` 为空，且只发现 `finish_not_observed`，可以在仍由 AI 操作的同一局里继续。已经结束的游戏要重新开局。有人接管时先让人操作。游戏发出目标事件后，两项工具会给出相同的事件名、实体编号和首次出现的帧号。再请求试玩也不会重复按键。

　　评测还会核对原有的位移、耗时和其他要求。只观察队友时，缺少结束事件仍返回 `observation_incomplete`。没有填写 `finish_events` 的项目沿用原有检查。只给结束事件、没有设置其他检查时，看到事件后返回 `observed`，自动调参不会据此保留改动。

　　2026 年 12 月 16 日复查时，在样例副本里只去掉了开阀的计时要求，保留位移检查和开阀目标。旧评测在第 1554 帧给出通过，第 1751 帧才开阀。修复后，Release 在第 515 帧提示继续，按 E 后查到第 646 帧开阀。交付分支的 MCP 配合本机 Debug 播放器另跑一局，记录在第 620 帧。两局都由本地 Qwen3-VL-2B 根据画面和状态选择操作，使用 144 个图像 token 的上限。这次只验证操作与事件，未测试模型识别小字的准确率。

　　维修站则由测试脚本先按 F1 看帮助，再按 V。第一次核对只有按键记录，没有切换视角。第 88 帧，相机 1100 发出 `camera_mode`，这次的内容是 `FirstPerson`。该配置只在内存里使用，原有游戏配置保持不变。[三次试玩和维修站的分段记录](../output/validation/ai-probe-finish/checkpoints.json)

　　自动修订时，只缺目标事件会先停止调参。如果同时测到按住 W 仍走不动，工具可以提出修订，复测通过才保留。这次把样例走速改成零、字号改成 12，模型按任务要求恢复到每秒 2 米和字号 26，重新开局后第 497 帧开阀。另一个测试让角色走完测速路段但没有抵达终点，工具撤销了那次试改。后者用临时帧记录复现，见 [check_iteration_recovery.py](../tests/check_iteration_recovery.py)。

　　可在仓库根目录用 MCP 虚拟环境运行 `python tests/check_iteration_recovery.py`。要让本机模型实际进游戏，先构建播放器和脚本、启动决策服务，再按 [check_playtest_iteration.py](../tests/check_playtest_iteration.py) 的 `--exe` 与 `--endpoint` 选择播放器和服务。脚本只改临时项目，成功后会把记录写入 `output/validation/harness-valve`。排查时参考了 [Gymnasium 对游戏结束与外部时间限制的区分](https://gymnasium.farama.org/tutorials/gymnasium_basics/handling_time_limits/)。Redflag 依据自身的游戏事件评测，没有增加训练框架依赖。

## 离开目标后的位移检查

　　在 Forge 的「窗口 → 创作审查」打开「Valve · 位移不足」。第一张图里，操作员已经站在控制台前，按 W 没有继续向前走。第二张图里，操作员已经退开，再按 W 仍然走不动。打开 [按键和位置记录](../output/validation/ai-probe-movement/trajectory.json)，对照 `blocked.inputs` 中的后退和最后一次前进。操作员已经从 1.250 米退到约 0.125 米，最后一次按住 W，起点和终点却重合了。[图解与源码](../output/pdf/Redflag-Playtest-Movement.pdf)

　　这个故障是测试脚本在维修间副本中刻意制造的。按 E 开阀后，脚本停用了 W。旧版只要查到这名操作员曾经到达过，就不再检查往后走了多远。用新旧程序重放同一局的 1,334 帧，旧版给出通过，新版只标出最后那次前进。第 1013 帧是按键前的位置，游戏在第 1014 帧收到 W，第 1261 帧收到了松键。换回正常样例，最后一次前进走了 1.134 米。

　　[维修间配置](../examples/valve-room/assets/playtests/valve.json) 在 `checks.movement.walk` 里写了两项约定。每次前进至少要走 `min_m` 指定的 0.15 米。操作员自己发出 `until_event` 指定的 `at_panel` 后，若一直留在原处，再按 W 走了零米，评测会把这一步记进 `redundant_inputs`，方便回看。首次走近仍按 0.15 米检查。距离取按键前后两点的直线距离，往返同一位置时需要再看中间的轨迹。

　　[Exploration.track_arrivals](../scripts/redflag_mcp/playtest_exploration.py) 允许操作员进入开阀范围后，继续走完当时那一步。松键后，只要记录的坐标变化，到达记录就会失效。这项判断没有设置距离容差。有人接管、角色暂时消失或记录缺帧时，工具也会放弃旧记录。自动试玩和[事后评测](../scripts/redflag_mcp/playtest_metrics.py) 共用这一判断。模型思考期间如果角色被推开，[试玩程序](../scripts/redflag_mcp/playtest_agent.py) 会更新可选动作再询问模型。测试用模拟回复复现了这种时序。

　　另用维修站 Release 实测，队友 1102 先到达，玩家 1101 随后按 W、S、W，三次分别移动 1.704、1.870 和 1.931 米。为了单独检查事件属于谁，这一局在内存中沿用了样例的 0.15 米要求，前进时检查 `watt_arrive`。游戏的试玩配置没有改动。独立维修间还用本地 Qwen3-VL-2B 另跑了两局，第一局走速为零，模型恢复走速和提示字号后重新开局，在第 493 帧开阀。

　　复测需要先构建 Release 播放器和脚本。在仓库根目录激活 MCP 的 Python 环境后，运行 `python tests/check_playtest_movement.py` 检查故障副本，再运行 `python tests/check_playtest_hud_return.py` 检查正常往返。前者会打印临时项目的试玩目录，原始帧在其中的 `frames.jsonl`。只检查接管、缺帧和到达时机时，可以运行 `python tests/check_playtest_evidence.py`。

## 按键与实际位移

　　在「窗口 → 创作审查」里打开「Valve · 按键与实际位移」，选择输入 1。第一张图里，青色操作员和橙色控制台之间还隔着一段距离。第二张图里，他已经靠近了半米，但按住 W 期间显示的最远距离是零。两张图之间究竟发生了什么，可以对照[按键回执和逐帧位置](../output/validation/ai-probe-input-timing/timing.json)里的 `delayed`。[实机图与排错记录](../output/pdf/Redflag-Playtest-Input.pdf)

　　这局用的是独立维修间的测试副本。脚本固定选择 W，特意让角色在松键后的下一帧才移动。第 42 帧按下 W，第 292 帧松开，操作员的横坐标一直为零。第 293 帧脚本把他推开半米。旧版一直到第 302 帧才读到位置，于是把这半米记成了按 W 的结果，超过样例规定的 0.15 米，误判通过。新版重新读完这局的 369 帧后，整局路程仍是半米，前进这一步的位移是零。

　　[游戏处理命令时](../Redflag/src/Redflag/Debug/PlaytestSession.cpp)就会写出回执，其中的 `seq` 是执行命令的帧号。游戏更新完角色才写出这一帧的位置。[input_frames](../scripts/redflag_mcp/playtest_agent.py) 从上次读到的地方继续等，按帧号找出按键前一帧和执行当帧。开始时取前一帧的位置，松键时取执行当帧的位置。这样，按下第一帧走过的距离会算进去，松键后下一帧的移动会排除。若角色在按键期间被传送，单看两端的坐标仍无法区分行走和传送。

　　旧局也可以重新评测。[assess](../scripts/redflag_mcp/playtest_metrics.py) 用输入编号把模型选择和游戏中的按键对应起来。能找到完整操作时，按实际帧号重算，原局文件保持原样。为了检查位置记录中断的情况，我们分别在维修站和独立维修间的回放副本中，去掉了第 30 帧和第 802 帧的目标角色。两次都得到 `missing_actor`，调参流程停下等待补测。其他完整的按键仍有测量结果。

　　维修站另跑了两局 Release。两局都按 W 前进、按 S 后退。其中一局又发送了一个无效键名。第 2126 帧，游戏拒绝了第 5 条命令，原因是 `unknown_key`。以前自动调参会停止并撤销试改，Forge 仍可能写出「通过检查」。现在评测会报告 `input_rejected`，审查页能看到命令编号、帧号和原因。完整报错留在原局的 `receipts` 目录。自动撤销另用[临时项目](../tests/check_iteration_recovery.py)复测。

　　维修站原始操作表没有配置位移要求。直接从 MCP 查询时，正常局返回 `observed`，被拒绝的一局返回 `findings`。在内存里加上与维修间相同的 0.15 米要求，正常局两次分别移动 1.827 米和 1.882 米，均通过。另用本地 Qwen3-VL-2B 在独立维修间完成走速和提示字号的修订，前后两局 6 次操作的记录都与游戏回执吻合，第二局在第 578 帧开阀。这两局由模型自行选择操作。

　　复测时，在仓库根目录激活 MCP 的 Python 环境，构建 Release 播放器和游戏脚本后运行 `python tests/check_playtest_input_frames.py`。它会在临时项目里制造松键后的移动，并打印原始记录目录。要单独检查历史记录和自动撤销，可以运行 `python tests/check_playtest_evidence.py` 和 `python tests/check_iteration_recovery.py`。

## 单局操作回看

　　在「窗口 → 创作审查」选 “Valve · 操作回看”。操作员已经站在阀门前，模型又按了两次 W。两次按键期间，角色都留在原地。接着模型改按 E，操作员仍然没动，但游戏发出了 `valve_open`。如果只比较按键前后的位置，这三个动作看上去完全一样。[开阀记录与实拍](../output/validation/ai-probe-valve)

　　模型决定下一步以前，`explore_playtest` 会读游戏已经接收的按键。每次按住一个键，工具就从按键前一帧开始，一直看到松开的那一帧。即使角色最后退回了起点，途中走出去的距离也会留下来。捡到物品时背包数量有变化，或者游戏报告本人的交互事件，这些都能说明操作期间发生了什么。

　　如果同一人连续两次用同一种方式按同一个键，位置、记录的其他属性都没有变化，也没有相关事件，下一次就让模型从配置里的其他按键中挑一个。如果没有其他键，这轮到此结束。换过一次就能再试原键。两次是给试玩选下一步用的经验值。只凭这段记录还不能断定游戏出了错，例如打开帮助页时，人物也可能完全不动。

　　不必预先写 `checks`。其他 Agent 通过 `control_playtest` 发出的按键同样能触发这个判断。主动选下一步由 `explore_playtest` 负责，`evaluate_playtest` 只读记录。找到的片段放在 `current.probes` 中。每组的 `attempts` 保存两次操作，`alternative` 是紧接着的换键结果。读 `from` 时要往后数一帧才是实际按下的时刻，`peak_m` 表示期间离起点最远有多少米。遇到人工接管、同时按多个键、角色消失、记录断帧或期间已有反应，就停止把这些操作放在一起比较。

　　结束一局后，调用 `publish_creation_review`。把下面的局号和文件名换成你的记录，`case` 取一个新名字。即使还没提出任何资产修改，也能把这一局交给开发者复查。

```json
{
  "case": "valve-input-review",
  "description": {
    "playtest": {
      "session": "20261214T052446Z-096191eb97",
      "profile": "probe.json"
    }
  }
}
```

　　「改动与复测」列出最早的三段。「图片」给出第一段附近的实拍，标签注明拍摄时游戏实际经过的帧。截图与按键未必落在同一帧。「文字回执」保留全部片段，`model_choices` 中的输入编号可以和 `probes` 里的 `input` 对上。原始逐帧记录、游戏事件和模型看到的内容仍在项目的 `captures/playtests/<局号>/` 里。请用本局的配置文件发布，重命名按键后重新评测会按新配置解释输入。

![Forge 显示模型在连续两次交互后尝试前进，角色走出了 1.28 米](../output/validation/ai-probe-station/steps.png)

　　这次在维修站做了两局对照。测试客户端先两次按住 E，每次约 1.5 秒。模型看到第二次松键后的实拍，在前进、左移和右移中选了前进。第一局 W 已经送到游戏，角色却一步没走。第 11 帧的 `script_asset_error` 显示，输入目录通过链接指到了项目外。脚本不能从那里读取 `input/station.input.json`。把同一份文件放进副本自己的资源目录后，第二局按 W 期间角色最远走出 1.28 米，游戏还记录了脚步。两局的场景、程序和输入文件内容相同。[输入文件未能读取](../output/validation/ai-probe-input) · [正确载入后的对照](../output/validation/ai-probe-station)

　　看到 `asset_errors` 时先查对应帧和文件。脚本可能允许某项配置缺省，所以评测保留原本的验收结果。自动调参会暂停，等开发者核对完文件再复测。这项记录覆盖 C# 协程已经接收的文本读取错误，尚未覆盖模型、贴图和音频的全部加载途径。

　　实现见 [按键期间的观察](../scripts/redflag_mcp/playtest_exploration.py)、[模型选择](../scripts/redflag_mcp/playtest_agent.py) 和 [Forge 回看](../scripts/redflag_mcp/playtest_review.py)。选下一步时参考了 [Go-Explore 论文摘要](https://arxiv.org/abs/1901.10995) 和 [作者的 StochasticArchive](https://github.com/uber-research/go-explore/blob/master/policy_based/goexplore_py/archives.py) 中区分尝试次数与目标达成情况的做法。Redflag 只记当前操作和前一次尝试，不保存可恢复的游戏快照，也没有训练强化学习模型。

## 模型选择与游戏反应

　　在「窗口 → 创作审查」打开「Watt-Station · 操作对照」，选「操作对照」。先看蓝色机器人右边的红色工具箱，再看右图。人物始终在屏幕中央，工具箱却离他更近了。游戏记录显示，角色按住 W 时最远走出 1.25 米，还触发了一次脚步事件。

![维修站实拍。第 1 步是模型选的前进，输入编号是 5，前面还有测试客户端的两次按下和松开](../output/validation/ai-choices-station/forge.png)

　　这里有三种时间。模型拿到的是第 80 帧的角色状态，左图拍摄时游戏已经走到第 83 至 84 帧。等模型作出选择，游戏到第 449 帧才收到 W。第 457 帧松键，右图摄于第 466 至 468 帧。查模型当时看到了什么，要看左图。查游戏有没有响应，还要看下方的按键时间、位移和事件。两次截图之间的其他变化也可能来自游戏本身。

　　再打开「Valve · 操作对照」，在「模型选择」中依次看四步。第一步抵达阀门，第二、三步仍然向前，第四步改按 E。这一次角色没动。点击右图下方的「放大」，看左上角的开阀提示，再与图下的 `valve_open` 对照。[维修间窗口实拍](../output/validation/ai-choices-valve/forge.png) · [四步的按键、事件和图片文件名](../output/validation/ai-choices-valve/choices.json)

　　「第 4 步」表示这是模型的第四次选择。「输入编号 7」是游戏给这次按下 E 的编号。松键也有自己的编号，其他客户端还可能在中间插入操作。想让另一个 Agent 复查同一步，把案例名和输入编号一起给它。在 MCP 里调用 `get_creation_review` 时传入下面的参数即可。省略 `input_id` 可以看整份清单。

```json
{ "case": "ai-choices-valve", "input_id": 7 }
```

　　如果项目还保留着原局，点「回到原局」会把两张图定位到同一条时间线上。选中想讨论的帧和角色，再写「本帧批注」。仓库里的两份示例只带发布时的图片和回执。完整试玩留在采集它们的项目里。原局移走、场景版本不符或原图被替换时，Forge 会提示核对。

　　发布沿用上节的单局操作。图片模式下，工具在最后一次松键后最多等 3 秒，让截图有时间写完。人接管就停止等待。如果拍摄期间已经有人再按键，右边留空。模型只收到文字时，左边会说明这一点。旧日志里找不到原图依据的，仍在「图片」里按实际拍摄时间标注。

　　[Playwright Trace Viewer 的 Snapshots 一节](https://playwright.dev/docs/trace-viewer#snapshots)把一次操作前后的页面放在一起，便于核对当时发生的变化。游戏在模型思考期间仍然运行，所以 Forge 另外保留了模型收到的原图。[试玩工具](../scripts/redflag_mcp/playtest_agent.py)在发送时记录图片内容的 SHA-256 校验值。[发布工具](../scripts/redflag_mcp/playtest_choices.py)按输入编号核对游戏回执和原图，再选取松键后的第一张完整实拍。[Forge 的操作对照](../RedflagForge/src/UI/CreationReviewPanel.cpp)和 MCP 共用这份记录。

　　复查这两局时，在仓库根目录用项目的 Python 环境执行下面的命令。第一行打开维修站的操作对照。关闭窗口后，第二行用临时项目模拟人工接管、松键后才拍到画面和原图被替换等情况。最后一行使用 Debug 版 Forge 的实际按钮，检查回到原局时能否找到指定的两帧。

```powershell
python scripts/redflag_mcp/creation_reviews.py open ai-choices-station --page choices
python tests/check_playtest_choices.py
python tests/check_review_controls.py
```

## 试玩中途给 AI 留意见

　　让 AI 在维修站往前走。趁它还在看图，打开「窗口 → 创作审查 → 试玩回放」，选中正在运行的那局。在「本帧批注」里选玩家，写下“先向右移一步，暂时不要往前走。”，点「保存到这一帧」。也可以选整帧，记录几个角色一起出现时的问题。回放停在你选的帧，游戏仍在运行。需要马上制止操作时，请直接接管。

　　AI 等待回答时收到新意见，会放弃旧回答，重新看当前的游戏状态。最新的要求只在下一步单独提醒一次，最近三条批注仍会随之后的请求发给配置的模型。已经交给游戏的按键会照常松开。给结束的试玩补批注可以帮助复查，已经发生的动作会原样保留。

![维修站的操作对照，批注对应第 26 帧，游戏在第 750 帧收到 D](../output/validation/ai-feedback-station/forge.png)

　　打开「创作记录 → 操作对照」。图中「随请求发送」说明模型收到了哪条批注。接下来要看它选了什么，游戏又做了什么。左图里角色站在空地上，右图里已经走到了蓝桶旁的草丛。下方的 1.25 米是从按下 D 到松开 D，玩家离起点最远的距离。「回到原局」可以查原话。对外分享的操作记录只带批注编号、帧号和对象，发布图片前仍要检查画面里有没有私人内容。

　　这次用两个 MCP 客户端分别负责试玩和写批注，给同一版 Release 游戏换用修改前后的工具。[维修站记录](../output/validation/ai-feedback-station/comparison.json)中，旧工具仍按 W 前进了 1.29 米，新工具只按了 D。[独立维修间](../output/validation/ai-feedback-valve/forge.png)的要求是“先往入口退一步，阀门先别开。”，旧工具按 E 打开了阀门，新工具按 S 后退了 1.15 米。[逐次请求与游戏事件](../output/validation/ai-feedback-valve/comparison.json)里能看到第一次请求被取消，这一局没有开阀事件。两次改令都用普通中文，没给模型指定按键。

　　让外部 Agent 也能处理临时改令，先调用 `read_playtest`，取回当前的操作权编号 `control.generation` 和最新批注编号 `feedback_id`。没有批注时编号为 0，也要原样传给 `control_playtest`。如果此时另一个人刚写了批注，按住、点按和移动鼠标的请求会被拒绝。重新读取意见和现场，再选操作。松键和交接操作权始终能走原来的流程。旧客户端省略编号就没有这项保护。

　　自动调参还会合并原局和失败复测中最近六条意见。生成建议、试用修改或准备保留结果时，若相关局又有新批注，会以 `feedback_changed` 停下。复测通过的那局有人写了意见，也要停下。试用中的改动会按原来的撤销规则处理，遇到手工改过的同一字段，先检查冲突再决定用哪一版。

　　[试玩程序](../scripts/redflag_mcp/playtest_agent.py)和 [VS Code 的取消处理](https://github.com/microsoft/vscode/blob/main/src/vs/base/common/async.ts#L18-L75)都要处理一种情况。调用者已经不需要结果了，原来的任务却还在运行。本机服务一次只处理一个请求，现在给排队和作答各留 35 秒。用 CPU 运行 Qwen3-VL-2B-Instruct 时，从批注所指的帧到按键生效，维修站这一局用了 40.61 秒，维修间用了 22.13 秒。两次间隔都包括等待旧请求和处理图片的时间。它们不能直接当成模型生成文字的耗时，也不足以估计平均延迟。

　　在仓库根目录使用项目的 Python 环境，可以打开上图、核对另一局的文件，再用临时项目检查改令和撤销。通过 MCP 复查时，调用 `get_creation_review`，维修站选 `ai-feedback-station` 的输入 1，维修间选 `ai-feedback-valve` 的输入 3。

```powershell
python scripts/redflag_mcp/creation_reviews.py open ai-feedback-station --page choices
python scripts/redflag_mcp/creation_reviews.py check ai-feedback-valve
python tests/check_playtest_feedback.py
python tests/check_iteration_recovery.py
```

## 改令后的等待时间

　　在「创作记录」里选「维修站 · 改令后的等待」，再点「操作对照」。步骤名里的“等回答 25.15 秒”表示试玩程序发出最后一次请求，等了多久才拿到这次选择。服务排队、读取图片和返回结果都算在内。旁边的“重选 1 次”表示按键前放弃过一次选择。有人补充意见、别的客户端先按了键，或者连续两次没动的角色终于有了反应，都可能让程序重新选择。时间和次数分别由 `get_creation_review` 返回的 `wait_ms` 和 `retries` 给出。旧记录缺少计时时，面板留空。

![维修站的玩家从空地走到蓝桶旁，步骤名显示等回答 25.15 秒和重选 1 次](../output/validation/ai-wait-station/forge.png)

　　再看游戏里的时间。批注指向第 30 帧，那一刻游戏已经运行了 5.634 秒。到了第 476 帧，游戏在 30.941 秒时收到了 D。两数相减得到 25.307 秒。这段时间还包括发现批注、重新提问和把按键交给游戏的过程。给早先的帧补写批注时，这个差值还会包含你回看和输入的时间。下面只测写给当时最新一帧的批注。

　　上节的两次复测发现，模型还在看图时，原先的程序要等它发来第一行回答，才能发现请求已经撤回。现在[本机模型服务](../scripts/decision_service.py)在发送前记住本次连接。撤回时，`ModelCancel.set` 调用 [socket.shutdown](https://docs.python.org/3.14/library/socket.html#socket.socket.shutdown) 中断收发，读取线程退出时再关闭连接。这个处理只用于本机回环地址的 HTTP 请求。外部服务和 HTTPS 仍走原来的连接方式。

　　以图中那局为例。从第一份请求开始计算，llama.cpp 在第 1.00 秒记录了取消，第 6.54 秒才结束旧任务。二者相差五秒多，因为[等待第一条回答时可以检查断连](https://github.com/ggml-org/llama.cpp/blob/b10887/tools/server/server-context.cpp#L4381-L4389)，[已经开始的计算还需要时间完成](https://github.com/ggml-org/llama.cpp/blob/b10887/tools/server/server-context.cpp#L2374-L2380)。新任务读取文字和图片用了 18.40 秒，生成回答用了 0.40 秒。现在剩下的大部分等待花在读输入上。

　　这次沿用上节的两句批注，给同一个 Release 程序交替使用新旧服务。下表从批注所指的游戏帧量到游戏收到新按键，每格是三局的中位数，括号内为最慢的一局，单位为秒。三局按最近秩法取第 95 百分位恰好是最大值，样本太少，不能据此估计日常使用中有多大概率遇到卡顿。

| 场景 | 模型运行位置 | 修改前 | 修改后 |
| --- | --- | ---: | ---: |
| 维修站 | CPU | 38.03（38.77） | 25.31（25.39） |
| 维修站 | GPU | 7.02（7.33） | 4.78（4.78） |
| 维修间 | CPU | 18.56（18.75） | 17.45（18.63） |
| 维修间 | GPU | 1.52（1.54） | 1.32（1.52） |

　　维修站的玩家每次都向右移动。独立维修间的角色每次都后退，阀门保持关闭。维修间的耗时有重叠，还看不出稳定的提升。另试了一次把 CPU 每批最多处理的输入从 2048 降到 256，同时把内部每小批从 512 降到 256。维修站花了 27.32 秒，维修间花了 17.09 秒。缩小批次没有让两边都更快，启动设置保持原样。

　　两组都在 Windows 上用 Release 版 Vulkan 游戏、1280 × 720 实拍、llama.cpp b10887 和 Qwen3-VL-2B-Instruct Q4_K_M。模型启动并报告就绪才进入游戏，每次只处理一个请求。CPU 组用 Ryzen 9 8945HX 的 6 个线程，GPU 组用 RTX 5070 Ti Laptop。两个 MCP 客户端分别发起试玩和批注。测试程序在服务开始选操作约 250 毫秒后写入 CPU 组的批注，GPU 组约 55 毫秒。测试保留了服务在连续请求之间复用计算的行为。只在同场景同设备内比较新旧版本。

　　在「文字回执」里打开「改令前后的实测」，或直接查看[维修站数据](../output/validation/ai-wait-station/timings.json)和[维修间数据](../output/validation/ai-wait-valve/timings.json)。`series` 为 `cpu` 和 `gpu` 的共 24 局用于上表，其余 4 局是小批量试验和 GPU 试跑。`gap_ms` 由两帧时间相减得到。`cancel_seen_ms` 和 `released_ms` 都从模型启动旧任务时计时。`prompt_ms` 和 `generate_ms` 分别是模型处理新输入、生成新回答所用的毫秒数。原始提问保存在各自的试玩项目里。

　　在仓库根目录执行下面的检查。第一项会让本机测试服务停在发送响应头之前，或停在发出第一行正文之前，确认撤回后下一条请求都能完成。最后两项核对分享文件的内容。另用[空项目的 C# 示例](../tests/check_model_connection.py)在 .NET Framework 和 Mono 上测试了图片问答、取消后重新提问和断线，[两次运行记录](../output/validation/ai-wait-sdk.json)保留了模型的回答。

```powershell
python tests/check_model_cancellation.py
python tests/check_playtest_feedback.py
python scripts/redflag_mcp/creation_reviews.py check ai-wait-station
python scripts/redflag_mcp/creation_reviews.py check ai-wait-valve
```

## 两个客户端接力

　　在 Forge 的「创作记录」里打开「维修间 · 两个客户端接力」，选「操作对照」。左上角的字很小，可以点开原图看。操作员已经站在阀门前，地上橙色的阀门和蓝绿色的操作员几乎重合。判断这一步有没有成功，先看游戏收到了什么键，再看有没有开阀事件。

　　复现时，一个 MCP 客户端请求 AI 试玩。测试程序暂时扣住第一张实机图，第二个客户端用 W 把操作员带到阀门前并松键，再让第一个客户端继续。两个客户端都使用本局的 AI 操作权。这个测试专门控制了截图返回的先后，游戏里的位置和事件均由实际操作产生。

　　原先，模型拿到的是出发时的位置。等它回答后，程序发现这一局又有了输入，放弃旧回答，再问一次。这时位置已经正确，模型还是选了前进。[接力过程](../output/validation/ai-handoff-valve/handoff.json)里，`previous` 和 `fresh_frame` 两局最后都按了 W。后者已经在截图返回后重读位置，只需问一次，但角色仍然原地不动。

　　问题出在选项上。负责试玩的客户端只查了自己过去的选择，另一个客户端直接按的 W 没写进这份记录。现在 [play_rounds](../scripts/redflag_mcp/playtest_agent.py) 同时读游戏确认的按键。第 461 帧按下 W，第 549 帧角色 102 触发到达事件，第 789 帧松键。[试玩配置](../examples/valve-room/assets/playtests/valve.json)里，`checks.movement.walk.until_event` 写的是 `at_panel`。这一次前进已经到达目标，下一步先让模型从打开和后退之间选。玩家专门要求重试时，原来的动作仍可选。

　　打开「文字回执」查看 `handoff` 的三局。两局目标是开阀，模型都选了 E，游戏各报告一次 `valve_open`。另一局只要求走到阀门前，到达以后没有再问模型。删去到达规则后，两局只给一步的测试都没打开。另两局允许尝试四步，前两次 W 都没有移动，第三次换 E 才打开。这是连续尝试的结果，给其他游戏配置时仍要核对自己的事件名称和角色编号。

## 截图与角色状态

　　试着对照[操作记录](../output/validation/ai-handoff-valve/choices.json)里的三个时间。截图采自第 1132 至 1138 帧，角色位置取自第 1157 帧，游戏在第 1380 帧收到 E。截图写完时，场景可能已经变化。程序现在把截图的时间范围和角色状态的帧号告诉模型，等待期间如果有人先按了键，就重新找按键后的画面。如果目标已达成，直接结束本轮。

　　把原图和事件原文保留下来，仍然可以减少重复计算。比如瓦力在走动，坐标一直在变，但开局发生过的事没有变。把已有事件排在附近对象的坐标之前，支持[复用相同开头的模型服务](https://github.com/ggml-org/llama.cpp/blob/b10887/tools/server/server-context.cpp#L3217-L3225)可以少算一段输入。发给模型的 JSON 还[省去了分隔符旁的空格](https://docs.python.org/3/library/json.html#json.dump)。字符串内部的空格、精确坐标和完整 JPEG 都保留。试过把图片排到文字之前，同图追问能复用更多输入，但换图时有一次等待从 4.76 秒增加到 6.94 秒，因此保留原顺序。

　　沿用前面的改令方法，两个客户端分别负责发起试玩和写批注。Windows Release、Vulkan、RTX 5070 Ti Laptop、1280 × 720 截图、llama.cpp b10887 和 Qwen3-VL-2B-Instruct Q4_K_M，模型一次处理一个请求。模型就绪后交替运行两版，收到第一次请求约 55 毫秒后写批注。两份数据里各有十二局。下表每格为六局中位数，括号内是最慢的一局。表中的输入量按 llama.cpp 实际重新处理的 token 数计算，包含图片。每个 token 是模型处理的一小段文字或图像。不同批次使用的游戏程序版本可能不同，只在这张表内比较。

| 场景 | 实际处理量（修改前 → 修改后） | 原来，从批注到按键 | 现在，从批注到按键 |
| --- | ---: | ---: | ---: |
| [维修站](../output/validation/ai-picture-station/timings.json) | 2466.5 → 1750.5 | 4.96 秒（5.21） | 4.26 秒（6.35） |
| [独立维修间](../output/validation/ai-picture-valve/timings.json) | 1137 → 1140 | 1.36 秒（1.48） | 1.35 秒（1.60） |

　　维修站六局里有五局快于旧版最快的一局，另一次旧请求直到 3.08 秒才结束。维修间的角色和事件少，补上截图时间以及另一个客户端的操作后，处理量基本不变。只凭这些样本还看不出稳定的提速。

　　另外，我们拿[维修站原图](../output/validation/ai-handoff-valve/station.jpg)和阀门打开前后的画面单独提问，没有提供游戏事件。五道题各调换一次选项顺序。模型两次都找到了右边的蓝桶，却把货架脚下的红箱看成蓝色，把左下角的 Q 读成 E。开阀前的提示也有一次读错。[十次回答](../output/validation/ai-handoff-valve/vision.json)都有原图指纹和备选项。游戏报告了开阀事件，可以据此确认功能生效。提示是否清楚仍要单独检查。

　　用 MCP 调用 `get_creation_review`，案例名为 `ai-handoff-valve`，输入编号为 3。也可以从仓库根目录用项目的 Python 环境复查。

```powershell
# 查看原图、确认按键和开阀事件
python scripts/redflag_mcp/creation_reviews.py open ai-handoff-valve --page choices

# 用临时项目检查等待中的新输入、批注和交接
python tests/check_playtest_feedback.py
```

## 同一张截图里的细节

　　看维修站[按 D 之前的画面](../output/validation/ai-picture-station/seen-1.jpg)，右边货架脚下放着红箱子。[松键后的画面](../output/validation/ai-picture-station/result-1.jpg)里，同一个位置只看得到机器人的外壳。红箱子还在，随着镜头移动，它在屏幕上的位置偏左了。

　　外部助手可以在这一局用 `read_playtest_image` 取回原图。第一次返回的 `seq` 是 24，表示截图从第 24 帧开始。再传同一个 `session`、`seq=24` 和 `region=[853,421,218,171]`，就能单独查看货架脚下。前两个数是从截图左上角向右、向下数的像素，后两个是宽和高。按保存的截图尺寸 `image_size` 选取，这里是 1280 × 720，游戏窗口 `client_size` 则有 1920 × 1080。

　　[read_playtest_image](../scripts/redflag_mcp/server.py) 会找出从指定帧或更早开始采集的最近一张图。未传区域就返回完整 JPEG，传入区域就从这份 JPEG 读取像素，返回 PNG。核对两次的 `seq` 和 `image_sha256`，就知道局部取自哪张原图。第 116 帧沿用旧坐标只能看到机器人。把区域改成 `[650,421,218,171]`，就能重新看到箱子。三次返回的局部都与各自原图的对应像素逐一吻合。

　　在 Forge 的「维修间 · 两个客户端接力」中，打开「文字回执」里的「整图与局部的同题复查」。前面五个问题中，判断蓝桶在左边还是右边需要整图，另外四题可以单看局部。沿用两种选项顺序，模型看整图答对 3 次，看局部答对 8 次。[八组对照](../output/validation/ai-handoff-valve/regions.json)保留了原题、选项、坐标与两次回答。区域由测试者事先选好，结果只反映这几处细节的辨认表现。`explore_playtest` 仍使用完整画面，外部助手可以按需复查。

## 跟着提示位置看实机

　　在 Forge 的「创作审查」里打开「维修间 · 开阀后再次靠近」。先看[旧脚本回来时的提示](../output/validation/ai-hud-valve/before-3.png)。第 364 帧已经开阀，第 759 帧角色重新靠近，[旧脚本又报告阀门仍然关闭](../output/validation/ai-hud-valve/route.json)。[Operator.OnUpdate](../examples/valve-room/ValveRoom.cs) 现在先处理移动，开过阀就保留结果。角色仍能离开，回来时[提示保持已开](../output/validation/ai-hud-valve/after-3.png)。

　　这几张局部都按布局里的文字名 `prompt` 找到。[GameHudView::Draw](../RedflagForge/src/UI/GameHudView.cpp) 在画字前记下顶点数。[PlaytestSession::RecordHudText](../Redflag/src/Redflag/Debug/PlaytestSession.cpp) 检查新添加的字形和阴影顶点，裁到窗口内。每帧绘制结束后，`SaveHud` 只在范围发生变化时更新本局的 `hud.jsonl`，只写文字名和位置。文字消失也算一次变化。实现对照了项目自带的 [ImDrawList::AddText](../Redflag/vendor/imgui/imgui_draw.cpp#L1581) 和 [Dear ImGui 的裁剪坐标说明](https://github.com/ocornut/imgui/blob/master/imgui.h)。操作前后各留一张图片，参考了 [Playwright Trace Viewer 的动作快照](https://playwright.dev/docs/trace-viewer#snapshots)。

　　另一个案例「维修站 · 移动相位提示」保留了手动移动、工具放大字号和撤销字号的[实机记录](../output/validation/ai-hud-station/route.json)。在 MCP 调用 `get_creation_review(case="ai-hud-station", input_id=1)`，把返回的 `seen.file` 和 `seen.hud_text.phase` 作为 `read_review_image` 的 `file` 与 `region`，沿用同一个案例名。这样即使本机没有原始试玩目录，仍能核实模型当时看见的 Q 键。存档只允许读取清单中哈希匹配的图片。旧案例缺少文字位置时仍可看整图和手选区域。

　　查看进行中的试玩，用 `read_playtest_image` 返回的 `hud_text` 选区域，返回的 `hud_seq` 表示这些文字范围最近一次变化的帧号。采集中途位置发生变化时不提供区域。如果文字被另一个面板遮挡，位置仍然可能存在。实际读到什么以截图为准。这套定位适用于布局中的 Text 字段，场景中的物体、悬浮名牌和字幕另行检查。

　　在仓库根目录用项目的 Python 环境运行 `python tests/check_playtest_hud_return.py`，它用 Release 程序在临时维修间按 W、E、S、W，核对退回距离、再次靠近的位置、事件次数和提示像素。运行 `python tests/check_review_images.py` 可独立检查只有归档时的图片读取。

## 提示文字的高度

　　在 Forge 的「创作审查」里选「维修间 · 提示文字的高度」，打开图片对照。四次试玩都能走到阀门旁，按 E 后也都只开了一次阀。看左上角就能发现差别。最初的提示只有 9 像素高。点开[局部实拍](../output/validation/ai-hud-height/forge-zoom.png)能看清细节，旁边的尺寸仍是原图的 78 × 19 像素。上下各留了 5 像素背景，测字高时会扣掉这两段。

　　如果要让 AI 也检查这一点，在试玩配置的 `checks` 中加一项 `"hud_min_height_px": {"prompt": 16}`。`prompt` 对应布局中的 `Text`。维修间原来的字号是 26，在本机 1280 × 720 的截图中，字形连同阴影占 16 像素高。这次拿它作比较，其他游戏按自己的截图尺寸和阅读要求设置。省略这项就沿用原有检查。

　　[两组试改记录](../output/validation/ai-hud-height/history.json)都从字号 12 的项目副本开始。第一组里，模型直接把字号填成 16，截图上只量到 10 像素。工具撤销了修改。第二组把上次实测值也交给模型。按比例估算，12 × 16 ÷ 9 向上取整得到 22，进游戏量到 13 像素。工具撤销这次修改，保留测量结果。再用 22 × 16 ÷ 13 估出 28，这次量到 16 像素，开阀也正常。最后只在副本里保留了字号 28。

　　评测结果的 `hud_heights.prompt` 记录采样期间最小的有效高度和对应截图。碰到[启动白屏](../output/validation/ai-hud-height/start-1.jpg)，游戏可能已经记录了文字的位置。工具会略过整块纯色的区域，在同一局找到了[第 118 帧开始采集的画面](../output/validation/ai-hud-height/start-118.jpg)。全程找不到可用样本时会报告 `hud_not_observed`，停止自动试改。文字被花纹遮住、颜色接近背景、文案错误和多行文本中某一行过小，仍需看原图确认。

　　在 Windows 仓库根目录运行下面的命令。第一条只检查测量逻辑。要让模型进游戏，先构建 Release 和 ScriptCore，启动兼容 OpenAI 图像输入的本机 Qwen3-VL-2B-Instruct 服务，将示例端口换成服务的实际端口。`tests/check_playtest_iteration.py` 的 `--hud` 选项会在临时副本里生成 `height.json`，只允许修改提示的字号。模型每次选择的数值可能不同。

```powershell
.\bin-int\redflag-mcp\Scripts\python.exe -X utf8 tests/check_playtest_hud_height.py

# 每隔约 0.35 秒采集一次画面，保留按键前后和提示变化时的实拍。
$env:REDFLAG_CAPTURE_EVERY = '0.35'
.\bin-int\redflag-mcp\Scripts\python.exe -X utf8 tests/check_playtest_iteration.py --hud --exe .\bin\Release-windows-x86_64\RedflagForge\RedflagForge.exe --provider http://127.0.0.1:8080/v1/chat/completions
```

## 游戏事件与提示变化

　　在「窗口 → 创作审查」选「操作提示出现时，隐藏挡住它的进度条。」，点「图片」。第一行左右两张都是进度条。按键记录显示 E 已经松开，阀门也确实打开了。第二行左边能读到「E 打开阀门」，右边能读到「阀门已打开」。在「改动与复测」能查到这次改了界面文件中的哪一项。[Forge 实拍](../output/validation/ai-hud-events/forge-images.png) · [原局与撤销记录](../output/validation/ai-hud-events/edits.json)

　　要在自己的项目检查同样的事情，先选一条脚本会记录的事件，再选玩家此时应看到变化的那行文字。下面是 `tests/check_playtest_hud_visibility.py` 的 `make_room` 在临时项目 `assets/playtests/valve.json` 中加入的检查。将 `hud_changes` 合并到原有的 `checks` 中，原有位移和开阀条件仍然生效。

```json
{
  "checks": {
    "hud_changes": [
      {"event": "valve_open", "entity": "102", "text": "prompt", "within_s": 0.5, "min_delta": 15}
    ]
  }
}
```

　　这里检查的是 102 号操作员打开阀门时，界面中名为 `prompt` 的提示。省略 `entity` 时会检查所有同名事件。输入一次 `evaluate_playtest`，在 `current.hud_changes` 中找到事件的 `seq`。把 `before`、`after` 分别作为 `read_playtest_image` 的 `seq`，用同一个 `region` 看前后两张局部。归档后，在 `get_creation_review` 的清单中选对应的图片，交给 `read_review_image`。

　　录像工具隔一段时间抓一张图，每次采集也要花时间。这里要求前一张从事件前半秒内开始采集，后一张在事件后半秒内采完。采集过程跨过事件、前后分辨率不同、提示没有唯一位置等情况都不能用作这一对图。若有两次开阀，中间没有合适的画面，也不能把同一对图片算两次。缺少证据会报告 `hud_change_not_observed`。有图却变化太小会报告 `hud_change_too_small`。两种情况下都先停下自动调参。

　　`scripts/redflag_mcp/playtest_hud.py` 中的 `measure_change` 取能包住两段提示的最小矩形，按相同位置逐像素比较。两张灰度图中把较暗的值从较亮的值里减去，求框内平均值 `inside`，再减掉外圈的平均变化 `outside`。结果 `delta` 小于零时记零。外圈取半行字高，主要用来估算背景一起变亮或变暗的影响。[Pillow 的逐像素差值定义](https://pillow.readthedocs.io/en/stable/reference/ImageChops.html#PIL.ImageChops.difference)

　　每个像素的灰度从 0 到 255。[四组开阀实拍](../output/validation/ai-hud-events/calibration.json)的变化分别为 52.69、6.53、0 和 27.48。这次选 15，是为了在这组画面中把暗字和完全遮挡挑出来。换游戏、文字或分辨率时，建议先在同一环境留一组开发者认可的画面和一组有问题的画面。[Playwright 关于截图环境的说明](https://playwright.dev/docs/test-snapshots#generating-screenshots)

　　另一例是[维修站的两次相位切换](../output/validation/ai-hud-shift/shift.json)。第一次按 Q 的实拍有一张横跨事件，下一张到事件后约 1.04 秒才采完。0.8 秒的检查保留缺测结论。另取 1.25 秒内的图复查，能看到相位倒计时。这两个时间量的是截图与事件相隔多久，无法据此推断游戏显示延迟。

　　文字写错、背景中有东西恰好从字后经过，都可能产生很大的差值。这个值只告诉我们这块画面改动了多少。检查文字是否能读清，还要看局部、整张图和实际显示时间。对界面前景色与背景色有明确要求时，另按设计要求检查颜色。[W3C 对抗锯齿和文字颜色的说明](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)

　　在 Windows 仓库根目录准备好本机 MCP 选用的 Forge 构建和 ScriptCore。第一条命令只算已知灰度，第二条通过真实 MCP 服务启动三个临时试玩会话，覆盖手工冲突、旧局拒绝、重新开局、发布和撤销。为了复现同一字段冲突和版本不一致，日志里会出现两次预期的拒绝，脚本还会核对拒绝原因和最终文件。

```powershell
.\bin-int\redflag-mcp\Scripts\python.exe -X utf8 tests/check_playtest_hud_changes.py
.\bin-int\redflag-mcp\Scripts\python.exe -X utf8 tests/check_playtest_hud_visibility.py
```

## 首次运行的两个项目

　　在 Forge 的「窗口 → 创作审查」选择「首次运行 · 物理实验台与维修间」。在 MCP 中用 `get_creation_review("ai-onboard")` 可以核对相同的文件。第一行的两张实拍中，进度条始终挡在提示前。第二行的左图写着「E 打开阀门」，右图写着「阀门已打开」。两次位置、输入和开阀事件都记录在案。最后两张图来自主项目的物理实验台，可以对照[箱子中心的高度](../output/validation/ai-onboard/physics.json)看它落到台面上的过程。

![独立编译的 Forge 正在对照开阀前后的画面](../output/validation/ai-onboard/forge.png)

　　本次从 `codex/ai-native` 的 `6901eb56` 在本机另行克隆。十个子模块按提交号检出，PhysX 使用校验过的源码压缩包。重新生成工程并用 MCP 编译 Debug x64，两个项目共用同一个可执行文件，各自编译游戏脚本。首轮编译有 254 条警告，重新链接与增量编译有 8 条。两次参与编译的文件不同，不能据此判断警告已消除。[构建编号与复测数据](../output/validation/ai-onboard/checks.json)

　　第一次开阀后过了 1.526 秒才采完下一张图，超过了测试允许的半秒。检查交付分支的 [录制程序](../scripts/redflag_mcp/playtest_capture.py) 发现，测试要求每 0.25 秒截图，程序却始终按 1.5 秒等待。现在由 [开局函数](../scripts/redflag_mcp/playtest.py) 把间隔写入 `session.json` 的 `capture_interval_s`。录制程序用 [Python 的单调时钟](https://docs.python.org/3/library/time.html#time.monotonic) 计时，保存上一张图已经用去的时间会扣掉。等待下一张时，[Windows 的进程等待函数](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject) 也能在游戏退出时唤醒录制程序。

　　再试一次，开阀后 0.216 秒就有了完整图片，文字却仍然被盖着。对照实际加载的布局和 [GameHudView 的读取与绘制](../RedflagForge/src/UI/GameHudView.cpp)，才发现交付分支没有读取 `HideWhen`。修正后重新编译，最后一局开阀后 0.192 秒采完下一张图，提示区域的灰度变化从 0 到 52.69。这些秒数只说明图片和事件相隔多久。相同程序连续运行，按键落在两次截图之间的位置也会变化。

　　复测时，脚本先模拟作者把同一项改成 `help`，确认工具拒绝覆盖。作者随后改回原值，只添一行说明。撤销后布局的校验值和[带说明的原局](../output/validation/ai-onboard/baseline.json)相同。旧局没有这行说明，因此不能用作对照。[修改后实际加载的文件和操作回执](../output/validation/ai-onboard/session.json)

　　在仓库根目录用准备好的 MCP 环境运行以下命令。前两项检查项目路径与四份客户端配置，第三项验证打包解压后的程序能打开独立场景，最后一项通过真实游戏窗口走完三局。测试用固定按键复现故障，未评测模型自主探索的能力。

```powershell
$python = ".\bin-int\redflag-mcp\Scripts\python.exe"
& $python -X utf8 tests/check_runtime_files.py
& $python -X utf8 tests/check_mcp_launchers.py
& $python -X utf8 tests/check_client_connection.py --runtime
& $python -X utf8 tests/check_playtest_hud_visibility.py
```

## 检查资产修改

要查维修站玩家的碰撞尺寸，在 Forge 的层级选「玩家」，展开属性中的「3D 胶囊碰撞体」。将鼠标停在半径上可看它的单位、用途和允许范围。展开「取值记录」可看当初定为 0.35 米的依据。若改过半径，输入框显示新的尺寸，记录仍保留当时的决定。AI 可用 `inspect_scene_fields` 按实体编号 1101 查询同一份说明，拿到磁盘里保存的值，再为本次提案另写理由。预览不会写文件。[属性面板实拍与重开数据](../output/validation/forge-reflection/README.md)

切到「资产修改」。一份提案可以同时包含玩家的移动速度与提示字号，每行都会列出资产文件、字段位置、原值和新值。点「应用到项目文件」后重新打开相应资产即可检查效果。「撤销这次修改」逐项恢复原值。面板和命令行共用保存逻辑。比如作者在等待审查期间另改了门牌文字，应用与撤销都会保留这段文字。如果双方都改了字号，面板会展示冲突，原文件保留作者当前的值。[实际控件的验收回执](../output/validation/creation-review/controls.json)

　　如果面板提示“无法保存修改记录 change.json”，先看提案的状态。比如你刚把亮度从 18 调到 30，记录一直被占用，应用失败后亮度会恢复到 18，之前手写的标题仍在。关闭占用记录的程序，确认文件可以写入，再点一次「应用到项目文件」。如果有人在保存时又改了同一个文件，先按冲突提示核对原文。[保存与恢复测试](../tests/check_asset_edit_recovery.py)

![维修间的场景速度和界面字号在同一份修改里展示](../output/validation/creation-review/forge-asset-change.png)

维修间这份记录从两个文件各取了一项。操作员的速度由 0 恢复为每秒 2 米，界面字号由 12 调为 26 像素。点「撤销这次修改」后能回到造成问题的数值，再次应用即可重新试玩。

## 接手已有提案

　　上一个会话提议把维修间的提示字号从 26 调到 28，开发者还没点应用。换一个 Agent 接手时，先调用 `list_asset_changes()`。最近保存的修改排在前面，每页默认 10 条。根据意图和状态找到这笔修改，取出它的 `id`，用 `get_asset_change(change=编号)` 查看每一项的文件、字段、原值、新值和填写过的理由。

　　核对后，调用 `apply_asset_change(change=编号, version=刚查看的版本)`。保存成功后状态也会改变。想撤销时再看一次详情，把最新核对的 `version` 传给同一工具，并加上 `undo=True`。在 Forge 中直接点「应用到项目文件」或「撤销这次修改」，面板会带上这次看到的版本。

　　假如按下鼠标时显示 28，松开时提案已经换成了 42，面板会提醒你重新核对。此时文件仍是 26。先看清改成 42 的理由，再决定要不要保存。Agent 收到“修改记录已更新”时也要重新检查差异，不能只换一个版本号自动重试。

　　版本取自整份提案文件，连换行格式变了也会提示。作者另外改了场景里的门牌文字，只要提案没变、字号仍为 26，保存时就能保留门牌文字。旧客户端省略 `version` 时仍会检查要改的字段，无法发现同一编号下的提案已被替换。

　　在仓库根目录用安装了 MCP 依赖的 Python 运行 `python tests/check_asset_handoff.py` 可复测两个会话交接。Forge 中打开「窗口 → 创作审查 → 资产修改 · 提案的交接与复核」，可以逐项对照[按钮实测值](../output/validation/ai-iterate-handoff/buttons.json)。[排错记录](../output/pdf/Redflag-Asset-Handoff.pdf)

## 列表中的编号与名称

　　在维修站的行为树里，节点 4 叫「收集物资」。从节点 3 出发的连线把目的地记成了 4。想把标题换成「收集补给」，保留编号就能让原来的连线继续找到它。让 Agent 调用 `propose_asset_change` 时，下面这段填写在 `operations` 中。入口见 [server.py](../scripts/redflag_mcp/server.py)。

```json
[
  {
    "asset": "assets/ai/watt.tree.yaml",
    "field": ["Nodes", {"ID": 4}, "Name"],
    "before": "收集物资",
    "after": "收集补给"
  }
]
```

　　中间的 `{"ID": 4}` 选中一项，末尾的 `Name` 才是要改的内容。即使作者把这行移到列表末尾，工具仍能按 4 找到它。脚本里则常用 `Name` 选择变量，改的是 `Value`。同一个单词在两处的作用不同。

　　在「窗口 → 创作审查 → 资产修改」核对原值和新值，点击「应用到项目文件」。如果提案要改掉用来查找这一行的字段，工具会指出文件和字段名。普通字段修改也会保留场景的实体编号、脚本变量名、行为树节点编号和 NPC 动作的 Key。要整体更名并更新所有引用，需另行处理。自定义列表请用项目中唯一且稳定的字段选中一行，工具无法从文件推断所有外部引用。

　　旧版已经改出重复编号时，可以点「撤销这次修改」。工具会核对修改前后的原文，并用旧操作重算一次。若这份文件后来又被编辑过，工具会保留当前内容，提示核对 `captures/changes/<修改编号>/` 下对应的 `.before` 和 `.after`。比如有人又接了一条线，就先看清它应该连到哪个节点，再手工合并。普通改名和改字号仍可按字段撤销，其他地方的注释会留下。

　　在「创作记录」打开「资产修改 · 节点编号与撤销」可查[两份资产的按钮回执](../output/validation/ai-iterate-list-items/buttons.json)。在仓库根目录用项目的 Python 环境运行 `python tests/check_asset_list_items.py`，可在两个临时副本中通过 MCP 提案、用 Forge 的保存入口应用，再通过 MCP 撤销。运行 `python tests/check_asset_edit_recovery.py`，还可以检查旧版重号、作者调整列表顺序和多人同时修改的情况。[排错笔记](../output/pdf/Redflag-Asset-Undo.pdf)

## 从一笔修改找到前后两局

　　在 Forge 打开「窗口 → 创作审查 → 创作记录」，点「重新核对」，选择「恢复操作员行走速度并放大阀门提示」。这个案例来自独立的维修间项目。第一局按下 W 后，操作员在第 17 到 296 帧之间移动了 0 米。第二局把速度恢复到每秒 2 米，操作员走了 1.25 米，按 E 后游戏记下一次开阀事件。两局都使用 Windows Release 版、Vulkan 和 896 × 504 的内部画幅。外部 Agent 通过 MCP 发出操作，游戏写下逐帧结果。[修改前的评测](../output/validation/ai-valve-review/baseline.json) · [修改后的评测](../output/validation/ai-valve-review/session.json)

![Forge 实拍，操作员的速度、提示字号和两次试玩的位移](../output/validation/ai-valve-review/steps.png)

　　点「图片」能看到两局最后采集到的画面。蓝绿色的是操作员，橙色的是阀门。图上方的帧号表示采集画面所花的时间范围。想知道玩家什么时候按下按键，可以在原项目的「试玩回放」里按编号选这一局，回到对应帧。随仓库提供的案例包含评测和两张画面，完整回放保存在录制项目的 `captures/playtests`。

![Forge 实拍，维修间两次试玩结束前的画面](../output/validation/ai-valve-review/images.png)

　　让自己的 Agent 做同样的对照时，先用 `begin_playtest` 记录原局。通过 `propose_asset_change` 提出修改，记下修改编号，应用后重新开局。两局都结束后，把下面的示例编号替换成实际回执，作为 `publish_creation_review` 的参数。场景修改和界面调整可以放进同一笔提案。[MCP 入口](../scripts/redflag_mcp/server.py) · [核对两局记录的 collect 函数](../scripts/redflag_mcp/playtest_review.py)

```json
{
  "case": "room-walk-01",
  "description": {
    "playtest": {
      "change": "修改编号",
      "baseline": "原局编号",
      "session": "复测局编号",
      "profile": "valve.json"
    }
  }
}
```

　　发布时，工具把游戏读到的文件与应用修改时保留的两份原文逐一核对，再用同一份试玩配置重新评测。录制还没结束、两局填反或场景不符时，先检查编号。已有案例的内容有变化时，请给这次复测换一个名字。撤销资产后，已经发布的对照仍可打开。

　　第二次验证在维修站副本中进行。把玩家胶囊半径从 0.35 米改为 0.36 米，等开场加载结束再按 W。两局分别走了 3.17 米和 3.14 米，都通过了起步检查。这次只验证能否起步，门洞宽度和贴墙动作需要另外复测。撤销后，维修间和维修站本次修改过的三个文件都与各自原件逐字节一致。

　　如果玩家中途接管，评测仍计算整局路程，跨过接管时刻的那一步会显示「移动期间有人接管」。检查单步距离至少需要连续两帧的角色位置，检查最低亮度需要读到画面。缺少这些记录时，Forge 会列出问题。[试玩评测](../scripts/redflag_mcp/playtest_metrics.py) · [接管与缺少观测的回归](../tests/check_playtest_evidence.py)

## 单独修改一份资产

　　在「创作记录」选「放大阀门的操作提示」。场景没改，两次按 W 都走了 1.25 米，按 E 都打开了阀门。点「图片」放大左上角的“阀门已打开”，可以看到第二局的字变大了。这次只改了界面布局的字号，从 12 改到 26。字号按 1920 × 1080 的设计尺寸填写，缩小的截图中文字所占的像素数会更少。[同一位置的放大对照与排错过程](../output/pdf/Redflag-Playtest-Assets.pdf) · [Forge 图片页](../output/validation/ai-hud-loaded/images.png)

![Forge 显示界面文件、字号以及两局实际观察到的操作员](../output/validation/ai-hud-loaded/steps.png)

　　「两局加载的版本已核对」表示游戏成功读到了提案中的两份文件。比如 [GameHudView::Load](../RedflagForge/src/UI/GameHudView.cpp) 把解析布局时用的原文交给 [RecordPlaytestAsset](../Redflag/src/Redflag/Debug/PlaytestAsset.cpp)。即使作者马上又保存了一次，记录里仍是游戏刚才解析的内容。程序只保存项目内的路径和内容指纹。在「文字回执」里对照两局的 `loaded_assets`，能看到场景相同，布局不同。[原局](../output/validation/ai-hud-loaded/baseline.json) · [复测局](../output/validation/ai-hud-loaded/session.json)

　　再看「复查维修站的同伴移动速度」。这次在副本中把瓦力的 `Speed` 从每秒 2.8 米调到 2.9 米。两局加载的角色配置确实变了，行为树没变。结果栏写着“玩家（1101）”，因为这份试玩配置测的是玩家向前走的距离。瓦力是 1102，要判断他是否走得更快，还需让他沿同一条路移动，量他走过这段路的时间。两份测试改动都已撤销，文件与各自的原件逐字节一致。[维修站原局](../output/validation/ai-npc-loaded/baseline.json) · [维修站复测局](../output/validation/ai-npc-loaded/session.json)

　　目前场景、游戏界面布局、NPC 定义和行为树在加载成功后写入 `captures/playtests/<局编号>/loaded-assets.jsonl`。每个文件只要成功加载一次就能核对。记录中缺少提案里的文件、同一局先后读到它的不同版本，或游戏正常结束时少了最后一帧，都要先查清原因。旧版只记开局前的场景，仍可对照场景修改，其他文件会注明尚未核对。[检查过程](../scripts/redflag_mcp/playtest_review.py) · [回归测试](../tests/check_playtest_review.py)

　　实现中沿用了 Forge 校验审查文件时的 SHA-256 算法。C++ 端按 [Windows 的字节数组与长度约定](https://learn.microsoft.com/en-us/windows/win32/api/wincrypt/nf-wincrypt-crypthashcertificate2) 计算，Python 端用 [hashlib.file_digest](https://docs.python.org/3/library/hashlib.html#hashlib.file_digest) 读取二进制快照。两端保留原来的换行，避免把同一份 Windows 文件算成两个版本。

　　在仓库根目录运行 `scripts\redflag_mcp\build_npc_tool.cmd`，再运行 `python tests/check_loaded_assets.py`。测试用中文文件名和 Windows 换行写一份角色与行为树，核对这两份原件的指纹，并检查解析失败的文件没有被登记为成功加载。[原生加载测试](../tests/check_loaded_assets.py) · [MSVC C1128 的处理](https://learn.microsoft.com/en-us/cpp/error-messages/compiler-errors-1/fatal-error-c1128?view=msvc-170)

## 同一路段的前后速度

　　在「创作记录」选「调整角色定义后核对瓦力的蹲行速度」。玩家站着不动，镜头左边的瓦力正沿货箱往前走。修改角色文件里的 `Speed` 后，游戏确实读到了新值，瓦力经过这段路却仍用了约 1.12 秒。核对本次运行的维修站脚本，发现行为树的 `StationWattSupport.Tick` 会调用 `StationCompanion.Support`。角色蹲下时，脚本用 `CrouchSpeed` 计算这一步走多远。恢复 `Speed`，只改蹲行速度，才看到下面的变化。

![Forge 实拍，同一路段两次过线的帧号、距离和用时](../output/validation/ai-route-crouch/steps.png)

　　表中每行只改一个字段。维修站的两次试验共用原局，独立维修间另录两局。用 Windows Release 版通过 MCP 运行，Vulkan 内部画幅为 896 × 504。五局跑完后，两个副本中的改动都已撤销，三个文件与各自的原件逐字节相同。上传的案例保留了当时的运行证据，未包含本机工作区尚未发布的维修站玩法脚本。

| 场景和角色 | 修改的值（米/秒） | 游戏里测到的速度（米/秒） | 结果 |
| --- | --- | --- | --- |
| 维修站 · 瓦力 | [Speed 从 2.8 改到 2.9](../output/validation/ai-route-walk/session.json) | 1.50 → 1.50 | 仍高于目标 |
| 维修站 · 瓦力 | [CrouchSpeed 从 1.5 改到 1.0](../output/validation/ai-route-crouch/session.json) | 1.50 → 1.00 | 到达设备舱 |
| 维修间 · 操作员 | [WalkSpeed 从 2.0 改到 1.5](../output/validation/ai-route-operator/session.json) | 2.00 → 1.50 | 两局都开阀一次 |

　　换自己的场景时，在 `assets/playtests` 下选一份配置，保留原来的操作和检查项，在 `checks` 里加入下面的 `route`。顶层的 `actor` 仍是玩家，路段里的 `actor` 填要观察的角色。例子取自维修站，坐标用场景中的 X、Z，单位为米。完整配置保存在回执的 `rules` 中。[维修站](../output/validation/ai-route-crouch/baseline.json) · [独立维修间](../output/validation/ai-route-operator/baseline.json)

```json
{
  "route": {
    "actor": "1102",
    "start_xz": [-5.15, -1.3],
    "end_xz": [-4.66, -2.9],
    "half_width_m": 0.3,
    "max_step_m": 0.25,
    "speed_mps": 1.0,
    "tolerance_mps": 0.05
  }
}
```

　　起点和终点各有一条横穿道路的线。瓦力第一次往前越过起点时开始计时，过终点就结束。沿途把每一步在地面上的长度加起来，除以这段游戏时间，停下来等候也算在内。这里允许瓦力向两侧各偏 30 厘米，移动一帧超过 25 厘米就停下检查，避免把瞬间换位置当成走路。每秒 0.95 到 1.05 米算达到这次的目标。这三项是本例选的测试条件，换成跑步或另一条路时要按实际步幅、帧间隔和可用宽度重选。

　　让 Agent 调用 `evaluate_playtest`，把两次试玩编号分别填到 `baseline` 和 `session`，指定同一份 `profile`。在 `current.route` 里看平均速度 `speed_mps` 和相对原局的变化 `delta_mps`。途中缺帧、离开路段、有人接管或缺少游戏时钟时，先补测。缺少完整路段时，自动修订会停下，不会根据猜测继续改参数。

　　点「文字回执」可打开[原局坐标](../output/validation/ai-route-crouch/baseline.csv)和[复测坐标](../output/validation/ai-route-crouch/session.csv)。`game_seconds` 随场景更新，`seconds` 还包含等待画面的时间。[两帧之间的过线时刻](../output/pdf/Redflag-Playtest-Assets.pdf#page=2)给出了具体算法。在仓库根目录运行 `python tests/check_playtest_route.py`，可以从这三组坐标表重新计算结果。要复查谁接管过游戏、是否触发事件，仍需查看各局的完整记录。

　　[图片页](../output/validation/ai-route-crouch/images.png)只展示采集时间与测速路段重合的画面。维修间原局恰好没有拍到这一段，因此只保留坐标表和评测。维修站三局各有一次语音请求失败，结果里单独列出。测速成功不能说明语音可用。

　　脚本通过 `TextAssetRead` 异步读取文件时，[CoroutineBindings.cpp](../Redflag/src/Redflag/Scripting/CoroutineBindings.cpp) 等到协程取走文本才登记这份内容。打开失败、等待期间角色被删除，都不会产生成功记录。交给脚本后是否解析并采用某个值，仍要像这次一样检查实际行为。[协程测试](../tests/check_coroutines.py) · [运行回执](../output/validation/coroutines/check.json) · [路段算法](../scripts/redflag_mcp/playtest_route.py)

## 语音请求与播放

　　在「创作记录」选「瓦力的提示音有没有播完」。维修站开局时，瓦力会报出巡检机的距离。第一次，游戏事件中已经有了台词，语音请求却在第 85 帧失败。`forge.log` 里留下一条 `service_unavailable`。再次启动相同的 Release 程序，给测试副本接上临时本机语音服务，用 Windows 中文语音朗读这句提示。这次设备读到了有声采样，整句也播放完了。[原局](../output/validation/ai-speech-check/baseline.json) · [复测局](../output/validation/ai-speech-check/session.json)

![在 Forge 中核对语音服务不可用和恢复后的两次运行](../output/validation/ai-speech-check/steps.png)

　　想知道某个角色有没有出声，在试玩配置的 `checks` 下加入 `"speech": {"actor": "1102"}`，把编号换成自己要检查的角色。需要听完提示时加上 `"finish": true`。例如有人在第一句话播到一半时接管并停止播放，前一种检查能确认设备播过开头，后一种会报告没有播完。只在 `required_channels` 里写 `audio`，检查的仍是有没有录音文件。

　　运行 `evaluate_playtest` 后，先看 `speech_lines`。每条记录对应这个角色的一次请求，从提出请求到播放结束使用同一编号。没有请求、取消、失败、少了中间步骤，都会留下问题。要查其中一条，拿它的编号到 `speech` 找录音和设备进度。只有一份录音也可能整段都是静音。

　　在本次复测中，游戏送出的录音是每秒 16,000 个采样的单声道声音。采样从 0 开始编号。[播放器](../Redflag/src/Redflag/AI/SpeechPlayback.cpp)把振幅绝对值第一次大于 164 的位置记为声音的起点。这个值约为 16 位有符号采样最大振幅的 0.5%，是项目选来略过开头微弱底噪的数值。它无法辨别声音说了什么。第一个超过它的采样编号是 2,091。第 77 帧读到设备进度 2,356，已经越过这个位置。第 261 帧收到播放结束事件，样本总数与文件一致，录音长 74,480 ÷ 16,000 = 4.655 秒。

　　[Windows 的播放位置查询](https://learn.microsoft.com/en-us/windows/win32/api/mmeapi/nf-mmeapi-waveoutgetposition)可能返回采样数、字节数或毫秒，播放器按实际返回的单位换算。评测用 [Python 的 readframes](https://docs.python.org/3/library/wave.html#wave.Wave_read.readframes) 读取 WAV，核对文件有没有截短，再比对声音的起点与设备进度。游戏在更新时查询设备，第 77 帧是首次观察到声音的帧。这里没有测量从玩家发送消息到听见回答的延迟，也没有检查系统音量。

　　在仓库根目录运行 `python tests/check_playtest_speech.py`，可用短录音复查静音、截断、打断和请求混淆。随仓库提供的实机案例只保留采样位置、文件指纹与实际事件，原始 WAV 留在本机的试玩目录。[评测代码](../scripts/redflag_mcp/playtest_speech.py) · [播放事件的记录位置](../Redflag/src/Redflag/Debug/PlaytestAudio.cpp)

## 自动调参和复测

　　打开 **窗口 → 创作审查**，选「Watt-Station · 第 1 次 · 未通过检查」。瓦力要蹲着走到设备舱，目标是每秒 1 米。我特意让模型先把行走速度 `Speed` 从 2.8 改到 1，看看它能否发现这次调整无效。游戏确实读到了新文件，可瓦力走过同一段路时，速度仍是每秒 1.50 米。

　　工具把这次尝试存进 Forge，恢复原来的行走速度，把刚才的测量结果交给模型。打开「Watt-Station · 第 2 次 · 通过检查」，这次只改了蹲行速度 `CrouchSpeed`。瓦力用约 1.69 秒走过 1.69 米，平均每秒 1.00 米。两条记录左边都是最初那一局。这样就能单独看出每个字段的效果。

　　[第一次修改](../output/validation/ai-iterate-walk/creation.review.json) · [第二次的逐帧位置](../output/validation/ai-iterate-crouch/session.csv) · [Forge 实机窗口](../output/validation/ai-iterate-crouch/steps.png)

　　这次玩家站着等队友，所以在[试玩配置](../output/validation/ai-iterate-crouch/session.json)里把 `actions` 设成空对象，`finish_events` 填 `["watt_arrive"]`。工具等到游戏报告队友抵达才结束观察，最长等 90 秒。没等到事件、没有走完整段路或缺少要求的记录，就先补测。观察谁按键和测谁的速度可以分开填。玩家的编号是 1101，`checks.route.actor` 填瓦力的编号 1102。

　　要在自己的项目做这种对照，先用 `inspect_playtest_profile` 看 `editable` 开放了哪些字段。在同一级加上 `"one_field_at_a_time": true`，每次只试模型给出的第一个有变化的值。下一次会从候选项里去掉试过的字段。这个选项适合找出哪项设置起作用。要反复微调同一项，或一起调整场景和界面，沿用默认配置即可。

　　只想看建议时用 `revise_playtest`。允许写入项目并自动复测时用 `iterate_playtest`，`rounds` 限制每一局最多操作几次，`revisions` 限制最多尝试几种改法。把后者设为 0 就只试玩。自动修改会短暂写到磁盘，适合在工作副本上运行。如果工具在复测途中退出，下一轮允许修订的试玩会先检查未完成的修改。

　　每一局的实际画面和操作保存在 `captures/playtests/试玩编号/`。原局目录的 `iteration.json` 汇总整个过程。把 `reviews` 中的编号交给 `get_creation_review` 就能读到和 Forge 同一份对照。所有试过的修改都列在 `changes` 里，最后通过检查并保留下来的那笔才有 `kept_change`。要恢复原值，调用 `apply_asset_change`，把该编号填给 `change`，再把 `undo` 设为 `true`。这里的实测副本在验收后也这样撤销过，文件逐字节回到了开测前的内容。

　　有人接管游戏后，旧请求随即失效。有人改过待测试的文件，自动保存会停下。如果复测换了程序，或两局都读到的另一份资产也变了，`stopped` 会显示 `build_changed` 或 `asset_changed`。这时即便速度达标，也无法单独判断这笔修改的作用。撤销会保留作者在其他字段上的编辑。两人都改了同一项时，工具报告冲突，等作者核对当前值。

　　一次手工编辑只关心正在改的字段。做前后对照还要确认游戏当时读的是哪一版文件。[保存代码](../scripts/redflag_mcp/asset_changes.py)在写入前核对原值和文件摘要。这种做法参考了 [RFC 6902 第 4.6 节](https://www.rfc-editor.org/rfc/rfc6902#section-4.6) 的值检查和 [Git update-ref](https://git-scm.com/docs/git-update-ref#_description) 对旧版本的核对。只有游戏登记过的资产才能参与比较，记录中也不能推断某个新出现的文件改变了多少表现。

　　独立维修间用另一种方式验证。先在副本里把行走速度设为零，把操作提示缩到 12 像素。模型按指令同时恢复到每秒 2 米和 26 像素。角色走了 1.25 米，到了阀门前却又按了两次前进。到达和开阀之间过去了 33.08 秒，超过关卡设定的 30 秒。只从模型的近期事件里移除帧耗时，仍用了 33.04 秒。

　　现在由项目在 `checks.movement` 的对应移动项里写明 `until_event`。如果上一步触发了这个角色的到达事件，下一步就暂时略过刚完成的移动。模型仍可选择开阀或离开。三次复测从到达到开阀分别用了 10.80、10.85 和 10.57 秒。这个时间包含等待模型回答的时间，不能拿来估算帧率或一般性的推理提速。[事件时间、按键与候选操作](../output/validation/ai-iterate-valve/trace.json) · [游戏操作](../scripts/redflag_mcp/playtest_agent.py) · [修订与撤销](../scripts/redflag_mcp/playtest_workflow.py)

　　以上实测通过本机 MCP 在两个工作副本运行，使用 Vulkan Release 和 Qwen3-VL-2B-Instruct。维修站只验收轨迹、画面记录、事件和帧耗时，未接通语音服务。仓库保留选帧、评测和精简操作记录。运行 `tests/check_iteration_recovery.py` 可在临时目录测试冲突、接管和撤销，模型与游戏由测试替代。要重新玩维修间，在仓库根目录启动本机模型网关，准备好 Forge 和 ScriptCore，再用项目的 Python 环境运行 `python tests/check_playtest_iteration.py --exe bin/Release-windows-x86_64/RedflagForge/RedflagForge.exe`。

## 复测证据与撤销

　　在「窗口 → 创作审查」打开「Valve · 复测证据与撤销」。先对照两张图里操作员和阀门的距离。原局的行走速度是零，按了三次前进都没动。模型把走速改为每秒 2 米，把操作提示的字号从 12 调到 26。重新开局后，操作员走了 1.25 米，游戏在第 533 帧记录到开阀。右图是开阀后的第 656 帧。

　　我们在另一份维修间副本里重复了这两局。操作员也打开了阀门，但测试脚本在工具确认修改前，用原局截图换掉了复测截图。旧版只读评测结果，碰到这种情况仍会保留修改。现在会提示「证据已变动：session.jpg」，走速和字号都恢复为试改前的值。两组实机记录和维修站存档的核对结果见[验证记录](../output/validation/ai-iterate-evidence/verification.json)和[排错笔记](../output/pdf/Redflag-Playtest-Evidence.pdf)。

　　看到这类提示，先在资产修改记录里核对当前值，再用原来的目标重测。若作者同时改了同一个字段，工具会报告冲突，留给作者处理。写在其他位置的注释会保留。这项检查到确认试改为止。确认后再整理文件，不会触发自动撤销。

　　从仓库根目录用项目的 Python 环境运行 `python tests/check_iteration_recovery.py`，可以在临时走廊场景里重现替换评测结果、截图、轨迹和整份案例的情况。这组测试用脚本代替模型与游戏。要核对 MCP 读取的操作记录，再运行 `python tests/check_playtest_choices.py`。其中一项会在读完清单后把按键从 W 换成 S，工具应拒绝返回这条记录。

## 试玩中断后的恢复

　　在「窗口 → 创作审查 → 资产修改」里，橙色的“复测未确认”表示文件已经写了新值，工具还没确认效果。原来的试玩可能仍在运行。只要它还持有项目的试玩锁，另一个客户端就不能替它恢复或开始新一轮自动调参。

　　若工具已经退出，可以点「撤销这次试改」。也可以直接发起下一轮自动调参，让工具在开局前恢复。打开项目、查看记录和查询 MCP 能力都不会撤销。只试玩时若还有待处理的修改，工具会先提示核对。运行中的游戏若已经读过试用值，需要重新开局才能确认恢复后的效果。

　　[中断后的维修站](../output/validation/ai-trial-recovery/station-pending.png) · [同时改了场景与界面的维修间](../output/validation/ai-trial-recovery/valve-pending.png) · [复测通过后的按钮](../output/validation/ai-trial-recovery/station-verified.png)

　　复测通过后，点「查看两局对照」会打开这笔修改对应的创作记录。即使同一场景里有两份同名案例，也按编号打开。想改回旧值，仍可回到「资产修改」点「撤销这次修改」。

　　外部 Agent 先看 `get_capabilities` 返回的 `playtest.pending_trials`。每一项写明修改编号 `change`、原局编号 `baseline` 和涉及的文件 `assets`。按需调用 `apply_asset_change` 并设置 `undo=true`，或让 `iterate_playtest` 在允许修订时先恢复。返回的 `recovered_changes` 只列出这一轮开始前实际撤销的修改。正在运行的工具会持有锁，不能仅凭一条待确认记录判断它已退出。

　　[保存代码](../scripts/redflag_mcp/asset_changes.py)把原局编号随修改一起记进 `change.json` 的 `trial`。人工撤销会清掉这项标记。即使作者接着重新应用了同一个值，先前的任务也不能把它撤掉。确认成功时，工具用 `verified_by` 记下复测案例，替换原局标记。手工改了同一字段时，恢复会停在冲突处，保留现场。旧版没有标记的修改不会被推断成未完成的试改。

　　测试时，我们让负责调参的进程在游戏读入新值后直接退出。重新连接 MCP 后，只试玩没有改动文件。新一轮自动调参先恢复旧值，两份项目都保留了工具退出后新加的备注。最后再撤销测试中通过的修改，文件与原文加上备注逐字节相同。可以在[维修站记录](../output/validation/ai-trial-recovery/station.json)和[维修间记录](../output/validation/ai-trial-recovery/valve.json)核对退出码、文件摘要和各局结果。排错过程见[试玩中的资产版本，第 3 页](../output/pdf/Redflag-Playtest-Assets.pdf#page=3)。

　　在仓库根目录运行 `python tests/check_iteration_interrupt.py`，可在临时项目复查进程中断、并发、冲突和撤销后重做。这个测试用模拟帧和固定的模型回答，在真正持锁的子进程用 [Python 的 os._exit](https://docs.python.org/3/library/os.html#os._exit) 跳过退出清理。编译 Debug 版 Forge 后，再运行 `python tests/check_review_controls.py` 操作实际 ImGui 按钮并读取面板文字。[按钮测试回执](../output/validation/creation-review/controls.json)

　　判断一笔修改是否还需要恢复时，我们参考了 [SQLite 文件锁文档第 4.1 节](https://www.sqlite.org/lockingv3.html#dealing_with_hot_journals) 的检查顺序。项目沿用已有文件锁与修改记录。Windows 在进程退出后释放锁可能需要一点时间，参见 [Microsoft 的 LockFile 说明](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-lockfile#remarks)。这次只验证了进程中断，没有模拟机器断电。

## 把自己的工具输出交给 Forge

在外部游戏项目中，把图片、测试日志或 JSON 放进 `output/validation/案例名/`。Redflag 仓库自带的 Forge 项目沿用仓库根目录的 `output/validation/`。先跑自己的测试，留下原始文件，再写一份短说明。下面假设该目录里已有 `before.png`、`after.png` 和 `result.json`，其中的名称均可更换。

```json
{
  "title": "维修门的开启范围",
  "intent": "核对把手旁的提示和物理交互是否同时生效。",
  "systems": [
    {"name": "界面", "change": "靠近把手时出现交互提示。"},
    {"name": "场景交互", "change": "按 E 时重新检查角色和门的距离。"}
  ],
  "steps": [
    {"action": "分别在把手旁和栏杆外按 E。", "expect": "在把手旁门会打开，隔着栏杆时门保持关闭。"}
  ],
  "evidence": [
    {"label": "靠近把手", "file": "before.png"},
    {"label": "成功开门", "file": "after.png"},
    {"label": "两次按键的反馈", "file": "result.json"}
  ]
}
```

这份说明是格式示例。将它另存为 `door.json` 后，在引擎仓库根目录使用安装了 Pillow 的 Python 运行下列命令。外部项目可在子命令前加 `--project D:/Games/MyGame`，也可以设置 `REDFLAG_PROJECT`。

```powershell
python scripts/redflag_mcp/creation_reviews.py publish door door.json
python scripts/redflag_mcp/creation_reviews.py list
python scripts/redflag_mcp/creation_reviews.py check door
python scripts/redflag_mcp/creation_reviews.py open door --page images
```

发布时，工具会打开图片、读取文字，并为每份证据计算 SHA-256 文件指纹。所有证据都能读取后才保存 `creation.review.json`。打开 Forge 并点“重新核对”，新案例就会出现。测试重跑后，即使图片仍叫原来的名字，只要内容改变，面板也会指出哪个文件需要重新核对。确认新图确实代表本次改动后，再发布这份说明。

使用项目的 MCP 时，工具可以调用 `publish_creation_review`、`list_creation_reviews` 和 `get_creation_review`。例如可以告诉 Agent：“运行两次关卡，把原始截图和选择回执放在同一个验证目录，写清机位与复测条件，再发布成一份创作审查。”打开记录、查看步骤都是只读操作；复测命令由开发者或获得授权的工具执行。


复查一份试玩时，也可让工具直接指向某一帧。将下例的大写名称换成实际会话文件夹名、帧号和项目路径，从引擎仓库根目录运行。要只看本局时，省去最后两项即可。

```powershell
python scripts/redflag_mcp/creation_reviews.py --project D:/Games/MyGame open CURRENT --page playtest --frame 85 --baseline BEFORE --base-frame 79
```

## 源码、测试与开发记录

在 Vulkan 版 Forge 里打开「窗口 → 开发资料」，在 OpenGL 版里打开「View → 开发资料」。想查一个接口时，先在「源码与测试」输入名称，例如 `CreateMesh`。同名接口可能在设备接口、OpenGL 后端、Vulkan 后端各有一处。看清类名和文件后点一项，窗口会列出签名、可能的调用位置、测试及其运行入口。点具体的源码位置，可以读到那几行原文。如果声明在生成 API 手册之后又改过，窗口会告诉你索引需要更新。[源码窗口](../RedflagForge/src/UI/DevContextPanel.cpp) · [查询实现](../scripts/context_index.py)

![在 Forge 查看创建网格的定义、实现和测试](../output/validation/forge-context/source.png)

复核一项开发任务时，从上方下拉框选择它。勾选「把这次查询记入选中的任务」后，接下来的搜索和点开的源码都会留下记录。切到「任务记录」，可以检查开始时提到的文件、实际运行的测试、已有意见和证据目录。比如同事写下“网格创建更快了”，但记录里仅有功能测试，你可以在输入框补充“这次只核对调用和测试，尚未测量 GPU 耗时”，再点「记下更正」。原来的测试仍可查到，下一位使用命令行或 MCP 的开发者也会读到这条意见。[共用的任务记录](../scripts/context_review.py) · [窗口输入与 CLI 回读验证](../tests/check_forge_context.py)

![旧测试仍为通过，这次检查发现网格末尾缺两个索引](../output/validation/forge-context/record.png)

这里用一份很小的网格数据演示两种容易混淆的状态。第一次测试读到 300 个顶点索引，每三个组成一个三角形，正好画 100 个。随后把索引数改成了 331，再次运行时，最后一个三角形只有一个索引。第一条记录仍显示当时的「测试通过」，右边的「源码已变化，需复测」提醒你它验证的是旧文件。第二条写着「测试失败」，右边的「对应当前源码」说明这次失败仍可复现。

点第二条的「原始测试输出」，翻到下一页可以看到最后一个三角形和失败原因。「测试时的改动」打开那次运行前保存的完整差异，其中以 `+` 开头的行是新增的索引。如果在测试之后又编辑了源文件，点「查看当前完整改动」可以读到从任务开始到现在的变化。阅读窗口可以复制完整路径，也可以在资源管理器里直接定位文件。[原始测试输出](../output/validation/forge-context/indices-output.txt) · [测试时保存的差异](../output/validation/forge-context/indices.diff) · [Forge 中的差异](../output/validation/forge-context/diff.png)

查具体一行时，在「源码与测试」输入仓库路径和行号，例如 `tests/SceneRenderTests.cpp:45`，点击「打开源码原文」就能向前或向后翻页。在「任务记录」点击引用下的「当时的查询记录」，能读到当时返回的内容。点击「打开证据目录」可查看该任务的全部测试、引用和更正。把项目搬到另一个目录后，在面板上点「切换项目」，输入含有 `captures` 的项目目录并重新选择任务，日志和测试时保存的差异就从新位置读取。源码位置按引擎检出目录解析。
