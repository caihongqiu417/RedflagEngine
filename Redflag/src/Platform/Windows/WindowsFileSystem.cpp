#include "rfpch.h"
#include "Redflag/Utils/FileSystem.h"
#include <Windows.h>
#include <wincrypt.h>
#include <atomic>
#include <fstream>
#include <iomanip>
#include <sstream>

#pragma comment(lib, "crypt32.lib")

namespace Redflag::FileSystem
{
	std::string Sha256(const void* data, size_t size)
	{
		BYTE hash[32];
		DWORD length = sizeof(hash);
		if (size > MAXDWORD || !CryptHashCertificate2(L"SHA256", 0, nullptr,
			static_cast<const BYTE*>(data), static_cast<DWORD>(size), hash, &length))
			throw std::runtime_error("无法计算文件的 SHA-256");

		std::ostringstream text;
		for (BYTE value : hash)
			text << std::hex << std::setw(2) << std::setfill('0') << int(value);
		return text.str();
	}

	static std::filesystem::path CreateTemporaryFile(const std::filesystem::path& directory)
	{
		static std::atomic_uint64_t sequence{ 0 };
		for (;;)
		{
			const std::filesystem::path path = directory / ("Redflag-" + std::to_string(GetCurrentProcessId()) +
				"-" + std::to_string(sequence++) + ".tmp");
			HANDLE file = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
			if (file != INVALID_HANDLE_VALUE)
			{
				CloseHandle(file);
				return path;
			}
			const DWORD error = GetLastError();
			if (error != ERROR_FILE_EXISTS)
				throw std::filesystem::filesystem_error("Cannot create temporary file", path,
					std::error_code(error, std::system_category()));
		}
	}

	void Write(const std::filesystem::path& path, std::ios::openmode mode,
		const std::function<void(std::ostream&)>& write)
	{
		const std::filesystem::path temporary = CreateTemporaryFile(path.parent_path());
		try
		{
			std::ofstream file(temporary, mode);
			file.exceptions(std::ios::failbit | std::ios::badbit);
			write(file);
			file.close();
			std::filesystem::rename(temporary, path);
		}
		catch (...)
		{
			std::error_code error;
			std::filesystem::remove(temporary, error);
			throw;
		}
	}

	void WriteText(const std::filesystem::path& path, std::string_view text)
	{
		Write(path, std::ios::out, [&](std::ostream& out) {
			out.write(text.data(), static_cast<std::streamsize>(text.size()));
		});
	}
}
