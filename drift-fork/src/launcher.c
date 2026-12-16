/*
 * Orange Cat Remix / Exclude Maker — portable launcher.
 *
 * Main app: finds its own folder, then runs the bundled Python runtime
 * (runtime\python\pythonw.exe) on app.py in the same folder.
 * Exclude Maker (compiled with -DEXCLUDE_MAKER): lives in the
 * "Exclude Maker" subfolder and shares the main folder's runtime:
 * runs ..\runtime\python\pythonw.exe on exclude_maker_app.py.
 * No installer, no registry, no internet.
 */
#ifdef EXCLUDE_MAKER
#define APP_TITLE L"Exclude Maker"
#define PYTHON_REL L"..\\runtime\\python\\pythonw.exe"
#define APP_REL L"exclude_maker_app.py"
#else
#ifndef APP_TITLE
#define APP_TITLE L"Orange Cat Editor"
#endif
#define PYTHON_REL L"runtime\\python\\pythonw.exe"
#define APP_REL L"app.py"
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE hPrevInstance,
                    LPWSTR lpCmdLine, int nCmdShow)
{
    (void)hInstance; (void)hPrevInstance; (void)lpCmdLine; (void)nCmdShow;

    wchar_t exePath[MAX_PATH];
    DWORD len = GetModuleFileNameW(NULL, exePath, MAX_PATH);
    if (len == 0 || len >= MAX_PATH) {
        MessageBoxW(NULL, L"Could not locate the app folder.",
                    APP_TITLE, MB_OK | MB_ICONERROR);
        return 1;
    }
    /* Strip the exe filename, leaving the folder with a trailing backslash. */
    wchar_t *slash = wcsrchr(exePath, L'\\');
    if (slash) *(slash + 1) = L'\0';

    wchar_t pythonPath[MAX_PATH];
    wchar_t appPath[MAX_PATH];
    wchar_t commandLine[MAX_PATH * 2 + 16];
    wsprintfW(pythonPath, L"%s" PYTHON_REL, exePath);
    wsprintfW(appPath, L"%s" APP_REL, exePath);
    wsprintfW(commandLine, L"\"%s\" \"%s\"", pythonPath, appPath);

    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    ZeroMemory(&pi, sizeof(pi));

    if (!CreateProcessW(pythonPath, commandLine, NULL, NULL, FALSE, 0,
                        NULL, exePath, &si, &pi)) {
        MessageBoxW(NULL,
            L"Could not start the bundled Python runtime.\n"
            L"Please make sure the whole portable folder was extracted, "
            L"including the runtime folder.",
            APP_TITLE, MB_OK | MB_ICONERROR);
        return 1;
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD exitCode = 0;
    GetExitCodeProcess(pi.hProcess, &exitCode);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    return (int)exitCode;
}
