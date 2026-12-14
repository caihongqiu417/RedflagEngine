#include "rfpch.h"
#include "BehaviorTree.h"
#include "Redflag/Debug/PlaytestAsset.h"
#include "Redflag/Utils/FileSystem.h"
#include <yaml-cpp/yaml.h>
#include <unordered_set>

namespace Redflag
{
    static const char* KindName(BehaviorKind kind)
    {
        switch (kind)
        {
        case BehaviorKind::ModelSelector:
            return "ModelSelector";
        case BehaviorKind::Priority:
            return "Priority";
        case BehaviorKind::Subtree:
            return "Subtree";
        case BehaviorKind::Action:
            return "Action";
        case BehaviorKind::Selector: return "Selector";
        case BehaviorKind::Sequence: return "Sequence";
        case BehaviorKind::Decorator: return "Decorator";
        }
        throw std::runtime_error("未知的行为节点类型。");
    }

    static BehaviorKind ReadKind(const std::string& name)
    {
        for (BehaviorKind kind : {BehaviorKind::ModelSelector, BehaviorKind::Priority, BehaviorKind::Subtree,
                                 BehaviorKind::Action, BehaviorKind::Selector, BehaviorKind::Sequence, BehaviorKind::Decorator})
            if (name == KindName(kind))
                return kind;
        throw std::runtime_error("未知的行为节点类型：" + name);
    }

    static const char* const AbortNames[] = {"None", "Self", "LowerPriority", "Both"};

    void BehaviorTree::SetCondition(uint32_t id, const std::string& key, const std::string& value, bool invert, BehaviorAbort abort)
    {
        if (BehaviorNode* node = Edit(id); node && node->Kind == BehaviorKind::Decorator)
        {
            node->Key = key;
            node->Value = value;
            node->Invert = invert;
            node->Abort = abort;
        }
    }

    // ---- 节点与根节点 ----

    BehaviorNode* BehaviorTree::Edit(uint32_t id)
    {
        for (BehaviorNode& node : m_Nodes)
            if (node.ID == id)
                return &node;
        return nullptr;
    }

    const BehaviorNode* BehaviorTree::Find(uint32_t id) const
    {
        for (const BehaviorNode& node : m_Nodes)
            if (node.ID == id)
                return &node;
        return nullptr;
    }

    void BehaviorTree::Move(uint32_t id, glm::vec2 position)
    {
        if (BehaviorNode* node = Edit(id))
            node->Position = position;
    }

    void BehaviorTree::Rename(uint32_t id, const std::string& name)
    {
        if (BehaviorNode* node = Edit(id))
            node->Name = name;
    }

    void BehaviorTree::SetQuestion(uint32_t id, const std::string& question)
    {
        if (BehaviorNode* node = Edit(id); node && node->Kind == BehaviorKind::ModelSelector)
            node->Question = question;
    }

    void BehaviorTree::SetAction(uint32_t id, const std::string& action)
    {
        if (BehaviorNode* node = Edit(id); node && node->Kind == BehaviorKind::Action)
            node->Action = action;
    }

    uint32_t BehaviorTree::AddNode(BehaviorKind kind, const std::string& name, glm::vec2 position)
    {
        if (m_NextID == UINT32_MAX)
            throw std::overflow_error("没有可用的节点编号。");
        uint32_t id = m_NextID++;
        m_Nodes.push_back({id, kind, name, {}, position});
        if (!m_Root)
            m_Root = id;
        return id;
    }

    void BehaviorTree::RemoveNode(uint32_t id)
    {
        m_Nodes.erase(std::remove_if(m_Nodes.begin(), m_Nodes.end(),
                                     [id](const BehaviorNode& node) { return node.ID == id; }),
                      m_Nodes.end());
        m_Edges.erase(std::remove_if(m_Edges.begin(), m_Edges.end(),
                                     [id](const BehaviorEdge& edge) { return edge.From == id || edge.To == id; }),
                      m_Edges.end());
        if (m_Root == id)
            m_Root = 0;
    }

    bool BehaviorTree::SetRoot(uint32_t id)
    {
        if (!Find(id))
            return false;
        m_Root = id;
        return true;
    }

    // ---- 连接与循环检查 ----

    bool BehaviorTree::Reaches(uint32_t from, uint32_t to) const
    {
        std::vector<uint32_t> pending{from};
        std::unordered_set<uint32_t> visited;
        while (!pending.empty())
        {
            uint32_t id = pending.back();
            pending.pop_back();
            if (id == to)
                return true;
            if (visited.insert(id).second)
                for (const BehaviorEdge& edge : m_Edges)
                    if (edge.From == id)
                        pending.push_back(edge.To);
        }
        return false;
    }

