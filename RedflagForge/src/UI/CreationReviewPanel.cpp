#include "rfpch.h"
#include "CreationReviewPanel.h"
#include "Platform/Vulkan/VulkanContext.h"
#include "Platform/Vulkan/VulkanDraw.h"
#include "Redflag/Utils/FileSystem.h"
#include <iomanip>

namespace Redflag
{
    namespace fs = std::filesystem;

    static fs::path ValidationDirectory()
    {
        const char* configured = std::getenv("REDFLAG_PROJECT");
        const fs::path project = configured && *configured ? fs::absolute(fs::u8path(configured)) : fs::current_path();
        if (project.filename() == "RedflagForge" && fs::exists(project.parent_path() / "premake5.lua"))
            return project.parent_path() / "output/validation";
        return project / "output/validation";
    }

    static YAML::Node ReadRecord(const fs::path& file)
    {
        std::ifstream input(file);
        if (!input) throw std::runtime_error("无法打开审查记录");
        return YAML::Load(input);
    }

    // ---- 发现记录与核对原文件 ----

    void CreationReviewPanel::List()
    {
        m_Cases.clear();
        std::error_code error;
        for (const auto& entry : fs::directory_iterator(ValidationDirectory(), error))
        {
            const fs::path file = entry.path() / "creation.review.json";
            if (!fs::is_regular_file(file)) continue;
            std::string title = entry.path().filename().u8string();
            try
            {
                title = ReadRecord(file)["title"].as<std::string>();
            }
            catch (const std::exception&)
            { /* 保留条目，选中后可见具体错误。 */
            }
            m_Cases.emplace_back(file, title);
        }
        std::sort(m_Cases.begin(), m_Cases.end());
        if (std::none_of(m_Cases.begin(), m_Cases.end(), [&](const auto& item) { return item.first == m_Selected; }))
            m_Selected = m_Cases.empty() ? fs::path{} : m_Cases.front().first;
    }

    void CreationReviewPanel::Load(VulkanContext& context)
    {
        if (!m_Files.empty()) context.WaitIdle();
        m_Files.clear();
        m_Choices.clear();
        m_Choice = 0;
        m_ChoiceMessage.clear();
        m_Record.reset();
        m_Error.clear();
        m_Zoom = -1;
        m_Receipt = -1;
        if (m_Selected.empty()) return;

        try
        {
            YAML::Node record = ReadRecord(m_Selected);
            if (record["version"].as<int>() != 1 || !record["systems"].IsSequence() || !record["steps"].IsSequence() ||
                !record["evidence"].IsSequence())
                throw std::runtime_error("记录缺少改动、复测步骤或证据，或版本无法读取");
            record["title"].as<std::string>();
            record["intent"].as<std::string>();
            for (const auto& row : record["systems"])
            {
                row["name"].as<std::string>();
                row["change"].as<std::string>();
            }
            for (const auto& row : record["steps"])
            {
                row["action"].as<std::string>();
                row["expect"].as<std::string>();
            }
            const fs::path folder = fs::canonical(m_Selected.parent_path());
            for (const auto& row : record["evidence"])
            {
                Evidence data;
                data.Label = row["label"].as<std::string>();
                data.File = row["file"].as<std::string>();
                try
                {
                    const fs::path local = fs::u8path(data.File);
                    const fs::path file = fs::weakly_canonical(folder / local);
                    const fs::path within = file.lexically_relative(folder);
                    if (local.has_root_path() || within.empty() || *within.begin() == "..")
                        throw std::runtime_error("文件不在本案例目录中");
                    std::string ext = file.extension().string();
                    std::transform(ext.begin(), ext.end(), ext.begin(),
                                   [](unsigned char c) { return char(std::tolower(c)); });
                    data.Image = ext == ".png" || ext == ".jpg" || ext == ".jpeg";
                    if (!data.Image && ext != ".txt" && ext != ".json" && ext != ".csv" && ext != ".tsv" && ext != ".md")
                        throw std::runtime_error("只支持图片和文字回执");

                    std::ifstream input(file, std::ios::binary);
                    if (!input) throw std::runtime_error("找不到证据文件");
                    std::vector<uint8_t> bytes{std::istreambuf_iterator<char>(input), {}};
                    data.Hash = row["sha256"].as<std::string>();
                    if (FileSystem::Sha256(bytes.data(), bytes.size()) != data.Hash)
                        throw std::runtime_error("文件已变动，请核对并重新发布记录");
                    if (data.Image)
                        data.Encoded = std::move(bytes);
                    else
                        data.Text.assign(bytes.begin(), bytes.end());
                }
                catch (const std::exception& error)
                {
                    data.Error = error.what();
                }
                if (m_Receipt < 0 && !data.Image) m_Receipt = int(m_Files.size());
                m_Files.push_back(std::move(data));
            }
            for (const Evidence& file : m_Files)
                if (file.File == "choices.json" && file.Error.empty())
                    LoadChoices(YAML::Load(file.Text));
            m_Record.reset(record);
        }
        catch (const std::exception& error)
        {
            m_Error = error.what();
        }
    }

