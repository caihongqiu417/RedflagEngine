#include "rfpch.h"
#include "AssetChangeReview.h"
#include "../ForgeTool.h"
#include "Redflag/Utils/FileSystem.h"
#include <imgui.h>

namespace Redflag
{
    namespace fs = std::filesystem;

    static std::string FieldName(const YAML::Node& steps)
    {
        std::string field;
        for (const YAML::Node& step : steps)
        {
            if (!field.empty()) field += " / ";
            if (step.IsScalar())
                field += step.Scalar();
            else if (step.IsMap() && step.size() == 1)
            {
                const auto match = step.begin();
                field += match->first.Scalar() + " = " + match->second.Scalar();
            }
        }
        return field;
    }

    void AssetChangeReview::Select(const std::string& id)
    {
        m_ID = id;
        m_Record.reset();
        m_Version.clear();
        m_NextPoll = 0;
        m_Message.clear();
    }

    void AssetChangeReview::Refresh()
    {
        const char* project = std::getenv("REDFLAG_PROJECT");
        m_Project = project && *project ? fs::absolute(fs::u8path(project)) : fs::current_path();
        std::vector<Item> items;
        std::string trial;
        std::error_code error;
        for (const auto& entry : fs::directory_iterator(m_Project / "captures/changes", error))
        {
            const fs::path file = entry.path() / "change.json";
            std::ifstream stream(file);
            if (!stream) continue;
            const YAML::Node row = YAML::Load(stream);
            std::string title = row["intent"].as<std::string>();
            if (row["trial"])
            {
                trial = entry.path().filename().u8string();
                title = "复测未确认 · " + title;
            }
            items.push_back({file, title});
        }
        std::sort(items.begin(), items.end(), [](const Item& a, const Item& b) { return a.File < b.File; });
        m_Items = std::move(items);
        // 第一次打开时优先显示还在试用的值。作者选过记录后不替他切换。
        if (m_ID.empty() && !m_Items.empty())
            m_ID = trial.empty() ? m_Items.front().File.parent_path().filename().u8string() : trial;

        m_Record.reset();
        for (const Item& item : m_Items)
            if (item.File.parent_path().filename().u8string() == m_ID)
            {
                // 面板显示的字段和交给保存工具的版本必须来自同一次读取，保留原文件的换行。
                std::ifstream stream(item.File, std::ios::binary);
                const std::string bytes(std::istreambuf_iterator<char>(stream), {});
                m_Record.reset(YAML::Load(bytes));
                m_Version = FileSystem::Sha256(bytes.data(), bytes.size());
                break;
            }
    }

    std::string AssetChangeReview::Draw()
    {
        try
        {
            if (m_Task.valid() && m_Task.wait_for(std::chrono::seconds(0)) == std::future_status::ready)
            {
                const YAML::Node result = m_Task.get();
                m_Message =
                    result["error"] ? result["error"].as<std::string>() : "文件已保存。重新打开该资产后可以看到修改。";
                m_Version.clear();
                m_NextPoll = 0;
            }
            bool changed = false;
            if (ImGui::GetTime() >= m_NextPoll)
            {
                const std::string previous = m_Version;
                Refresh();
                changed = !previous.empty() && previous != m_Version;
                if (changed)
                    m_Message = "修改记录已更新，请重新核对原值和新值。";
                m_NextPoll = ImGui::GetTime() + 1;
            }
            if (m_Items.empty())
            {
                ImGui::TextWrapped("还没有待审的资产修改。用 propose_asset_change 选好资产和字段后，可在这里检查并保存。");
                return {};
            }
            ImGui::BeginDisabled(m_Task.valid());
            ImGui::SetNextItemWidth(-ImGui::CalcTextSize("修改记录").x - ImGui::GetStyle().ItemInnerSpacing.x);
            if (ImGui::BeginCombo("修改记录", m_Record.IsMap() ? m_Record["intent"].Scalar().c_str() : "选择修改"))
            {
                for (const Item& item : m_Items)
                {
                    const std::string id = item.File.parent_path().filename().u8string();
                    if (ImGui::Selectable((item.Intent + "##" + id).c_str(), id == m_ID)) Select(id);
                }
                ImGui::EndCombo();
            }
            if (m_Record.IsMap() && ImGui::IsItemHovered())
                ImGui::SetTooltip("%s", m_Record["intent"].Scalar().c_str());
            ImGui::EndDisabled();
            if (!m_Record.IsMap()) return {};

            const std::string state = m_Record["state"].as<std::string>();
            const bool applied = state == "applied";
            const bool trial = m_Record["trial"].IsDefined();
            if (trial)
            {
                ImGui::TextColored(ImVec4(1.0f, 0.78f, 0.42f, 1.0f), "复测未确认");
                ImGui::TextWrapped("新值已写入文件。若试玩中断，可以在这里撤销。下一轮自动调参也会先恢复原值。");
                ImGui::TextDisabled("原局  %s", m_Record["trial"].Scalar().c_str());
            }
            else if (m_Record["verified_by"])
            {
                ImGui::TextUnformatted("已通过复测");
                ImGui::SameLine();
                if (ImGui::Button("查看两局对照")) return m_Record["verified_by"].Scalar();
            }
            else
                ImGui::Text("状态  %s", applied ? "已应用" : state == "undone" ? "已撤销" : "待应用");

            int fieldIndex = 0;
            for (const auto& edit : m_Record["operations"])
            {
                ImGui::Separator();
                ImGui::TextWrapped("%s", edit["asset"].as<std::string>().c_str());
                ImGui::TextWrapped("%s", FieldName(edit["field"]).c_str());
                ImGui::PushID(fieldIndex++);
                if (ImGui::BeginTable("修改值", 2, ImGuiTableFlags_SizingStretchSame | ImGuiTableFlags_BordersInnerV))
                {
                    ImGui::TableNextColumn();
                    ImGui::TextDisabled("原值");
                    ImGui::TextWrapped("%s", YAML::Dump(edit["before"]).c_str());
                    ImGui::TableNextColumn();
                    ImGui::TextDisabled("新值");
                    ImGui::TextWrapped("%s", YAML::Dump(edit["after"]).c_str());
                    ImGui::EndTable();
                }
                if (edit["reason"])
                    ImGui::TextWrapped("修改理由  %s", edit["reason"].Scalar().c_str());
                if (edit["evidence"] && edit["evidence"].size() && ImGui::TreeNode("查看依据"))
                {
                    for (const YAML::Node& source : edit["evidence"])
                        ImGui::TextWrapped("%s", source.Scalar().c_str());
                    ImGui::TreePop();
                }
                ImGui::PopID();
            }
            ImGui::Spacing();
            // 按下和松开之间若换了内容，让这次点击失效。
            ImGui::BeginDisabled(m_Task.valid() || changed);
            const char* action = applied ? "撤销这次修改" : "应用到项目文件";
            if (ImGui::Button(trial ? "撤销这次试改" : action))
            {
                YAML::Node request;
                request["action"] = "asset-change";
                request["project"] = m_Project.u8string();
                request["change"] = m_ID;
                request["version"] = m_Version;
                request["undo"] = applied;
                m_Task = std::async(std::launch::async, RunForgeTool, "forge_review.py", request);
            }
            ImGui::EndDisabled();
            if (!m_Message.empty()) ImGui::TextWrapped("%s", m_Message.c_str());
        }
        catch (const std::exception& error)
        {
            ImGui::TextWrapped("%s", error.what());
        }
        return {};
    }
} // namespace Redflag
