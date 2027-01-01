// Small native self-update helper. Usage:
// CursorAtlasUpdater.exe <parent_pid> <portable|onedir> <source> <target> <log>
#include <windows.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <cstring>
#include <cstdio>
#include <stdexcept>
#include <string>
#include <vector>

namespace fs = std::filesystem;
static std::ofstream log_file;
static void Log(const std::wstring& text) {
    if (!log_file) return;
    int n = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), (int)text.size(), nullptr, 0, nullptr, nullptr);
    std::string s(n, '\0'); WideCharToMultiByte(CP_UTF8, 0, text.c_str(), (int)text.size(), s.data(), n, nullptr, nullptr);
    SYSTEMTIME t{}; GetLocalTime(&t);
    char prefix[64]; sprintf_s(prefix, "%04d-%02d-%02d %02d:%02d:%02d ", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond);
    log_file << prefix << s << "\r\n"; log_file.flush();
}
static bool SameFile(const fs::path& a, const fs::path& b) {
    std::error_code ec; if (!fs::exists(a, ec) || fs::file_size(a, ec) != fs::file_size(b, ec)) return false;
    std::ifstream x(a, std::ios::binary), y(b, std::ios::binary); char bx[65536], by[65536];
    while (x && y) { x.read(bx, sizeof bx); y.read(by, sizeof by); if (x.gcount() != y.gcount() || memcmp(bx, by, (size_t)x.gcount()) != 0) return false; }
    return x.eof() && y.eof();
}
static bool MoveReplace(const fs::path& src, const fs::path& dst) {
    if (MoveFileExW(src.c_str(), dst.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) return true;
    if (GetLastError() != ERROR_NOT_SAME_DEVICE) return false;
    fs::path temp = dst; temp += L".update-copy";
    if (!CopyFileW(src.c_str(), temp.c_str(), FALSE)) return false;
    if (!MoveFileExW(temp.c_str(), dst.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) { DeleteFileW(temp.c_str()); return false; }
    DeleteFileW(src.c_str()); return true;
}
static bool Launch(const fs::path& exe) {
    std::wstring cmd = L"\"" + exe.wstring() + L"\"";
    STARTUPINFOW si{sizeof si}; PROCESS_INFORMATION pi{};
    if (!CreateProcessW(exe.c_str(), cmd.data(), nullptr, nullptr, FALSE, DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP, nullptr, exe.parent_path().c_str(), &si, &pi)) return false;
    CloseHandle(pi.hThread); CloseHandle(pi.hProcess); return true;
}
static void WaitParent(DWORD pid) {
    HANDLE h = OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (h) { WaitForSingleObject(h, 45000); CloseHandle(h); }
}
static bool InstallPortable(const fs::path& source, const fs::path& target, const fs::path& updates) {
    fs::create_directories(updates / L"backup");
    if (fs::exists(target)) { std::error_code ec; fs::copy_file(target, updates / L"backup" / target.filename(), fs::copy_options::overwrite_existing, ec); }
    for (int i = 0; i < 100; ++i) {
        fs::path temp = target; temp += L".update-new";
        if (CopyFileW(source.c_str(), temp.c_str(), FALSE) && MoveFileExW(temp.c_str(), target.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
            DeleteFileW(source.c_str()); Log(L"portable replaced: " + target.wstring()); return true;
        }
        DeleteFileW(temp.c_str()); Sleep(500);
    }
    return false;
}
static bool InstallOneDir(const fs::path& source, const fs::path& target, const fs::path& updates) {
    fs::path backup = updates / L"backup"; std::vector<std::pair<fs::path, fs::path>> changed;
    try {
        for (auto& entry : fs::recursive_directory_iterator(source)) {
            if (!entry.is_regular_file()) continue;
            fs::path rel = fs::relative(entry.path(), source), dest = target / rel;
            if (fs::exists(dest) && SameFile(entry.path(), dest)) continue;
            fs::create_directories(dest.parent_path()); fs::create_directories((backup / rel).parent_path());
            if (fs::exists(dest)) fs::copy_file(dest, backup / rel, fs::copy_options::overwrite_existing);
            fs::path old = dest; old += L".old-update";
            if (fs::exists(dest)) { if (!MoveFileExW(dest.c_str(), old.c_str(), MOVEFILE_REPLACE_EXISTING)) throw std::runtime_error("cannot stage old file"); }
            if (!MoveReplace(entry.path(), dest)) throw std::runtime_error("cannot replace file");
            changed.emplace_back(dest, backup / rel); Log(L"updated " + rel.wstring());
        }
    } catch (const std::exception& e) {
        Log(L"rollback: " + std::wstring(e.what(), e.what() + strlen(e.what())));
        for (auto it = changed.rbegin(); it != changed.rend(); ++it) { std::error_code ec; fs::copy_file(it->second, it->first, fs::copy_options::overwrite_existing, ec); }
        return false;
    }
    for (auto& entry : fs::recursive_directory_iterator(target)) { std::wstring name = entry.path().filename().wstring(); if (name.size() > 11 && name.substr(name.size() - 11) == L".old-update") { std::error_code ec; fs::remove(entry.path(), ec); } }
    return true;
}
int wmain(int argc, wchar_t** argv) {
    if (argc != 6) return 2;
    DWORD parent = wcstoul(argv[1], nullptr, 10); std::wstring mode = argv[2]; fs::path source = argv[3], target = argv[4], logPath = argv[5];
    fs::create_directories(logPath.parent_path()); log_file.open(logPath, std::ios::app | std::ios::binary);
    Log(L"helper start version=0.8.2 mode=" + mode);
    WaitParent(parent);
    bool ok = false; fs::path launch;
    if (mode == L"portable") { ok = InstallPortable(source, target, logPath.parent_path()); launch = target; }
    else if (mode == L"onedir") { ok = InstallOneDir(source, target, logPath.parent_path()); launch = target / L"CursorAtlas.exe"; }
    if (!ok) { Log(L"FAILED"); return 1; }
    if (!Launch(launch)) { Log(L"FAILED to relaunch " + launch.wstring()); return 3; }
    Log(L"success; relaunched " + launch.wstring()); return 0;
}