    // ---- 模型选了什么，游戏怎样回应 ----

    void CreationReviewPanel::LoadChoices(const YAML::Node& record)
    {
        m_Session = record["session"].as<std::string>();
        m_SceneHash = record["scene_sha256"].as<std::string>();

        // 图片只从清单里取，沿用打开案例时核对过的文件。
        auto image = [&](const YAML::Node& shot) {
            if (!shot) return -1;
            const std::string name = shot["file"].as<std::string>();
            for (int i = 0; i < (int)m_Files.size(); ++i)
                if (m_Files[i].Image && m_Files[i].File == name) return i;
            throw std::runtime_error("操作对照中的图片不在证据清单里");
        };

        for (const auto& row : record["choices"])
        {
            Choice choice;
            std::ostringstream title;
            title << "第 " << m_Choices.size() + 1 << " 步   " << row["choice"].Scalar() << " (" << row["key"].Scalar()
                  << ")   输入编号 " << row["input"].Scalar();


            // 只计最后一次请求从排队到收到回答的时间。先前丢弃的回答另计次数。
            if (row["wait_ms"])
            {
                const uint64_t ms = row["wait_ms"].as<uint64_t>();
                title << "    等回答 ";
                // 不足 0.01 秒时保留毫秒，避免四舍五入后显示为 0.00 秒。
                if (ms < 10)
                    title << ms << " 毫秒";
                else
                    title << std::fixed << std::setprecision(2) << ms / 1000.0 << " 秒";

                const uint64_t retries = row["retries"].as<uint64_t>(0);
                if (retries) title << " · 重选 " << retries << " 次";
            }
            choice.Title = title.str();

            choice.Request = "第 " + row["state_seq"].as<std::string>() + " 帧的角色状态    可选操作";
            for (const auto& name : row["allowed"]) choice.Request += "  " + name.as<std::string>();

            // 只列这一步随请求发送的批注。正文留在原局，后来补写的意见也不会混进来。
            const YAML::Node notes = row["feedback"];
            if (notes && notes.size())
            {
                choice.Request += "\n随请求发送";
                for (const auto& note : notes)
                {
                    const std::string entity = note["entity"].as<std::string>();
                    choice.Request += "  批注 " + note["id"].Scalar() + "（第 " + note["seq"].Scalar() + " 帧，" +
                                      (entity.empty() ? "整帧" : "对象 " + entity) + "）";
                }
            }

            std::ostringstream out;
            out << "第 " << row["press"].Scalar() << " 帧按下，第 " << row["release"].Scalar() << " 帧松开。";
            const double distance = row["peak_m"].as<double>();
            if (distance > 0)
                out << "按住期间最远走出 " << std::setprecision(3) << distance << " 米。";
            else
                out << "角色位置未变。";
            if (row["state_changed"].as<bool>(false)) out << "角色属性有变化。";
            for (const auto& event : row["events"]) out << "  " << event.as<std::string>();
            choice.Outcome = out.str();
            choice.Seen = image(row["seen"]);
            choice.Result = image(row["result"]);
            if (choice.Seen >= 0) choice.Before = row["seen"]["seq"].as<uint64_t>();
            if (choice.Result >= 0) choice.After = row["result"]["seq"].as<uint64_t>();
            m_Choices.push_back(std::move(choice));
        }
        m_Choice = std::max(0, int(m_Choices.size()) - 1);
    }

