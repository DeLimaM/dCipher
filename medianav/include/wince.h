/*
 * Minimal Win32 declarations shared by the Windows CE (MIPS) and desktop (x86-64, Wine) builds.
 *
 * Only what the programs use is declared, with the layouts of the Windows headers. Every function used on CE
 * must be exported by the unit's COREDLL.dll: the linker checks it against tools/coredll-528.txt.
 */
#ifndef WINCE_H
#define WINCE_H

#define WINAPI
#define CALLBACK
#define TRUE 1
#define FALSE 0
#define NULL ((void *)0)

typedef int BOOL;
typedef unsigned char BYTE;
typedef unsigned short WORD;
typedef unsigned int UINT;
typedef unsigned int DWORD;
typedef int LONG;
typedef __WCHAR_TYPE__ WCHAR;
typedef const WCHAR *LPCWSTR;
typedef WCHAR *LPWSTR;
typedef void *HANDLE;
typedef void *HWND;
typedef void *HDC;
typedef void *HINSTANCE;
typedef void *HBRUSH;
typedef void *HFONT;
typedef void *HPEN;
typedef void *HGDIOBJ;
typedef void *HICON;
typedef void *HCURSOR;
typedef void *HMENU;
typedef void *HKEY;
typedef void *HBITMAP;
typedef void *HMODULE;
typedef __UINTPTR_TYPE__ UINT_PTR;
typedef __INTPTR_TYPE__ LONG_PTR;
typedef UINT_PTR WPARAM;
typedef LONG_PTR LPARAM;
typedef LONG_PTR LRESULT;
typedef DWORD COLORREF;
typedef UINT_PTR SIZE_T;

typedef LRESULT(CALLBACK *WNDPROC)(HWND, UINT, WPARAM, LPARAM);
typedef LONG_PTR(WINAPI *FARPROC)(void);
typedef BOOL(CALLBACK *WNDENUMPROC)(HWND, LPARAM);

typedef struct {
    LONG left, top, right, bottom;
} RECT;

/* Serial port timeouts, in milliseconds: the same layout on CE and the desktop. */
typedef struct {
    DWORD ReadIntervalTimeout;
    DWORD ReadTotalTimeoutMultiplier;
    DWORD ReadTotalTimeoutConstant;
    DWORD WriteTotalTimeoutMultiplier;
    DWORD WriteTotalTimeoutConstant;
} COMMTIMEOUTS;

typedef struct {
    DWORD dwLowDateTime;
    DWORD dwHighDateTime;
} FILETIME;

/* Windows CE layout (winbase.h of CE 6.0): dwOID where the desktop has two reserved words, no 8.3 name. */
typedef struct {
    DWORD dwFileAttributes;
    FILETIME ftCreationTime;
    FILETIME ftLastAccessTime;
    FILETIME ftLastWriteTime;
    DWORD nFileSizeHigh;
    DWORD nFileSizeLow;
#ifdef UNDER_CE
    DWORD dwOID;
    WCHAR cFileName[260];
#else
    DWORD dwReserved0;
    DWORD dwReserved1;
    WCHAR cFileName[260];
    WCHAR cAlternateFileName[14];
#endif
} WIN32_FIND_DATAW;

typedef struct {
    DWORD dwOSVersionInfoSize;
    DWORD dwMajorVersion;
    DWORD dwMinorVersion;
    DWORD dwBuildNumber;
    DWORD dwPlatformId;
    WCHAR szCSDVersion[128];
} OSVERSIONINFOW;

typedef struct {
    DWORD dwLength;
    DWORD dwMemoryLoad;
    SIZE_T dwTotalPhys;
    SIZE_T dwAvailPhys;
    SIZE_T dwTotalPageFile;
    SIZE_T dwAvailPageFile;
    SIZE_T dwTotalVirtual;
    SIZE_T dwAvailVirtual;
} MEMORYSTATUS;

