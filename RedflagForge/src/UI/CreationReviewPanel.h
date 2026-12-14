#pragma once

#include "ReviewImage.h"
#include "AssetChangeReview.h"
#include "PlaytestReview.h"
#include <string>
#include <utility>
#include <filesystem>
#include <imgui.h>
#include <yaml-cpp/yaml.h>

namespace Redflag
{
    class VulkanDraw;
    class VulkanContext;

    /* 打开工具写出的创作记录。换案例时，先等上一帧的图片画完，再归还它们。 */
    class CreationReviewPanel
    {
      public:
        void DrawMenu();
        void Draw(VulkanContext& context, VulkanDraw& device);

      private:
        struct Evidence
        {
            std::string Label, File, Hash, Text, Error;
            bool Image = false;
            std::vector<uint8_t> Encoded;
            ReviewImage Picture;
        };

        struct Choice
        {
            std::string Title, Request, Outcome;
            int Seen = -1, Result = -1;
            uint64_t Before = 0, After = 0;
        };

        void List();
        void Load(VulkanContext& context);
        void LoadChoices(const YAML::Node& record);
        void DrawRecords(VulkanContext& context, VulkanDraw& device);
        void DrawChoices(VulkanContext& context, VulkanDraw& device);
        void DrawRecordingLink(const Choice& choice);
        void DrawImages(VulkanDraw& device);
        void DrawImage(VulkanDraw& device, int index);
        void DrawZoom();
        void DrawReceipts();

        PlaytestReview m_Playtest;
        AssetChangeReview m_Changes;
        bool m_Startup = true;
        std::string m_Page, m_DeepLink;
        bool m_Open = false, m_Refresh = true;
        std::filesystem::path m_Selected;
        std::vector<std::pair<std::filesystem::path, std::string>> m_Cases;
        YAML::Node m_Record;
        std::vector<Evidence> m_Files;
        std::vector<Choice> m_Choices;
        std::string m_Session, m_SceneHash, m_ChoiceMessage;
        int m_Choice = 0;
        std::string m_Error;
        int m_Receipt = 0, m_Zoom = -1;
    };
} // namespace Redflag