    void CreationReviewPanel::DrawChoices(VulkanContext& context, VulkanDraw& device)
    {
        const char* title = m_Choices[m_Choice].Title.c_str();
        // 给右侧标签和返回按钮留出位置，剩余宽度用来显示步骤和等待时间。
        const ImGuiStyle& style = ImGui::GetStyle();
        const float right = ImGui::CalcTextSize("模型选择").x + ImGui::CalcTextSize("回到原局").x +
                            style.FramePadding.x * 2 + style.ItemInnerSpacing.x + style.ItemSpacing.x;
        const float width = std::max(ImGui::CalcItemWidth(), ImGui::GetContentRegionAvail().x - right);
        ImGui::SetNextItemWidth(width);
        if (ImGui::BeginCombo("模型选择", title))
        {
            for (int i = 0; i < (int)m_Choices.size(); ++i)
                if (ImGui::Selectable(m_Choices[i].Title.c_str(), i == m_Choice) && i != m_Choice)
                {
                    // 保留压缩图片。显卡上只放当前这一步用到的两张图。
                    context.WaitIdle();
                    for (Evidence& file : m_Files) file.Picture = {};
                    m_Choice = i;
                    m_ChoiceMessage.clear();
                }
            ImGui::EndCombo();
        }
        else if (ImGui::IsItemHovered() && ImGui::CalcTextSize(title).x > width - ImGui::GetFrameHeight() - style.FramePadding.x)
            ImGui::SetTooltip("%s", title);

        const Choice& choice = m_Choices[m_Choice];
        DrawRecordingLink(choice);
        ImGui::TextWrapped("%s", choice.Request.c_str());
        ImGui::Spacing();
        if (ImGui::BeginTable("操作画面", 2, ImGuiTableFlags_SizingStretchSame))
        {
            ImGui::TableNextColumn();
            if (choice.Seen >= 0) DrawImage(device, choice.Seen);
            else ImGui::TextDisabled("这次只发了文字和角色状态。");
            ImGui::TableNextColumn();
            if (choice.Result >= 0) DrawImage(device, choice.Result);
            else ImGui::TextWrapped("松键后没有拍到独立的画面。");
            ImGui::EndTable();
        }
        DrawZoom();
        ImGui::Separator();
        ImGui::TextWrapped("%s", choice.Outcome.c_str());
    }

    void CreationReviewPanel::DrawRecordingLink(const Choice& choice)
    {
        if (choice.Seen < 0 || choice.Result < 0 || !m_Files[choice.Seen].Error.empty() ||
            !m_Files[choice.Result].Error.empty()) return;

        ImGui::SameLine();
        const float width = ImGui::CalcTextSize("回到原局").x + ImGui::GetStyle().FramePadding.x * 2;
        if (ImGui::GetContentRegionAvail().x < width) ImGui::NewLine();
        if (ImGui::Button("回到原局"))
        {
            if (m_Playtest.Compare(m_Session, m_SceneHash, {choice.Before, m_Files[choice.Seen].Hash},
                                   {choice.After, m_Files[choice.Result].Hash}))
            {
                m_Page = "playtest";
                m_ChoiceMessage.clear();
            }
            else
                m_ChoiceMessage = "找不到对应的原局，或场景版本不符。仍可在这里查看发布时的图片。";
        }
        if (!m_ChoiceMessage.empty()) ImGui::TextWrapped("%s", m_ChoiceMessage.c_str());
    }

    // ---- 图片与文字回执 ----

    void CreationReviewPanel::DrawImage(VulkanDraw& device, int index)
    {
        Evidence& file = m_Files[index];
        ImGui::TextWrapped("%s", file.Label.c_str());
        if (file.Error.empty() && !file.Picture.Texture)
        {
            try
            {
                file.Picture.Load(device, file.Encoded);
            }
            catch (const std::exception& error)
            {
                file.Error = error.what();
            }
        }
        if (!file.Error.empty())
        {
            ImGui::TextWrapped("%s", file.Error.c_str());
            return;
        }
        // 局部截图往往只有一行字。列表里最多放大两倍，尺寸标签仍显示原图像素。
        const float scale = std::min(2.f, ImGui::GetContentRegionAvail().x / file.Picture.Width);
        file.Picture.DrawScaled(scale);
        if (ImGui::IsItemClicked()) m_Zoom = index;
        ImGui::TextDisabled("%d × %d", file.Picture.Width, file.Picture.Height);
        if (scale > 1.f)
        {
            ImGui::SameLine();
            ImGui::TextDisabled("显示 %.0f%%", scale * 100.f);
        }
        ImGui::PushID(index);
        ImGui::SameLine();
        if (ImGui::SmallButton("放大")) m_Zoom = index;
        ImGui::PopID();
    }

    void CreationReviewPanel::DrawImages(VulkanDraw& device)
    {
        bool any = false;
        if (ImGui::BeginTable("证据图片", 2, ImGuiTableFlags_SizingStretchSame))
        {
            for (int i = 0; i < (int)m_Files.size(); ++i)
            {
                const Evidence& file = m_Files[i];
                if (!file.Image) continue;
                any = true;
                ImGui::TableNextColumn();
                DrawImage(device, i);
            }
            ImGui::EndTable();
        }
        if (!any) ImGui::TextDisabled("这个案例只附有文字回执。");
        DrawZoom();
    }