typedef struct {
    LONG x, y;
} POINT;

/* Size of a text on the screen. */
typedef struct {
    LONG cx, cy;
} SIZE;

typedef struct {
    WORD wYear, wMonth, wDayOfWeek, wDay, wHour, wMinute, wSecond, wMilliseconds;
} SYSTEMTIME;

typedef struct {
    DWORD LowPart;
    DWORD HighPart;
} ULARGE_INTEGER;

typedef struct {
    UINT style;
    WNDPROC lpfnWndProc;
    int cbClsExtra;
    int cbWndExtra;
    HINSTANCE hInstance;
    HICON hIcon;
    HCURSOR hCursor;
    HBRUSH hbrBackground;
    LPCWSTR lpszMenuName;
    LPCWSTR lpszClassName;
} WNDCLASSW;

typedef struct {
    HWND hwnd;
    UINT message;
    WPARAM wParam;
    LPARAM lParam;
    DWORD time;
    POINT pt;
} MSG;

typedef struct {
    HDC hdc;
    BOOL fErase;
    RECT rcPaint;
    BOOL fRestore;
    BOOL fIncUpdate;
    BYTE rgbReserved[32];
} PAINTSTRUCT;

typedef struct {
    LONG lfHeight;
    LONG lfWidth;
    LONG lfEscapement;
    LONG lfOrientation;
    LONG lfWeight;
    BYTE lfItalic;
    BYTE lfUnderline;
    BYTE lfStrikeOut;
    BYTE lfCharSet;
    BYTE lfOutPrecision;
    BYTE lfClipPrecision;
    BYTE lfQuality;
    BYTE lfPitchAndFamily;
    WCHAR lfFaceName[32];
} LOGFONTW;

/* BITMAPINFO of a 16-bit image described by three colour masks (BI_BITFIELDS). */
typedef struct {
    DWORD biSize;
    LONG biWidth;
    LONG biHeight;
    WORD biPlanes;
    WORD biBitCount;
    DWORD biCompression;
    DWORD biSizeImage;
    LONG biXPelsPerMeter;
    LONG biYPelsPerMeter;
    DWORD biClrUsed;
    DWORD biClrImportant;
    DWORD masks[3];
} BITMAPINFO565;

#define RGB(r, g, b) ((COLORREF)((BYTE)(r) | ((WORD)(BYTE)(g) << 8) | ((DWORD)(BYTE)(b) << 16)))
#define LOWORD(l) ((WORD)((UINT_PTR)(l) & 0xffff))
#define HIWORD(l) ((WORD)(((UINT_PTR)(l) >> 16) & 0xffff))
#define INVALID_HANDLE_VALUE ((HANDLE)(LONG_PTR)-1)
#define HWND_TOPMOST ((HWND)(LONG_PTR)-1)

#define WS_POPUP 0x80000000u
#define WS_VISIBLE 0x10000000u
#define WS_EX_TOPMOST 0x00000008u
#define WS_EX_NOACTIVATE 0x08000000u
#define SW_HIDE 0
#define SW_SHOW 5
#define SW_SHOWNA 8
#define SWP_NOSIZE 0x0001
#define SWP_NOMOVE 0x0002
#define SWP_NOZORDER 0x0004
#define SWP_NOACTIVATE 0x0010
#define GW_HWNDNEXT 2
#define GW_CHILD 5
#define GWL_STYLE (-16)
#define GWL_EXSTYLE (-20)
#define SM_CXSCREEN 0
#define SM_CYSCREEN 1
#define WM_DESTROY 0x0002
#define WM_ACTIVATE 0x0006
#define WM_SETFOCUS 0x0007
#define WM_KILLFOCUS 0x0008
#define WM_COPYDATA 0x004A
#define WM_KEYDOWN 0x0100
#define WM_KEYUP 0x0101
#define WM_PAINT 0x000F
#define WM_CLOSE 0x0010
#define WM_ERASEBKGND 0x0014
#define WM_QUIT 0x0012
#define WM_TIMER 0x0113
#define WM_LBUTTONDOWN 0x0201
#define TRANSPARENT 1
#define TA_LEFT 0
#define TA_RIGHT 2
#define TA_CENTER 6
#define TA_BASELINE 24
#define DT_LEFT 0x00
#define DT_TOP 0x00
#define DT_CENTER 0x01
#define DT_RIGHT 0x02
#define DT_VCENTER 0x04
#define DT_BOTTOM 0x08
#define DT_SINGLELINE 0x20
#define FW_NORMAL 400
#define PS_SOLID 0
#define NULL_BRUSH 5
#define NULL_PEN 8
#define FW_BOLD 700

