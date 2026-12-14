#pragma once

#include "PlaytestInput.h"
#include <array>
#include <filesystem>
#include <fstream>
#include <map>
#include <memory>
#include <vector>

namespace Redflag
{
    class Scene;
    class Event;
    class JobSystem;
    struct NpcState;

    struct PlaytestInfo
    {
        std::filesystem::path Directory;
        std::string Scene, Intent, Owner;
        uint64_t Generation = 0, Seq = 0;
        double Seconds = 0, FrameMs = 0;
    };

    /* 一次播放拥有一个会话。关卡和脚本照常运行，记录器只在设置 REDFLAG_PLAYTEST 时打开文件。 */
    class PlaytestSession
    {
      public:
        static std::unique_ptr<PlaytestSession> Open(const std::filesystem::path &scene);
        static PlaytestSession *Active();
        ~PlaytestSession();

        // ---- 一帧中的输入与现场记录 ----
        void BeginFrame(double seconds);
        void RecordScene(Scene &scene);
        void HumanInput(const Redflag::Event &event);
        void SendToGui();
        void Event(uint64_t entity, const std::string &kind, const std::string &text);
        const PlaytestInfo &Info() const { return m_Info; }
        const PlaytestInput &Input() const { return m_Input; }
        bool CapturesDialogue() const { return m_Dialogue.is_open(); }

        // ---- 截图中的界面文字 ----
        /// <summary>在绘制一段文字后，用这段文字新添的顶点量出它在窗口中的范围。</summary>
        /// <param name="firstVertex">绘制前 ImGui 绘制列表里的顶点数。</param>
        void RecordHudText(const std::string &name, int firstVertex);
        void SaveHud();

        // ---- 人工接管与回看批注 ----
        bool HandOff(const std::string &owner);
        void Note(uint64_t seq, const std::string &entity, const std::string &text);
        void Mark(const std::string &text) { Note(m_Info.Seq, "", text); }

      private:
        PlaytestSession() = default;
        void Command();
        void SaveStatus(const char *state);
        void SaveOwner();
        void SaveJobs();
        void RecordDialogue(uint64_t actor, const NpcState &npc);
        JobSystem* m_Jobs = nullptr;
        uint64_t m_JobsFrom = 0;
        struct Entry
        {
            std::string Entity, Kind, Text;
        };
        struct InputSample
        {
            std::string Owner, Op, Key;
            unsigned Command = 0;
            std::optional<std::pair<float, float>> Position;
        };

        PlaytestInfo m_Info;
        PlaytestInput m_Input;
        std::ofstream m_Frames;
        std::ofstream m_Dialogue;

        using HudLine = std::pair<std::string, std::array<int, 4>>;
        std::vector<HudLine> m_Hud, m_LastHud;
        std::array<int, 2> m_LastHudSize{};

        std::vector<Entry> m_Events;
        std::vector<std::string> m_PoseNodes;
        std::vector<InputSample> m_Inputs;
        std::optional<std::pair<float, float>> m_HumanPointer;
        std::map<uint64_t, uint64_t> m_NpcEvents;
        std::map<uint64_t, uint64_t> m_LastDialogue;
        unsigned m_LastCommand = 0;
        std::filesystem::file_time_type m_CommandDirectoryTime{};
        void *m_Writer = nullptr;
    };
} // namespace Redflag
