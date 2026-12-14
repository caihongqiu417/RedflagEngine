#pragma once

#include <filesystem>
#include <string_view>

namespace Redflag
{
	// 传入加载器解析过或已交给脚本的原文。此时磁盘文件可能已经被作者换掉。
	void RecordPlaytestAsset(const std::filesystem::path& path, std::string_view source);
}
