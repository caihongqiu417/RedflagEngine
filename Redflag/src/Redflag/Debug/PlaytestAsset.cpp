#include "rfpch.h"
#include "PlaytestAsset.h"
#include "Redflag/Utils/FileSystem.h"
#include <iomanip>

namespace Redflag
{
	void RecordPlaytestAsset(const std::filesystem::path& path, std::string_view source)
	{
		// 场景先于 PlaytestSession 打开。启动器已经给这局分配了独立目录。
		const wchar_t* directory = _wgetenv(L"REDFLAG_PLAYTEST");
		if (!directory || !*directory) return;

		try
		{
			const std::filesystem::path local = std::filesystem::absolute(path).lexically_normal()
				.lexically_relative(std::filesystem::current_path());
			if (local.empty() || *local.begin() != "assets") return;

			const std::string hash = FileSystem::Sha256(source.data(), source.size());
			std::ofstream log(std::filesystem::path(directory) / "loaded-assets.jsonl", std::ios::app);
			log.exceptions(std::ios::badbit | std::ios::failbit);
			log << "{\"asset\":" << std::quoted(local.generic_u8string()) << ",\"sha256\":\"" << hash << "\"}\n";
			log.close();
		}
		catch (const std::exception& error)
		{
			// 记录写入失败时保留已经加载的资产，审查时会缺少这条凭据。
			std::cerr << "Playtest: " << path << " " << error.what() << '\n';
		}
	}
}
