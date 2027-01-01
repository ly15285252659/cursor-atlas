cmake_minimum_required(VERSION 3.24)
project(CursorAtlasContextMenu VERSION 0.8.2 LANGUAGES CXX)

if(NOT WIN32 OR NOT MSVC OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
  message(FATAL_ERROR "Use native Windows x64 with MSVC and the Windows SDK.")
endif()

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
# The shell loads the DLL into Explorer; the static CRT avoids a VC++ runtime dependency.
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
add_compile_definitions(UNICODE _UNICODE WIN32_LEAN_AND_MEAN NOMINMAX _WIN32_WINNT=0x0A00)
add_compile_options(/W4 /permissive- /utf-8 /EHsc)
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
set(CMAKE_LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")

add_library(CursorAtlasContextMenu SHARED src/ShellExtension.cpp src/ShellExtension.def)
target_link_libraries(CursorAtlasContextMenu PRIVATE shlwapi ole32)

# Optional helper for the primary-menu placement preference used by recent
# Windows 11 builds. It uses undocumented system interfaces; see its source.
add_executable(CursorAtlasMenuPlacement advanced/MenuPlacement.cpp)
target_link_libraries(CursorAtlasMenuPlacement PRIVATE windowsapp advapi32)

add_executable(CursorAtlasUpdater ../updater/CursorAtlasUpdater.cpp)
target_compile_options(CursorAtlasUpdater PRIVATE /utf-8 /EHsc)
