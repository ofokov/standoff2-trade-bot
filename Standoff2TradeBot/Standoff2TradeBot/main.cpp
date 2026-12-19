// Standoff2TradeBot — адаптация под MuMu Player 12 (плюс LDPlayer 9 и BlueStacks, как в оригинале).
//
// Принцип (как у CuantexStudio): читаем int по адресу в памяти процесса виртуальной машины
// эмулятора (там живёт память Android-гостя вместе с игрой) и, когда значение >= порога,
// шлём клики прямо в окно рендера через PostMessage.
//
// Режимы:
//   1 — монитор: только читает значение по адресу и печатает изменения (без кликов)
//   2 — тестовый клик: один клик по координатам (в системе 1920x1080)
//   3 — бот: логика оригинала (чтение + цепочка кликов покупки)
//
// Сборка: build.ps1 в корне (x64, /utf-8). Оригинальный код — main.orig.cpp.

#define NOMINMAX
#include <Windows.h>
#include <tlhelp32.h>
#include <atomic>
#include <climits>
#include <cstdio>
#include <iostream>
#include <limits>
#include <string>
#include <thread>
#include <vector>

using namespace std;

// ---------- Целевые процессы ----------
// Окно, куда шлём клики.
static const vector<wstring> kWindowExes = {
    L"MuMuNxDevice.exe",   // MuMu Player 12 (5.x)
    L"MuMuPlayer.exe",     // MuMu Player 12 (старые сборки)
    L"dnplayer.exe",       // LDPlayer 9
    L"HD-Player.exe",      // BlueStacks 5
};
// Процесс, в памяти которого лежит память Android-гостя.
static const vector<wstring> kVmExes = {
    L"MuMuVMMHeadless.exe", // MuMu Player 12
    L"Ld9BoxHeadless.exe",  // LDPlayer 9
    L"HD-Player.exe",       // BlueStacks 5
};

// ---------- Координаты кликов (система 1920x1080, из оригинала, откалиброваны под LDPlayer) ----------
struct Pt { int x, y; };
static Pt kBuyLot  = {1719, 453}; // кнопка лота в списке
static Pt kConfirm = {951, 724};  // подтверждение покупки
static Pt kClose   = {705, 377};  // закрыть окно (жмётся дважды)

struct ProcInfo { DWORD pid; wstring exe; };
struct WinInfo  { HWND top; HWND render; DWORD pid; wstring exe; wstring title; RECT rc; };

static HWND   g_window  = nullptr;
static HANDLE g_process = nullptr;
static atomic<bool> g_run{false};

static string W2U(const wstring& w) {
    if (w.empty()) return {};
    int n = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), nullptr, 0, nullptr, nullptr);
    string s(n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), s.data(), n, nullptr, nullptr);
    return s;
}

static bool InList(const wstring& name, const vector<wstring>& list) {
    for (auto& l : list) if (_wcsicmp(name.c_str(), l.c_str()) == 0) return true;
    return false;
}

static vector<ProcInfo> ListProcs(const vector<wstring>& names) {
    vector<ProcInfo> out;
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snap == INVALID_HANDLE_VALUE) return out;
    PROCESSENTRY32W pe = {sizeof(pe)};
    if (Process32FirstW(snap, &pe)) {
        do {
            if (InList(pe.szExeFile, names)) out.push_back({pe.th32ProcessID, pe.szExeFile});
        } while (Process32NextW(snap, &pe));
    }
    CloseHandle(snap);
    return out;
}

// Самое большое видимое дочернее окно — поверхность рендера игры.
struct BestChild { HWND hwnd; LONG area; };
static BOOL CALLBACK EnumChildProc(HWND h, LPARAM lp) {
    auto* best = reinterpret_cast<BestChild*>(lp);
    if (!IsWindowVisible(h)) return TRUE;
    RECT r; GetClientRect(h, &r);
    LONG area = r.right * r.bottom;
    if (area > best->area) { best->area = area; best->hwnd = h; }
    return TRUE;
}

static vector<WinInfo> FindEmulatorWindows(const vector<ProcInfo>& procs) {
    vector<WinInfo> out;
    HWND h = nullptr;
    while ((h = FindWindowExW(nullptr, h, nullptr, nullptr)) != nullptr) {
        if (!IsWindowVisible(h)) continue;
        DWORD pid = 0; GetWindowThreadProcessId(h, &pid);
        for (auto& p : procs) {
            if (p.pid != pid) continue;
            wchar_t title[256] = {0};
            GetWindowTextW(h, title, 256);
            if (!title[0]) continue;
            BestChild best{h, 0};
            EnumChildWindows(h, EnumChildProc, (LPARAM)&best);
            if (best.area == 0) best.hwnd = h;
            WinInfo wi{h, best.hwnd, pid, p.exe, title, {}};
            GetClientRect(wi.render, &wi.rc);
            out.push_back(wi);
        }
    }
    return out;
}

static int AskInt(const string& prompt, int lo, int hi) {
    for (;;) {
        cout << prompt;
        int v;
        if (cin >> v && v >= lo && v <= hi) { cin.ignore(numeric_limits<streamsize>::max(), '\n'); return v; }
        cin.clear(); cin.ignore(numeric_limits<streamsize>::max(), '\n');
        cout << "  Неверное значение.\n";
    }
}

