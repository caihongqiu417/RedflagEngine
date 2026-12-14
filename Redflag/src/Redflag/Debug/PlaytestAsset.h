#pragma once

#include <filesystem>
#include <string_view>

namespace Redflag
{
	// 加载成功后传入解析器刚读过的原文。此时磁盘文件可能已经被作者换掉。
	void RecordPlaytestAsset(const std::filesystem::path& path, std::string_view source);
}