    bool BehaviorTree::Connect(uint32_t from, std::string key, uint32_t to, std::string& error)
    {
        const BehaviorNode* source = Find(from);
        if (!source || !Find(to))
            error = "连线的两端都需要节点。";
        else if (source->Kind == BehaviorKind::Action)
            error = "动作是这次决策的终点。";
        else if (source->Kind != BehaviorKind::Subtree && source->Kind != BehaviorKind::Decorator && key.empty())
            error = "请填写连线的条件或候选键。";
        else if ((source->Kind == BehaviorKind::Subtree || source->Kind == BehaviorKind::Decorator) && !key.empty())
            error = "该节点只有一个子节点，连线无需条件。";
        else if (Reaches(to, from))
            error = "这条连线会让执行回到先前的节点。";
        else
        {
            // 只换终点，画布上这一行的顺序保持不变。
            for (BehaviorEdge& edge : m_Edges)
            {
                if (edge.From == from && edge.Key == key)
                {
                    edge.To = to;
                    error.clear();
                    return true;
                }
            }
            m_Edges.push_back({from, to, std::move(key)});
            error.clear();
            return true;
        }
        return false;
    }

    void BehaviorTree::Disconnect(uint32_t from, std::string key)
    {
        m_Edges.erase(
            std::remove_if(m_Edges.begin(), m_Edges.end(),
                           [&](const BehaviorEdge& edge) { return edge.From == from && edge.Key == key; }),
            m_Edges.end());
    }

    bool BehaviorTree::RaisePriority(uint32_t from, const std::string& key)
    {
        const BehaviorNode* parent = Find(from);
        if (!parent || (parent->Kind != BehaviorKind::Priority && parent->Kind != BehaviorKind::Sequence &&
                        parent->Kind != BehaviorKind::Selector) || (parent->Kind == BehaviorKind::Priority && key == "*")) return false;
        BehaviorEdge* previous = nullptr;
        for (BehaviorEdge& edge : m_Edges) {
            if (edge.From != from || (parent->Kind == BehaviorKind::Priority && edge.Key == "*")) continue;
            if (edge.Key == key) {
                if (!previous) return false;
                std::swap(*previous, edge);
                return true;
            }
            previous = &edge;
        }
        return false;
    }

    bool BehaviorTree::Validate(std::string& error) const
    {
        if (!Find(m_Root))
        {
            error = "请指定行为树的根节点。";
            return false;
        }
        for (const BehaviorNode& node : m_Nodes)
        {
            if (node.Kind == BehaviorKind::Decorator && node.Key.empty())
            {
                error = node.Name + "：请选择要读取的黑板键。";
                return false;
            }
            bool connected = std::any_of(m_Edges.begin(), m_Edges.end(),
                                         [&](const BehaviorEdge& edge) { return edge.From == node.ID; });
            if (node.Kind == BehaviorKind::Action ? node.Action.empty() : !connected)
            {
                error =
                    node.Name + (node.Kind == BehaviorKind::Action ? "：请填写动作键。" : "：需要连接下一步。");
                return false;
            }
        }
        error.clear();
        return true;
    }

    // ---- 角色的执行路径 ----

    const BehaviorEdge* BehaviorTree::Branch(const BehaviorNode& node, const std::string& candidate, const BehaviorBlackboard* facts) const
    {
        const BehaviorEdge* fallback = nullptr;
        for (const BehaviorEdge& edge : m_Edges)
        {
            if (edge.From != node.ID) continue;
            // 优先选择从上往下读条件；多条同时满足时，只走最先的一条。
            if (edge.Key == "*") fallback = &edge;
            else if (node.Kind == BehaviorKind::Priority) {
                if (facts && facts->Values.count(edge.Key)) return &edge;
            } else if (node.Kind == BehaviorKind::Subtree || edge.Key == candidate) return &edge;
        }
        return fallback;
    }

    bool BehaviorTree::Offers(uint32_t selector, const std::string& candidate) const
    {
        const BehaviorNode* node = Find(selector);
        return node && Branch(*node, candidate);
    }

    void BehaviorTree::Advance(BehaviorBlackboard& actor, const std::string& candidate, BehaviorTrace& trace) const
    {
        const BehaviorNode* node = Find(trace.Waiting ? trace.Waiting : m_Root);
        if (node && trace.Nodes.empty()) trace.Nodes.push_back(node->ID);
        trace.Waiting = 0;
        actor.Candidate = candidate;
        while (node)
        {
            if (node->Kind == BehaviorKind::Action)
            {
                trace.Action = node->Action;
                actor.LastAction = trace.Action;
                break;
            }
            const BehaviorEdge* next = Branch(*node, candidate, &actor);
            if (!next) break;
            trace.Edges.push_back(*next);
            node = Find(next->To);
            if (!node) break;
            trace.Nodes.push_back(node->ID);
            // 到达填写了问题的节点就暂停。下一次 Advance 从这里使用新的回答，不再从根重走。
            if (!node->Question.empty())
            {
                trace.Waiting = node->ID;
                break;
            }
        }
    }