static bool Connect() {
    vector<WinInfo> wins;
    for (;;) {
        wins = FindEmulatorWindows(ListProcs(kWindowExes));
        if (!wins.empty()) break;
        cout << "Жду окно эмулятора (MuMu / LDPlayer / BlueStacks)...\r" << flush;
        Sleep(1000);
    }
    cout << "\nНайденные окна:\n";
    for (size_t i = 0; i < wins.size(); i++) {
        auto& w = wins[i];
        char cls[128] = {0}; GetClassNameA(w.render, cls, sizeof(cls));
        printf("  %zu) [%s pid %lu] \"%s\"  рендер: hwnd=%p class=%s %ldx%ld\n", i + 1,
               W2U(w.exe).c_str(), w.pid, W2U(w.title).c_str(), (void*)w.render, cls, w.rc.right, w.rc.bottom);
    }
    size_t wi = wins.size() == 1 ? 0 : (size_t)AskInt("Выберите окно: ", 1, (int)wins.size()) - 1;
    g_window = wins[wi].render;

    auto vms = ListProcs(kVmExes);
    if (vms.empty()) { cout << "Процесс ВМ эмулятора не найден.\n"; return false; }
    cout << "Процессы ВМ (память игры):\n";
    for (size_t i = 0; i < vms.size(); i++)
        printf("  %zu) %s pid %lu\n", i + 1, W2U(vms[i].exe).c_str(), vms[i].pid);
    size_t vi = vms.size() == 1 ? 0 : (size_t)AskInt("Выберите процесс ВМ: ", 1, (int)vms.size()) - 1;

    g_process = OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, FALSE, vms[vi].pid);
    if (!g_process) {
        printf("OpenProcess(pid %lu) не удался, ошибка %lu. Запустите от администратора.\n", vms[vi].pid, GetLastError());
        return false;
    }
    printf("Окно: hwnd=%p, ВМ: %s pid %lu\n", (void*)g_window, W2U(vms[vi].exe).c_str(), vms[vi].pid);

    RECT r; GetClientRect(g_window, &r);
    double aspect = r.bottom ? (double)r.right / r.bottom : 0;
    if (aspect < 1.70 || aspect > 1.85)
        printf("ВНИМАНИЕ: область рендера %ldx%ld не 16:9 — клики могут промахиваться.\n", r.right, r.bottom);
    return true;
}

static void Click(Pt p) {
    RECT r; GetClientRect(g_window, &r);
    LPARAM c = MAKELPARAM(p.x * r.right / 1920, p.y * r.bottom / 1080);
    PostMessage(g_window, WM_MOUSEMOVE, 0, c);
    PostMessage(g_window, WM_LBUTTONDOWN, MK_LBUTTON, c);
    PostMessage(g_window, WM_LBUTTONUP, 0, c);
}

static bool ReadInt(uintptr_t addr, int& out) {
    SIZE_T got = 0;
    return ReadProcessMemory(g_process, (LPCVOID)addr, &out, sizeof(out), &got) && got == sizeof(out);
}

static uintptr_t AskAddress() {
    for (;;) {
        cout << "Адрес значения (hex, найден в Cheat Engine по процессу ВМ): ";
        string s; getline(cin, s);
        try { return (uintptr_t)stoull(s, nullptr, 16); } catch (...) { cout << "  Неверный адрес.\n"; }
    }
}

static void WaitEnter() { string s; getline(cin, s); }

static void ModeMonitor() {
    uintptr_t addr = AskAddress();
    cout << "Монитор запущен (без кликов). Enter — стоп.\n";
    g_run = true;
    thread t([addr] {
        int last = INT_MIN; bool lastOk = true; bool first = true;
        while (g_run) {
            int v = 0; bool ok = ReadInt(addr, v);
            if (first || ok != lastOk || (ok && v != last)) {
                SYSTEMTIME st; GetLocalTime(&st);
                if (ok) printf("[%02d:%02d:%02d.%03d] значение = %d\n", st.wHour, st.wMinute, st.wSecond, st.wMilliseconds, v);
                else    printf("[%02d:%02d:%02d.%03d] чтение не удалось (ошибка %lu)\n", st.wHour, st.wMinute, st.wSecond, st.wMilliseconds, GetLastError());
                last = v; lastOk = ok; first = false;
            }
            Sleep(20);
        }
    });
    WaitEnter(); g_run = false; t.join();
}

static void ModeTestClick() {
    int x = AskInt("X (0..1919): ", 0, 1919);
    int y = AskInt("Y (0..1079): ", 0, 1079);
    Click({x, y});
    cout << "Клик отправлен. Проверьте, отреагировала ли игра.\n";
}

static void ModeBot() {
    uintptr_t addr = AskAddress();
    int need  = AskInt("Мин. кол-во наклеек (1-4): ", 1, 4);
    int delay = AskInt("Задержка перед подтверждением, мс (0 если баг ПД): ", 0, 10000);
    cout << "Бот запущен. Enter — стоп.\n";
    g_run = true;
    thread t([=] {
        while (g_run) {
            int v = 0;
            if (ReadInt(addr, v) && v >= need) {
                printf("Сработало: значение %d — покупаю\n", v);
                Click(kBuyLot);  Sleep(delay);
                Click(kConfirm); Sleep(600);
                Click(kClose);   Sleep(350);
                Click(kClose);   Sleep(600);
            }
            Sleep(1);
        }
    });
    WaitEnter(); g_run = false; t.join();
}

int main() {
    SetConsoleOutputCP(CP_UTF8);
    SetConsoleCP(CP_UTF8);
    if (!Connect()) { system("pause"); return 1; }
    for (;;) {
        cout << "\n1) Монитор значения  2) Тестовый клик  3) Бот  0) Выход\n";
        int m = AskInt("> ", 0, 3);
        if (m == 0) break;
        if (m == 1) ModeMonitor();
        if (m == 2) ModeTestClick();
        if (m == 3) ModeBot();
    }
    if (g_process) CloseHandle(g_process);
    return 0;
}
