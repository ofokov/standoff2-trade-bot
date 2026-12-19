#include <Windows.h> 
#include <wininet.h>
#include <tlhelp32.h>
#include <iostream>
#include <string>
#include <thread>
#include <atomic>
#include <vector>
#include <locale>

using namespace std;

HWND window = nullptr;
HANDLE process = nullptr;
RECT rect;
thread t_Catching;
atomic<bool> start{ true };

typedef LONG NTSTATUS;
#ifndef STATUS_SUCCESS
#define STATUS_SUCCESS ((NTSTATUS)0x00000000L)
#endif
typedef NTSTATUS(NTAPI* NtReadVirtualMemory_t)(HANDLE m1, PVOID m2, PVOID m3, SIZE_T m4, PSIZE_T m5);
NtReadVirtualMemory_t memRead = nullptr;
inline void InitNtFunctions() {
    if (memRead == nullptr) {
        HMODULE hNtdll = GetModuleHandleW(L"ntdll.dll");
        if (hNtdll) {
            memRead = (NtReadVirtualMemory_t)GetProcAddress(hNtdll, "NtReadVirtualMemory");
        }
    }
}

void connectEmulator() {
    vector<wstring> targetsWindow = { L"dnplayer.exe", L"HD-Player.exe" };
    vector<pair<HWND, HANDLE>> foundPairs;
    vector<wstring> windowNames;
    while (foundPairs.empty()) {
        cout << "Поиск окон эмуляторов. . ." << endl;
        for (const auto& target : targetsWindow) {
            HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
            PROCESSENTRY32W pe32 = { sizeof(pe32) };
            if (Process32FirstW(snapshot, &pe32)) {
                do {
                    if (_wcsicmp(pe32.szExeFile, target.c_str()) == 0) {
                        HWND hwnd = NULL;
                        while ((hwnd = FindWindowExW(NULL, hwnd, NULL, NULL)) != NULL) {
                            DWORD processId;
                            GetWindowThreadProcessId(hwnd, &processId);
                            if (processId == pe32.th32ProcessID && IsWindowVisible(hwnd)) {
                                wchar_t title[256];
                                GetWindowTextW(hwnd, title, 256);
                                wstring titleStr(title);
                                if (titleStr.empty()) continue;

                                HWND targetWindow = hwnd;
                                HWND child = FindWindowExW(hwnd, NULL, NULL, NULL);
                                if (child && IsWindowVisible(child)) {
                                    targetWindow = child;
                                }
                                vector<wstring> targetsProcess = { L"Ld9BoxHeadless.exe", L"HD-Player.exe" };
                                HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
                                PROCESSENTRY32W pe = { sizeof(pe) };
                                if (Process32FirstW(snap, &pe)) {
                                    do {
                                        for (const auto& targetProc : targetsProcess) {
                                            if (_wcsicmp(pe.szExeFile, targetProc.c_str()) == 0) {
                                                HANDLE proc = OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, FALSE, pe.th32ProcessID);
                                                if (proc) {
                                                    foundPairs.push_back({ targetWindow, proc });
                                                    windowNames.push_back(titleStr);
                                                }
                                                break;
                                            }
                                        }
                                    } while (Process32NextW(snap, &pe));
                                }
                                CloseHandle(snap);
                            }
                        }
                    }
                } while (Process32NextW(snapshot, &pe32));
            }
            CloseHandle(snapshot);
        }
        if (!foundPairs.empty()) {
            vector<pair<HWND, HANDLE>> uniquePairs;
            vector<wstring> uniqueNames;
            vector<HWND> seenHWNDs;
            for (size_t i = 0; i < foundPairs.size(); i++) {
                if (find(seenHWNDs.begin(), seenHWNDs.end(), foundPairs[i].first) == seenHWNDs.end()) {
                    seenHWNDs.push_back(foundPairs[i].first);
                    uniquePairs.push_back(foundPairs[i]);
                    uniqueNames.push_back(windowNames[i]);
                }
            }



            if (uniquePairs.size() == 1) {
                system("cls");
                window = uniquePairs[0].first;
                process = uniquePairs[0].second;
                wcout << L"Захвачено окно: " << uniqueNames[0] << endl;
            }
            else {
                system("cls");
                cout << "Найдено несколько окон эмуляторов:\n";
                for (size_t i = 0; i < uniquePairs.size(); i++) {
                    wcout << i + 1 << L") " << uniqueNames[i] << endl;
                }
                int choice;
                cout << "Выберите окно для захвата (1-" << uniquePairs.size() << "): ";
                cin >> choice;
                if (choice >= 1 && choice <= uniquePairs.size()) {
                    window = uniquePairs[choice - 1].first;
                    process = uniquePairs[choice - 1].second;
                    wcout << L"Захвачено окно: " << uniqueNames[choice - 1] << endl;
                }
                else {
                    cout << "Неверный выбор, используется первое окно.\n";
                    window = uniquePairs[0].first;
                    process = uniquePairs[0].second;
                    wcout << L"Захвачено окно: 1) " << uniqueNames[0] << endl;
                }
            }
            return;
        }

        Sleep(1000);
        system("cls");
    }
}

void click(int x, int y) {
    GetClientRect(window, &rect);
    LPARAM coord = MAKELPARAM((x * rect.right / 1920), (y * rect.bottom / 1080));
    PostMessage(window, WM_LBUTTONDOWN, MK_LBUTTON, coord);
    PostMessage(window, WM_LBUTTONUP, 0, coord);
}

void CatchingStickers(HANDLE proc, uintptr_t address, int stickers, int delay) {
    cout << "Программа запущена.\n";
    cout << "Нажмите Enter, чтобы остановить программу...\n";
    int value = 0;
    SIZE_T read = 0;
    while (start) {
        if (memRead(proc, (PVOID)address, &value, sizeof(value), &read) == STATUS_SUCCESS && read == sizeof(value) && value >= stickers) {

            click(1719, 453);
            Sleep(delay);
            click(951, 724);
            Sleep(600);
            click(705, 377);
            Sleep(350);
            click(705, 377);
            Sleep(600);
        }

    }

}


int main()
{
    setlocale(LC_ALL, "Russian");
    InitNtFunctions();

    if (memRead == nullptr) {
        cout << "NtReadVirtualMemory не найден\n";
        return 1;
    }

    connectEmulator();

    if (process == nullptr) {
        cout << "Не удалось открыть процесс эмулятора\n";
        return 1;
    }

    uintptr_t address;
    int stickers;
    int delay;

    cout << "Введите адрес лота: ";
    cin >> hex >> address;

    cout << "Введите мин. кол-во наклеек(1, 2, 3, 4): ";
    cin >> stickers;

    cout << "Введите задержку покупки скина (0 если баг пд): ";
    cin >> delay;

    start.store(true);
    t_Catching = thread(CatchingStickers, process, address, stickers, delay);
    cin.get();
    start.store(false);
    t_Catching.join();
    if (process) CloseHandle(process);
    return 0;
}