    BehaviorTrace BehaviorTree::Tick(BehaviorBlackboard& actor, const std::string& candidate) const
    {
        if (UsesTasks())
        {
            actor.Candidate = candidate;
            BehaviorRun preview;
            Update(actor, preview, [](const BehaviorNode&) { return BehaviorStatus::Running; }, [](const BehaviorNode&) {});
            return preview.Trace;
        }
        BehaviorTrace trace;
        // 编辑器试跑只给了一个候选键。逐段沿这个键预览完整路径，不向模型发请求。
        do { Advance(actor, candidate, trace); } while (trace.Waiting);
        return trace;
    }

    // ---- 读取与保存 ----

    bool BehaviorTree::Load(const std::filesystem::path& path, std::string& error)
    {
        try
        {
            std::ifstream input(path, std::ios::binary);
            if (!input)
                throw std::runtime_error("打不开行为树：" + path.u8string());

            const std::string source{std::istreambuf_iterator<char>(input), {}};
            YAML::Node tree = YAML::Load(source);
            BehaviorTree loaded;
            loaded.m_Root = tree["Root"].as<uint32_t>();
            for (const YAML::Node& data : tree["Nodes"])
            {
                uint32_t id = data["ID"].as<uint32_t>();
                if (id == 0 || id == UINT32_MAX || loaded.Find(id))
                    throw std::runtime_error("节点编号无效或重复。");
                YAML::Node pos = data["Position"];
                BehaviorNode node{id,
                                  ReadKind(data["Kind"].as<std::string>()),
                                  data["Name"].as<std::string>(),
                                  data["Action"].as<std::string>(""),
                                  {pos[0].as<float>(), pos[1].as<float>()}};
                if (!std::isfinite(node.Position.x) || !std::isfinite(node.Position.y))
                    throw std::runtime_error("节点位置必须是有限数值。");
                if (node.Kind == BehaviorKind::ModelSelector) node.Question = data["Question"].as<std::string>("");
                if (node.Kind == BehaviorKind::Decorator)
                {
                    node.Key = data["Key"].as<std::string>();
                    node.Value = data["Value"].as<std::string>("");
                    node.Invert = data["Invert"].as<bool>(false);
                    const std::string mode = data["Abort"].as<std::string>("None");
                    const auto found = std::find(std::begin(AbortNames), std::end(AbortNames), mode);
                    if (found == std::end(AbortNames)) throw std::runtime_error("未知的中止方式：" + mode);
                    node.Abort = static_cast<BehaviorAbort>(found - std::begin(AbortNames));
                }
                loaded.m_Nodes.push_back(std::move(node));
                loaded.m_NextID = std::max(loaded.m_NextID, id + 1);
            }
            loaded.m_NextID = std::max(loaded.m_NextID, tree["NextID"].as<uint32_t>(1));
            for (const YAML::Node& data : tree["Edges"])
            {
                uint32_t from = data["From"].as<uint32_t>(), to = data["To"].as<uint32_t>();
                std::string key = data["Key"].as<std::string>("");
                const size_t count = loaded.m_Edges.size();
                if (!loaded.Connect(from, key, to, error))
                    return false;
                if (loaded.m_Edges.size() == count)
                    throw std::runtime_error("同一个候选键连接了两个节点。");
            }
            if (!loaded.Validate(error))
                return false;
            *this = std::move(loaded);
            RecordPlaytestAsset(path, source);
            return true;
        }
        catch (const std::exception& exception)
        {
            error = exception.what();
            return false;
        }
    }

    bool BehaviorTree::Save(const std::filesystem::path& path, std::string& error) const
    {
        if (!Validate(error))
            return false;
        try
        {
            YAML::Node tree;
            tree["Root"] = m_Root;
            tree["NextID"] = m_NextID;
            for (const BehaviorNode& node : m_Nodes)
            {
                YAML::Node data;
                data["ID"] = node.ID;
                data["Kind"] = KindName(node.Kind);
                data["Name"] = node.Name;
                if (node.Kind == BehaviorKind::Action)
                    data["Action"] = node.Action;
                if (!node.Question.empty()) data["Question"] = node.Question;
                if (node.Kind == BehaviorKind::Decorator)
                {
                    data["Key"] = node.Key;
                    if (!node.Value.empty()) data["Value"] = node.Value;
                    if (node.Invert) data["Invert"] = true;
                    data["Abort"] = AbortNames[static_cast<size_t>(node.Abort)];
                }
                data["Position"].push_back(node.Position.x);
                data["Position"].push_back(node.Position.y);
                data["Position"].SetStyle(YAML::EmitterStyle::Flow);
                tree["Nodes"].push_back(data);
            }
            for (const BehaviorEdge& edge : m_Edges)
            {
                YAML::Node data;
                data["From"] = edge.From;
                data["To"] = edge.To;
                if (!edge.Key.empty())
                    data["Key"] = edge.Key;
                tree["Edges"].push_back(data);
            }
            FileSystem::WriteText(path, YAML::Dump(tree));
            return true;
        }
        catch (const std::exception& exception)
        {
            error = exception.what();
            return false;
        }
    }
} // namespace Redflag