    void CreationReviewPanel::DrawZoom()
    {
        if (m_Zoom >= 0)
        {
            ImGui::OpenPopup("查看原图");
            bool open = true;
            const auto& f = m_Files[m_Zoom];
            const ImVec2 screen = ImGui::GetMainViewport()->WorkSize;
            // 给标题和返回键留出空间。小图最多放大八倍，避免几个像素铺满屏幕。
            const float scale = std::min({8.f, (screen.x * .88f) / f.Picture.Width, (screen.y * .80f) / f.Picture.Height});
            if (ImGui::BeginPopupModal("查看原图", &open, ImGuiWindowFlags_AlwaysAutoResize))
            {
                ImGui::TextWrapped("%s   %s", f.Label.c_str(), f.File.c_str());
                f.Picture.DrawScaled(scale);
                ImGui::TextDisabled("%d × %d   显示 %.0f%%", f.Picture.Width, f.Picture.Height, scale * 100.f);
                if (ImGui::Button("返回记录") || ImGui::IsKeyPressed(ImGuiKey_Escape))
                {
                    ImGui::CloseCurrentPopup();
                    open = false;
                }
                ImGui::EndPopup();
            }
            if (!open) m_Zoom = -1;
        }
    }

    void CreationReviewPanel::DrawReceipts()
    {
        if (m_Receipt < 0)
        {
            ImGui::TextDisabled("这个案例只附有图片。");
            return;
        }
        if (ImGui::BeginCombo("回执文件", m_Files[m_Receipt].Label.c_str()))
        {
            for (int i = 0; i < (int)m_Files.size(); ++i)
                if (!m_Files[i].Image && ImGui::Selectable(m_Files[i].Label.c_str(), i == m_Receipt)) m_Receipt = i;
            ImGui::EndCombo();
        }
        const Evidence& file = m_Files[m_Receipt];
        ImGui::TextDisabled("%s", file.File.c_str());
        if (!file.Error.empty())
        {
            ImGui::TextWrapped("%s", file.Error.c_str());
            return;
        }
        if (ImGui::Button("复制回执")) ImGui::SetClipboardText(file.Text.c_str());
        ImGui::Separator();
        ImGui::PushTextWrapPos(0.f);
        ImGui::TextUnformatted(file.Text.data(), file.Text.data() + file.Text.size());
        ImGui::PopTextWrapPos();
    }

    void CreationReviewPanel::DrawMenu()
    {
        if (ImGui::MenuItem("创作审查", "Ctrl+Shift+U", &m_Open)) m_Refresh = m_Open;
    }

    void CreationReviewPanel::Draw(VulkanContext& context, VulkanDraw& device)
    {
        if (m_Startup)
        {
            m_Startup = false;
            const char* requested = std::getenv("REDFLAG_REVIEW");
            const char* page = std::getenv("REDFLAG_REVIEW_PAGE");
            if (requested && *requested)
            {
                m_Open = true;
                m_DeepLink = requested;
                if (page) m_Page = page;
            }
        }
        ImGuiIO& io = ImGui::GetIO();
        if (!io.WantTextInput && io.KeyCtrl && io.KeyShift && ImGui::IsKeyPressed(ImGuiKey_U, false))
        {
            m_Open = !m_Open;
            m_Refresh = m_Open;
        }
        if (!m_Open) { m_Playtest.StopAudio(); return; }
        const ImGuiViewport* viewport = ImGui::GetMainViewport();
        ImGui::SetNextWindowPos(viewport->GetCenter(), ImGuiCond_FirstUseEver, {.5f, .5f});
        ImGui::SetNextWindowSize({std::min(860.f, viewport->WorkSize.x * .9f), std::min(670.f, viewport->WorkSize.y * .88f)},
                                 ImGuiCond_FirstUseEver);
        if (!ImGui::Begin("创作审查", &m_Open))
        {
            ImGui::End();
            return;
        }
        if (ImGui::BeginTabBar("审查方式"))
        {
            const bool openRecord = m_Page == "steps" || m_Page == "choices" || m_Page == "images" || m_Page == "receipts";
            if (ImGui::BeginTabItem("创作记录", nullptr, openRecord ? ImGuiTabItemFlags_SetSelected : 0))
            {
                DrawRecords(context, device);
                ImGui::EndTabItem();
            }
            const bool jump = m_Page == "playtest" || m_Page == "jobs";
            if (ImGui::BeginTabItem("试玩回放", nullptr, jump ? ImGuiTabItemFlags_SetSelected : 0))
            {
                if (jump)
                {
                    if (!m_DeepLink.empty()) m_Playtest.Select(m_DeepLink, m_Page == "jobs");
                    m_Page.clear();
                    m_DeepLink.clear();
                }
                m_Playtest.Draw(context, device);
                ImGui::EndTabItem();
            }
            else m_Playtest.StopAudio();
            const bool change = m_Page == "change";
            if (ImGui::BeginTabItem("资产修改", nullptr, change ? ImGuiTabItemFlags_SetSelected : 0))
            {
                if (change)
                {
                    m_Changes.Select(m_DeepLink);
                    m_Page.clear();
                    m_DeepLink.clear();
                }
                const std::string review = m_Changes.Draw();
                if (!review.empty())
                {
                    m_DeepLink = review;
                    m_Page = "steps";
                    m_Refresh = true;
                }
                ImGui::EndTabItem();
            }
            ImGui::EndTabBar();
        }
        ImGui::End();
    }

