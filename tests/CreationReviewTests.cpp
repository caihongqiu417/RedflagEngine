#include "rfpch.h"
#include "../RedflagForge/src/UI/AssetChangeReview.h"
#include "../RedflagForge/src/UI/CreationReviewPanel.h"
#include "../RedflagForge/src/UI/PlaytestReview.h"
#include "Platform/Vulkan/VulkanContext.h"
#include "Platform/Vulkan/VulkanDraw.h"
#include "Redflag/Core/Application.h"
#include "Redflag/Debug/PlaytestSession.h"
#include "Redflag/Renderer/RendererAPI.h"
#include "Redflag/Scene/Entity.h"
#include "imgui_internal.h"
#include <thread>

using namespace Redflag;
namespace fs = std::filesystem;

static YAML::Node Read(const fs::path& file)
{
    std::ifstream input(file);
    return YAML::Load(input);
}

static void Require(bool passed, const char* condition)
{
    if (!passed) throw std::runtime_error(condition);
    std::cout << "PASS " << condition << '\n';
}

static void CheckReviewLinks(const fs::path& project, const char* change, VulkanContext& context, VulkanDraw& device)
{
    // 读取实际绘制的文字，避免只看标签是否选中就认定跳到了对应的复测。
    auto draw = [&](CreationReviewPanel& panel, const char* log = nullptr) {
        ImGui::NewFrame();
        if (log) ImGui::LogToFile(-1, (project / log).u8string().c_str());
        panel.Draw(context, device);
        ImGui::Render();
        if (!log) return std::string{};
        std::ifstream input(project / log);
        return std::string(std::istreambuf_iterator<char>(input), {});
    };

    _putenv_s("REDFLAG_REVIEW", change);
    _putenv_s("REDFLAG_REVIEW_PAGE", "change");
    CreationReviewPanel panel;
    for (int i = 0; i < 5; ++i) draw(panel);
    Require(draw(panel, "change.log").find("查看两局对照") != std::string::npos, "show a link on the verified change");

    ImGuiWindow* window = ImGui::FindWindowByName("创作审查");
    const ImGuiID tab = ImHashStr("资产修改", 0, window->GetID("审查方式"));
    ImGui::ActivateItem(ImHashStr("查看两局对照", 0, tab));
    for (int i = 0; i < 6; ++i) draw(panel);
    const std::string text = draw(panel, "review.log");
    Require(text.find("用时 4 秒") != std::string::npos && text.find("用时 8 秒") == std::string::npos,
            "open the matching review even when another case has the same title");

    // 三份同名记录中，只有 walk 的原局和已发布的图片都能对上。
    const ImGuiID records = ImHashStr("创作记录", 0, window->GetID("审查方式"));
    const ImGuiID content = ImHashStr("审查内容", 0, records);
    const ImGuiID choices = ImHashStr("操作对照", 0, content);
    _putenv_s("REDFLAG_REVIEW_PAGE", "choices");
    for (const std::string name : {"walk", "offline", "stale"})
    {
        _putenv_s("REDFLAG_REVIEW", name.c_str());
        CreationReviewPanel review;
        for (int i = 0; i < 5; ++i) draw(review);
        const std::string buttons = draw(review, (name + "-link.log").c_str());
        Require(buttons.find("回到原局") != std::string::npos, "show the original session link in the choice tab");
        if (name == "walk")
            Require(buttons.find("输入编号 7    等回答 3.25 秒 · 重选 1 次") != std::string::npos,
                    "show the final request duration and the number of discarded answers");
        else if (name == "offline")
            Require(buttons.find("等回答 0.85 秒") != std::string::npos && buttons.find("重选") == std::string::npos,
                    "omit the retry count when the first answer was used");
        else
            Require(buttons.find("等回答") == std::string::npos && buttons.find("重选") == std::string::npos,
                    "do not infer wait time from older frame records");

        if (name == "stale")
            Require(buttons.find("随请求发送") == std::string::npos, "leave older choices without feedback references");
        else
        {
            Require(buttons.find("随请求发送  批注 1（第 1 帧，对象 101）") != std::string::npos &&
                        buttons.find("只留在原局的批注") == std::string::npos && buttons.find("后补的批注") == std::string::npos,
                    "show the sent frame and actor without the private note text");
            if (name == "offline")
                Require(buttons.find("批注 2（第 1 帧，整帧）") != std::string::npos && buttons.find("批注 3") == std::string::npos,
                        "show the sent whole-frame note without later feedback");
            else
                Require(buttons.find("批注 2") == std::string::npos, "exclude feedback added after this input");
        }

        ImGui::ActivateItem(ImHashStr("回到原局", 0, choices));
        for (int i = 0; i < 6; ++i) draw(review);
        const std::string result = draw(review, (name + ".log").c_str());
        if (name == "stale")
        {
            Require(result.find("原局的截图") != std::string::npos && result.find("画面来自第") == std::string::npos &&
                        result.find("检查主相机") == std::string::npos && result.find("查看门口的脚步 walk") == std::string::npos,
                    "report the replaced screenshot without showing a different image");
        }
        else if (name == "offline")
        {
            Require(result.find("找不到对应的原局") != std::string::npos && result.find("回到原局") != std::string::npos &&
                        result.find("检查主相机") == std::string::npos && result.find("查看门口的脚步") == std::string::npos,
                    "stay in the choice tab when the matching playtest has been moved");
        }
        else
        {
            const size_t left = result.find("画面来自第 1 帧");
            const size_t right = result.find("画面来自第 5 帧");
            Require(result.find("查看门口的脚步 walk") != std::string::npos && result.find("对照第 1 帧") != std::string::npos &&
                        result.find("第 5 帧    0.50 秒") != std::string::npos && left < right && right != std::string::npos,
                    "compare the model image at frame 1 with the result at frame 5 in the same playtest");
        }
        context.WaitIdle();
    }
}

