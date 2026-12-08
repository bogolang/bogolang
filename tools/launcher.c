/* bogo.exe: the command of the installed Bogolang on Windows (DESIGN.md 40.5, 44.4).
 *
 * It starts the engine that sits beside it, by its full path and in Python's isolated mode,
 * hands it the rest of the command line untouched, waits, and gives back its exit code.
 * It is a real program and not a .cmd file, so that Ctrl+C asks no "Terminate batch job?".
 *
 * It uses the system directly and no C library, so tools/build_installer.py can link it in a
 * second with the library files of DESIGN.md 46. Its entry is bogo_start.
 */
#include <windows.h>

#ifndef ENGINE
#error "give the engine version: -DENGINE=L\"3.14\""
#endif

#define MAX 32768
static wchar_t self[MAX], python[MAX], cmd[2 * MAX];

/* Ctrl+C reaches the engine too, and the engine decides what it means. This program only waits. */
static BOOL WINAPI on_ctrl(DWORD type) { (void)type; return TRUE; }

static size_t length(const wchar_t *s) { size_t n = 0; while (s[n]) n++; return n; }

/* add text at the end of what is in `to` (room for `room` letters); 0 when it does not fit */
static int add(wchar_t *to, size_t room, const wchar_t *text) {
    size_t at = length(to), n = length(text);
    if (at + n + 1 > room) return 0;
    for (size_t i = 0; i <= n; i++) to[at + i] = text[i];
    return 1;
}

static void say(const wchar_t *text) {
    DWORD done;
    HANDLE err = GetStdHandle(STD_ERROR_HANDLE);
    if (!WriteConsoleW(err, text, (DWORD)length(text), &done, NULL)) { /* not a console: a file or a pipe */
        static char utf8[3 * MAX];
        int n = WideCharToMultiByte(CP_UTF8, 0, text, -1, utf8, sizeof utf8, NULL, NULL);
        if (n > 1) WriteFile(err, utf8, (DWORD)(n - 1), &done, NULL);
    }
}

static int run(void) {
    DWORD n = GetModuleFileNameW(NULL, self, MAX);
    if (n == 0 || n >= MAX) { say(L"bogo: cannot find where Bogolang is installed.\n"); return 2; }
    for (int i = 0; i < 2; i++) { /* drop \bogo.exe, then \bin */
        size_t at = length(self);
        while (at > 0 && self[at - 1] != L'\\') at--;
        if (at > 0) self[at - 1] = 0;
    }
    python[0] = 0;
    if (!add(python, MAX, self) || !add(python, MAX, L"\\engine\\" ENGINE L"\\python.exe")) {
        say(L"bogo: the folder of Bogolang has too long a name.\n");
        return 2;
    }

    /* the rest of the command line, exactly as it was typed */
    wchar_t *rest = GetCommandLineW();
    if (*rest == L'"') {
        rest++;
        while (*rest && *rest != L'"') rest++;
        if (*rest) rest++;
    } else {
        while (*rest && *rest != L' ' && *rest != L'\t') rest++;
    }
    cmd[0] = 0;
    /* Windows takes a command line of 32767 letters at most */
    if (!add(cmd, MAX - 1, L"\"") || !add(cmd, MAX - 1, python) || !add(cmd, MAX - 1, L"\" -I -m bogolang")
        || !add(cmd, MAX - 1, rest)) {
        say(L"bogo: the command line is too long.\n");
        return 2;
    }

    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    for (size_t i = 0; i < sizeof si; i++) ((char *)&si)[i] = 0;
    si.cb = sizeof si;
    SetConsoleCtrlHandler(on_ctrl, TRUE);
    if (!CreateProcessW(python, cmd, NULL, NULL, TRUE, 0, NULL, NULL, &si, &pi)) {
        say(L"bogo: the engine of Bogolang is missing or cannot start:\n    ");
        say(python);
        say(L"\nInstall Bogolang again.\n");
        return 2;
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 2;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    return (int)code;
}

void bogo_start(void) { ExitProcess((UINT)run()); }