#define GENERIC_READ 0x80000000u
#define GENERIC_WRITE 0x40000000u
#define FILE_SHARE_READ 1
#define FILE_SHARE_WRITE 2
#define CREATE_ALWAYS 2
#define OPEN_EXISTING 3
#define OPEN_ALWAYS 4
#define FILE_ATTRIBUTE_DIRECTORY 0x10
#define FILE_ATTRIBUTE_NORMAL 0x80
#define FILE_FLAG_NO_BUFFERING 0x20000000u
#define FILE_BEGIN 0
#define FILE_END 2
#define MEM_COMMIT 0x1000
#define MEM_RELEASE 0x8000
#define PAGE_READWRITE 0x04

#define HKEY_CURRENT_USER ((HKEY)(LONG_PTR)(LONG)0x80000001)
#define HKEY_LOCAL_MACHINE ((HKEY)(LONG_PTR)(LONG)0x80000002)
/* RegOpenKeyExW access mask: CE does not support it and asks for zero; the desktop needs KEY_READ. */
#ifdef UNDER_CE
#define REG_ACCESS 0
#else
#define REG_ACCESS 0x20019
#endif
#define REG_NONE 0
#define REG_SZ 1
#define REG_EXPAND_SZ 2
#define REG_BINARY 3
#define REG_DWORD 4
#define REG_MULTI_SZ 7
#define ERROR_SUCCESS 0
#define ERROR_FILE_NOT_FOUND 2
#define ERROR_ALREADY_EXISTS 183
#define INVALID_FILE_ATTRIBUTES 0xFFFFFFFFu
#define ERROR_NO_MORE_FILES 18
#define ERROR_MORE_DATA 234
#define ERROR_NO_MORE_ITEMS 259

#define HORZRES 8
#define VERTRES 10
#define BITSPIXEL 12
#define SRCCOPY 0x00CC0020u
#define BI_BITFIELDS 3
#define DIB_RGB_COLORS 0
#define CLR_INVALID 0xFFFFFFFFu
#define ETO_OPAQUE 0x0002
#define ANTIALIASED_QUALITY 4