    void CreationReviewPanel::DrawRecords(VulkanContext& context, VulkanDraw& device)
    {
        if (m_Refresh)
        {
            List();
            const bool openCase = !m_DeepLink.empty() && m_Page != "playtest" && m_Page != "jobs" && m_Page != "change";
            if (openCase)
            {
                // 记录可能已被移走，不能把列表里的第一项当成这次复测。
                m_Selected.clear();
                for (const auto& [file, title] : m_Cases)
                    if (file.parent_path().filename().u8string() == m_DeepLink) m_Selected = file;
            }
            Load(context);
            if (openCase)
            {
                if (m_Selected.empty()) m_Error = "找不到这次复测的记录 " + m_DeepLink;
                if (!m_Error.empty()) m_Page.clear();
                m_DeepLink.clear();
            }
            m_Refresh = false;
        }
        const char* title = m_Record.IsMap() ? m_Record["title"].Scalar().c_str() : "选择案例";
        if (ImGui::BeginCombo("案例", title))
        {
            for (const auto& [file, label] : m_Cases)
            {
                const std::string id = label + "##" + file.parent_path().filename().u8string();
                if (ImGui::Selectable(id.c_str(), file == m_Selected) && file != m_Selected)
                {
                    m_Selected = file;
                    Load(context);
                }
            }
            ImGui::EndCombo();
        }
        ImGui::SameLine();
        if (ImGui::Button("重新核对")) m_Refresh = true;
        if (!m_Error.empty())
            ImGui::TextWrapped("%s", m_Error.c_str());
        else if (m_Cases.empty())
            ImGui::TextWrapped("还没有审查记录。请在本项目的 output/validation/案例名 中发布 creation.review.json。");
        else if (ImGui::BeginTabBar("审查内容"))
        {
            if (ImGui::BeginTabItem("改动与复测", nullptr, m_Page == "steps" ? ImGuiTabItemFlags_SetSelected : 0))
            {
                if (m_Page == "steps") m_Page.clear();
                ImGui::TextWrapped("%s", m_Record["intent"].Scalar().c_str());
                ImGui::Separator();
                for (const auto& row : m_Record["systems"])
                {
                    ImGui::TextUnformatted(row["name"].Scalar().c_str());
                    ImGui::TextWrapped("%s", row["change"].Scalar().c_str());
                    ImGui::Spacing();
                }
                ImGui::Separator();
                ImGui::TextUnformatted("复测步骤");
                int number = 0;
                for (const auto& step : m_Record["steps"])
                {
                    ImGui::TextWrapped("%d. %s", ++number, step["action"].Scalar().c_str());
                    ImGui::Indent();
                    ImGui::TextWrapped("%s", step["expect"].Scalar().c_str());
                    ImGui::Unindent();
                    ImGui::Spacing();
                }
                ImGui::EndTabItem();
            }
            const bool showImages = m_Page == "choices" || m_Page == "images";
            const char* images = m_Choices.empty() ? "图片" : "操作对照";
            if (ImGui::BeginTabItem(images, nullptr, showImages ? ImGuiTabItemFlags_SetSelected : 0))
            {
                if (showImages) m_Page.clear();
                if (m_Choices.empty())
                    DrawImages(device);
                else
                    DrawChoices(context, device);
                ImGui::EndTabItem();
            }
            if (ImGui::BeginTabItem("文字回执", nullptr, m_Page == "receipts" ? ImGuiTabItemFlags_SetSelected : 0))
            {
                if (m_Page == "receipts") m_Page.clear();
                DrawReceipts();
                ImGui::EndTabItem();
            }
            ImGui::EndTabBar();
        }
    }
} // namespace Redflag