int main(int argc, char** argv)
try
{
    if (argc != 5 && argc != 7) throw std::runtime_error("Expected --review-panel PROJECT CHANGE SESSION [TRIAL VERIFIED]");
    const fs::path project = fs::absolute(fs::u8path(argv[2]));
    const std::string change = argv[3], session = argv[4];
    const fs::path folder = project / "captures/playtests" / session;
    _wputenv_s(L"REDFLAG_PROJECT", project.c_str());
    _wputenv_s(L"REDFLAG_PLAYTEST", folder.c_str());

    Log::Init();
    RendererAPI::SetAPI(RendererAPI::API::Vulkan);
    Application app("Forge review controls", false);
    auto& context = static_cast<VulkanContext&>(app.GetWindow().GetGraphicsContext());
    VulkanDraw device(context);
    AssetChangeReview changes;
    changes.Select(change);
    PlaytestReview replay;
    replay.Select(session);
    auto game = PlaytestSession::Open(project / "assets/scenes/room.redflag");
    Require(game != nullptr, "open local playtest");
    Scene scene;
    Entity camera = scene.CreateEntityWithUUID(101, "主相机");
    camera.AddComponent<CameraComponent>();
    game->BeginFrame(.016);
    game->RecordScene(scene);

    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.DisplaySize = {1600, 1200};
    io.DeltaTime = .1f;
    bool inPlay = false;
    auto frame = [&](const char* log = nullptr) {
        ImGui::NewFrame();
        if (log) ImGui::LogToFile(-1, (project / log).u8string().c_str());
        ImGui::SetNextWindowPos({0, 0});
        ImGui::SetNextWindowSize(io.DisplaySize);
        ImGui::Begin("审查验收");
        if (inPlay)
            replay.Draw(context, device);
        else
            changes.Draw();
        ImGui::End();
        ImGui::Render();
    };
    auto wait = [&](const auto& check, const char* log = nullptr) {
        for (int i = 0; i < 300; ++i)
        {
            frame(log);
            if (check()) return true;
            std::this_thread::sleep_for(std::chrono::milliseconds(12));
        }

        // 临时项目退出后会被清理。超时时把面板上的保存结果留在测试日志里。
        frame("review-timeout.log");
        std::ifstream panel(project / "review-timeout.log");
        std::cerr << panel.rdbuf() << '\n';
        return false;
    };
    frame();
    frame();
    ImGuiWindow* window = ImGui::FindWindowByName("审查验收");
    auto click = [&](const char* name) {
        ImGui::ActivateItem(window->GetID(name));
        frame();
    };
    const fs::path file = project / "assets/presentation.yaml";
    const fs::path record = project / "captures/changes" / change / "change.json";

    // 人改说明文字，工具改亮度。应用和撤销都从当前磁盘内容开始。
    click("应用到项目文件");
    Require(wait([&] { return Read(record)["state"].Scalar() == "applied"; }), "real Apply button completes");
    Require(Read(file)["Brightness"].as<int>() == 30 && Read(file)["Caption"].Scalar() == "人工修改",
            "apply preserves the author's other field");
    // Python 已写文件时，按钮可能仍在等子进程退出。等界面恢复后再撤销。
    Require(wait([&] {
                if (Read(record)["state"].Scalar() == "undone") return true;
                ImGui::ActivateItem(window->GetID("撤销这次修改"));
                return false;
            }),
            "real Undo button completes");
    Require(Read(file)["Brightness"].as<int>() == 18 && Read(file)["Caption"].Scalar() == "人工修改",
            "undo restores only Brightness");
    for (int i = 0; i < 20; ++i)
    {
        frame();
        std::this_thread::sleep_for(std::chrono::milliseconds(12));
    }
    {
        std::ofstream output(file);
        output << "Brightness: 21\nCaption: 人工修改\n";
    }
    click("应用到项目文件");
    for (int i = 0; i < 90; ++i)
    {
        frame();
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    Require(Read(record)["state"].Scalar() == "undone" && Read(file)["Brightness"].as<int>() == 21,
            "conflicting same field is preserved");

    // 未确认的试改和已应用的修改显示不同的按钮，撤销都要保留作者的备注。
    if (argc == 7)
    {
        const fs::path trial = project / "captures/changes" / argv[5] / "change.json";
        changes.Select(argv[5]);
        Require(wait([&] {
                    if (Read(trial)["state"].Scalar() == "undone") return true;
                    ImGui::ActivateItem(window->GetID("撤销这次试改"));
                    return false;
                }),
                "undo unconfirmed changes from the Forge panel");
        const YAML::Node speed = Read(project / "assets/speed.yaml");
        Require(speed["Walk"].as<int>() == 1 && speed["Caption"].Scalar() == "作者备注",
                "trial rollback keeps the manual note");
    }

    inPlay = true;
    frame();
    frame();
    click("接管操作");
    Require(Read(folder / "handoff.json")["owner"].Scalar() == "human", "human takes over in the panel");
    frame();
    click("交给 AI");
    Require(Read(folder / "handoff.json")["owner"].Scalar() == "agent", "panel hands control back to the agent");

    // 通过实际输入控件给已选中的实体写一条批注。
    click("批注对象");
    frame();
    ImGuiWindow* popup = ImGui::FindWindowByName("##Combo_00");
    Require(popup && popup->Active, "actor selector opened");
    ImGui::ActivateItem(popup->GetID("主相机  101"));
    frame();
    const ImGuiID comment = window->GetID("##试玩意见");
    ImGui::ActivateItem(comment);
    GImGui->NavNextActivateFlags = ImGuiActivateFlags_PreferInput;
    frame();
    Require(ImGui::GetActiveID() == comment, "comment text box receives keyboard input");
    io.AddInputCharactersUTF8("画面中主相机保持原位。");
    frame();
    click("保存到这一帧");
    Require(wait([&] { return fs::exists(folder / "feedback.jsonl"); }), "panel writes frame feedback");
    const auto note = Read(folder / "feedback.jsonl");
    Require(note["id"].as<int>() == 1 && note["seq"].as<int>() == 1 && note["entity"].Scalar() == "101" &&
                note["text"].Scalar() == "画面中主相机保持原位。",
            "feedback retains its id, selected frame, actor and text");
    Require(wait([&] {
                std::ifstream input(project / "feedback.log");
                const std::string text{std::istreambuf_iterator<char>(input), {}};
                return text.find("已保存批注 1。") != std::string::npos &&
                       text.find("批注 1（对象 101）  画面中主相机保持原位。") != std::string::npos;
            }, "feedback.log"),
            "show the assigned note id without waiting for a handoff receipt");

    // 同一段 2.16 秒的台词在维修站中途被打断。检查设备只读到当时记录的那一部分。
    const fs::path recording = "../output/validation/playtest-audio/station/speech-7-1102-4.wav";
    std::ifstream wav(recording,std::ios::binary);
    Require(bool(wav),"open original interrupted station recording");
    int64_t heard = -1;
    SpeechPlayback speaker;
    speaker.PlayRecording({std::istreambuf_iterator<char>(wav),{}},14700,[&](const SpeechPlayback::Event& event) {
        if (std::string(event.Name)=="finished") heard=event.DeviceSamples;
    });
    Require(wait([&]{ speaker.Update(); return !speaker.Playing(); }) && heard==14700,"replay ends after the recorded 14700 device samples");
    if (argc == 7) CheckReviewLinks(project, argv[6], context, device);
    context.WaitIdle();
    return 0;
}
catch (const std::exception& error)
{
    std::cerr << error.what() << '\n';
    return 1;
}