WORD WINAPI RegisterClassW(const WNDCLASSW *);
HWND WINAPI CreateWindowExW(DWORD, LPCWSTR, LPCWSTR, DWORD, int, int, int, int, HWND, HMENU, HINSTANCE, void *);
BOOL WINAPI ShowWindow(HWND, int);
BOOL WINAPI UpdateWindow(HWND);
BOOL WINAPI DestroyWindow(HWND);
BOOL WINAPI SetForegroundWindow(HWND);
BOOL WINAPI GetMessageW(MSG *, HWND, UINT, UINT);
BOOL WINAPI TranslateMessage(const MSG *);
LRESULT WINAPI DispatchMessageW(const MSG *);
LRESULT WINAPI DefWindowProcW(HWND, UINT, WPARAM, LPARAM);
void WINAPI PostQuitMessage(int);
BOOL WINAPI InvalidateRect(HWND, const RECT *, BOOL);
UINT_PTR WINAPI SetTimer(HWND, UINT_PTR, UINT, void *);
BOOL WINAPI KillTimer(HWND, UINT_PTR);
int WINAPI GetSystemMetrics(int);
HDC WINAPI BeginPaint(HWND, PAINTSTRUCT *);
BOOL WINAPI EndPaint(HWND, const PAINTSTRUCT *);
int WINAPI FillRect(HDC, const RECT *, HBRUSH);
HBRUSH WINAPI CreateSolidBrush(COLORREF);
HFONT WINAPI CreateFontIndirectW(const LOGFONTW *);
HGDIOBJ WINAPI SelectObject(HDC, HGDIOBJ);
BOOL WINAPI DeleteObject(HGDIOBJ);
COLORREF WINAPI SetTextColor(HDC, COLORREF);
int WINAPI SetBkMode(HDC, int);
UINT WINAPI SetTextAlign(HDC, UINT);
int WINAPI IntersectClipRect(HDC, int, int, int, int);
int WINAPI SelectClipRgn(HDC, void *);
int WINAPI DrawTextW(HDC, LPCWSTR, int, RECT *, UINT);
HPEN WINAPI CreatePen(int, int, COLORREF);
HGDIOBJ WINAPI GetStockObject(int);
BOOL WINAPI Ellipse(HDC, int, int, int, int);
BOOL WINAPI Polygon(HDC, const POINT *, int);
BOOL WINAPI Polyline(HDC, const POINT *, int);
BOOL WINAPI MoveToEx(HDC, int, int, POINT *);
BOOL WINAPI LineTo(HDC, int, int);
void WINAPI GetLocalTime(SYSTEMTIME *);
HANDLE WINAPI CreateFileW(LPCWSTR, DWORD, DWORD, void *, DWORD, DWORD, HANDLE);
BOOL WINAPI WriteFile(HANDLE, const void *, DWORD, DWORD *, void *);
DWORD WINAPI SetFilePointer(HANDLE, LONG, LONG *, DWORD);
BOOL WINAPI FlushFileBuffers(HANDLE);
BOOL WINAPI CloseHandle(HANDLE);
DWORD WINAPI GetModuleFileNameW(HINSTANCE, LPWSTR, DWORD);
DWORD WINAPI GetTickCount(void);
BOOL WINAPI GetThreadTimes(HANDLE, FILETIME *, FILETIME *, FILETIME *, FILETIME *);
BOOL WINAPI SetThreadPriority(HANDLE, int);
#ifdef UNDER_CE /* kfuncs.h, winbase.h: a constant handle, and priorities from 0 (the highest) to 7 */
#define GetCurrentThread() ((HANDLE)65)
#define THREAD_PRIORITY_NORMAL 3
#define THREAD_PRIORITY_ABOVE_NORMAL 2
#else
#define GetCurrentThread() ((HANDLE)(LONG_PTR)-2)
#define THREAD_PRIORITY_NORMAL 0
#define THREAD_PRIORITY_ABOVE_NORMAL 1
#endif
DWORD WINAPI GetLastError(void);
BOOL WINAPI ReadFile(HANDLE, void *, DWORD, DWORD *, void *);
BOOL WINAPI SetCommTimeouts(HANDLE, COMMTIMEOUTS *);
DWORD WINAPI GetFileSize(HANDLE, DWORD *);
HANDLE WINAPI FindFirstFileW(LPCWSTR, WIN32_FIND_DATAW *);
BOOL WINAPI FindNextFileW(HANDLE, WIN32_FIND_DATAW *);
BOOL WINAPI FindClose(HANDLE);
void *WINAPI VirtualAlloc(void *, SIZE_T, DWORD, DWORD);
BOOL WINAPI VirtualFree(void *, SIZE_T, DWORD);
BOOL WINAPI GetVersionExW(OSVERSIONINFOW *);
void WINAPI GlobalMemoryStatus(MEMORYSTATUS *);
BOOL WINAPI CreateDirectoryW(LPCWSTR, void *);
BOOL WINAPI GetDiskFreeSpaceExW(LPCWSTR, ULARGE_INTEGER *, ULARGE_INTEGER *, ULARGE_INTEGER *);
HANDLE WINAPI CreateMutexW(void *, BOOL, LPCWSTR);
void WINAPI SetLastError(DWORD);
DWORD WINAPI GetFileAttributesW(LPCWSTR);
BOOL WINAPI PeekMessageW(MSG *, HWND, UINT, UINT, UINT);
LONG WINAPI RegOpenKeyExW(HKEY, LPCWSTR, DWORD, DWORD, HKEY *);
LONG WINAPI RegEnumKeyExW(HKEY, DWORD, LPWSTR, DWORD *, DWORD *, LPWSTR, DWORD *, FILETIME *);
LONG WINAPI RegEnumValueW(HKEY, DWORD, LPWSTR, DWORD *, DWORD *, DWORD *, BYTE *, DWORD *);
LONG WINAPI RegCloseKey(HKEY);
HDC WINAPI GetDC(HWND);
int WINAPI ReleaseDC(HWND, HDC);
int WINAPI ExtEscape(HDC, int, int, const char *, int, char *);
int WINAPI GetDeviceCaps(HDC, int);
HDC WINAPI CreateCompatibleDC(HDC);
HBITMAP WINAPI CreateCompatibleBitmap(HDC, int, int);
BOOL WINAPI DeleteDC(HDC);
BOOL WINAPI BitBlt(HDC, int, int, int, int, HDC, int, int, DWORD);
BOOL WINAPI ExtTextOutW(HDC, int, int, UINT, const RECT *, LPCWSTR, UINT, const int *);
BOOL WINAPI GetTextExtentExPointW(HDC, LPCWSTR, int, int, int *, int *, SIZE *);
BOOL WINAPI DeleteFileW(LPCWSTR);
BOOL WINAPI EnumWindows(WNDENUMPROC, LPARAM);
HWND WINAPI GetForegroundWindow(void);
HWND WINAPI WindowFromPoint(POINT);
HWND WINAPI FindWindowW(LPCWSTR, LPCWSTR);
HWND WINAPI GetWindow(HWND, UINT);
int WINAPI GetClassNameW(HWND, LPWSTR, int);
int WINAPI GetWindowTextW(HWND, LPWSTR, int);
BOOL WINAPI GetWindowRect(HWND, RECT *);
BOOL WINAPI IsWindowVisible(HWND);
DWORD WINAPI GetWindowThreadProcessId(HWND, DWORD *);
LONG WINAPI GetWindowLongW(HWND, int);
BOOL WINAPI SetWindowPos(HWND, HWND, int, int, int, int, UINT);
COLORREF WINAPI GetPixel(HDC, int, int);
HBITMAP WINAPI CreateDIBSection(HDC, const BITMAPINFO565 *, UINT, void **, HANDLE, DWORD);
int wsprintfW(LPWSTR, LPCWSTR, ...);
#ifdef UNDER_CE
/* clang 20 takes a MIPS COFF symbol that starts with 'L' for an assembler-local label and refuses it undefined:
 * the call goes through the import address table slot, which pelink defines as __imp_NAME. */
extern HMODULE(WINAPI *__imp_LoadLibraryW)(LPCWSTR);
#define LoadLibraryW(name) (__imp_LoadLibraryW(name))
#else
HMODULE WINAPI LoadLibraryW(LPCWSTR);
#endif
BOOL WINAPI FreeLibrary(HMODULE);
/* CE looks exports up by a UTF-16 name; the desktop only has the narrow GetProcAddress. */
#ifdef UNDER_CE
FARPROC WINAPI GetProcAddressW(HMODULE, LPCWSTR);
#else
FARPROC WINAPI GetProcAddress(HMODULE, const char *);
#endif

#endif
