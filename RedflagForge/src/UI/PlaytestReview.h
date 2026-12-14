#pragma once

#include "ReviewImage.h"
#include "JobTimeline.h"
#include "Redflag/AI/SpeechPlayback.h"
#include <filesystem>
#include <future>
#include <map>
#include <optional>
#include <string>
#include <yaml-cpp/yaml.h>

namespace Redflag
{
    class VulkanContext;

    /* 帧列表只记时间和原文件的位置。拖动进度条时才读取该帧的角色、操作与截图。 */
    class PlaytestReview
    {
      public:
        struct Shot
        {
            uint64_t Frame;
            std::string Hash;
        };

        void Select(const std::string& session, bool jobs = false);

        /// <summary>按采集起始帧和图片的 SHA-256 核对原局。左边显示模型看到的画面，右边显示操作结果。</summary>
        /// <returns>原局不存在或场景版本不符时返回 false。缺帧或图片已改动时在回放中提示。</returns>
        bool Compare(const std::string& session, const std::string& sceneHash, const Shot& before, const Shot& after);

        void StopAudio();
        void Draw(VulkanContext& context, VulkanDraw& device);

      private:
        struct Frame
        {
            uint64_t Seq;
            double Seconds;
            std::streamoff Offset;
        };

        struct Media
        {
            std::string File, Audio;
            uint64_t LastSeq = 0;
        };

        struct Track
        {
            std::vector<Frame> Frames;
            std::map<uint64_t, Media> Files;
            std::map<uint64_t, std::vector<YAML::Node>> VoiceEvents;
            JobTimeline Jobs;
            std::streamoff FrameOffset = 0, MediaOffset = 0, JobOffset = 0;
        };

        struct Picture
        {
            std::filesystem::path File;
            ReviewImage Image;
            std::string Error;

            void Load(VulkanDraw& device, const std::filesystem::path& path, const std::string& hash = {});
        };

        struct Comparison
        {
            std::string SceneHash;
            std::filesystem::file_time_type Written;
            Shot Before, After;
        };

        void Open(const std::filesystem::path& folder);
        void LocateComparison(VulkanContext& context, VulkanDraw& device);
        void Poll();
        YAML::Node ReadFrame(int frame) const;
        void DrawControl();
        void DrawTimeline();
        void OpenBaseline(const std::filesystem::path& folder);
        void DrawBaselinePicker();
        static void ReadTrack(Track& track, const std::filesystem::path& folder);
        void DrawFrame(VulkanContext& context, VulkanDraw& device);
        void DrawPicture(const Track& track, const std::filesystem::path& folder, int frame, Picture& cached,
                         VulkanContext& context, VulkanDraw& device);
        void DrawFeedback();
        void DrawVoice(uint64_t seq);
        void Submit(const char* action);

        std::filesystem::path m_Project, m_Folder;
        std::vector<std::filesystem::path> m_Sessions;
        std::string m_Requested, m_Intent, m_Scene, m_Owner, m_State, m_Message, m_Entity;
        Track m_Track, m_Reference;
        std::filesystem::path m_ReferenceFolder;
        std::string m_RequestedBase;
        std::optional<uint64_t> m_RequestedFrame, m_RequestedBaseFrame;
        std::optional<Comparison> m_Comparison;
        std::vector<YAML::Node> m_Notes;
        YAML::Node m_Current;
        std::future<YAML::Node> m_Task;
        std::filesystem::path m_TaskFolder;
        std::streamoff m_NoteOffset = 0;
        int m_Selected = -1, m_Loaded = -1, m_Baseline = -1;
        uint64_t m_Generation = 0, m_PendingCommand = 0;
        double m_NextPoll = 0, m_PlayerClock = 0;
        bool m_Follow = true, m_Playing = false;
        bool m_ShowJobs = false;
        char m_Comment[2048]{};
        Picture m_Now, m_Before;
        Scope<SpeechPlayback> m_Speech;
        bool m_RawAudio = false;
    };
} // namespace Redflag
