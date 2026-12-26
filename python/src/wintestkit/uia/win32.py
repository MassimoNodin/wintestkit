# pyright: basic
"""ctypes declarations for the Win32 APIs WinTestKit needs (no pywin32 dependency)."""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import subprocess
import time
from collections.abc import Collection, Generator
from ctypes import wintypes
from typing import Any

from wintestkit.uia.element import Rect
from wintestkit.uia.native_window import RawWindow

log = logging.getLogger("wintestkit.uia.win32")

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
imm32 = ctypes.WinDLL("imm32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
dwmapi.DwmGetWindowAttribute.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

# -- basic types ---------------------------------------------------------------------------------

HANDLE = wintypes.HANDLE
HWND = wintypes.HWND
LRESULT = ctypes.c_ssize_t
WPARAM = wintypes.WPARAM
LPARAM = wintypes.LPARAM
ULONG_PTR = ctypes.c_size_t
POINT = wintypes.POINT
RECT = wintypes.RECT
MSG = wintypes.MSG

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, wintypes.UINT, WPARAM, LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, LPARAM)

# -- constants -----------------------------------------------------------------------------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_PACKET = 0xE7  # the key that carries a character typed with KEYEVENTF_UNICODE

SM_CXDRAG = 68
SM_CYDRAG = 69
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

GW_HWNDPREV = 3
GW_HWNDNEXT = 2
GW_CHILD = 5
GW_OWNER = 4
GA_PARENT = 1
GA_ROOT = 2
GWL_STYLE = -16
WM_GETTEXT = 0x000D
SMTO_ABORTIFHUNG = 0x0002
WM_NULL = 0x0000
DWMWA_CLOAKED = 14
SW_RESTORE = 9
SW_SHOWNOACTIVATE = 4
ASFW_ANY = 0xFFFFFFFF

PROCESS_TERMINATE = 0x0001
ERROR_ACCESS_DENIED = 5
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
TH32CS_SNAPPROCESS = 0x00000002
TOKEN_QUERY = 0x0008
TOKEN_DUPLICATE = 0x0002
#: Assign primary, duplicate, query, adjust default, adjust session id: what the start needs.
TOKEN_START_PROCESS = 0x018B
SECURITY_IMPERSONATION = 2
TOKEN_PRIMARY = 1
CREATE_UNICODE_ENVIRONMENT = 0x00000400
TOKEN_ELEVATION_CLASS = 20
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
STILL_ACTIVE = 259
SEE_MASK_NOCLOSEPROCESS = 0x00000040
SEE_MASK_NOASYNC = 0x00000100
SEE_MASK_FLAG_NO_UI = 0x00000400
SW_SHOWNORMAL = 1
ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183
ERROR_ELEVATION_REQUIRED = 740
ERROR_CANCELLED = 1223
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
DIB_RGB_COLORS = 0
BI_RGB = 0

WM_PAINT = 0x000F
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUIT = 0x0012
WM_TIMER = 0x0113
WM_APP = 0x8000

WS_POPUP = 0x80000000
WS_CHILD = 0x40000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_COLORKEY = 0x1
ULW_COLORKEY = 0x1
ULW_ALPHA = 0x2
AC_SRC_ALPHA = 0x1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_HIDEWINDOW = 0x0080
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
GWL_EXSTYLE = -20
SW_HIDE = 0

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
PM_REMOVE = 0x0001

DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
MONITOR_DEFAULTTONEAREST = 2
MDT_EFFECTIVE_DPI = 0
USER_DEFAULT_SCREEN_DPI = 96

BKMODE_TRANSPARENT = 1
FW_NORMAL = 400
FW_SEMIBOLD = 600
DEFAULT_CHARSET = 1
CLEARTYPE_QUALITY = 5

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LWIN = 0x5B

# -- structures ----------------------------------------------------------------------------------


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC),
        ("fErase", wintypes.BOOL),
        ("rcPaint", RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", wintypes.BYTE * 32),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", wintypes.BYTE),
        ("BlendFlags", wintypes.BYTE),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", wintypes.BYTE),
    ]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ULONG_PTR),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


# -- function declarations -----------------------------------------------------------------------


def _declare(dll: Any, name: str, restype: Any, *argtypes: Any) -> Any:
    func = getattr(dll, name)
    func.restype = restype
    func.argtypes = list(argtypes)
    return func


_B, _U, _I, _D, _P = wintypes.BOOL, wintypes.UINT, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p
_S = wintypes.LPCWSTR

# user32
SendInput = _declare(user32, "SendInput", _U, _U, ctypes.POINTER(INPUT), _I)
GetCursorPos = _declare(user32, "GetCursorPos", _B, ctypes.POINTER(POINT))
SetCursorPos = _declare(user32, "SetCursorPos", _B, _I, _I)
GetSystemMetrics = _declare(user32, "GetSystemMetrics", _I, _I)
GetForegroundWindow = _declare(user32, "GetForegroundWindow", HWND)
GetShellWindow = _declare(user32, "GetShellWindow", HWND)
GetLastInputInfo = _declare(user32, "GetLastInputInfo", _B, ctypes.POINTER(LASTINPUTINFO))
GetLastActivePopup = _declare(user32, "GetLastActivePopup", HWND, HWND)
WindowFromPoint = _declare(user32, "WindowFromPoint", HWND, POINT)
SetForegroundWindow = _declare(user32, "SetForegroundWindow", _B, HWND)
AllowSetForegroundWindow = _declare(user32, "AllowSetForegroundWindow", _B, _D)
ShowWindow = _declare(user32, "ShowWindow", _B, HWND, _I)
IsWindow = _declare(user32, "IsWindow", _B, HWND)
IsWindowUnicode = _declare(user32, "IsWindowUnicode", _B, HWND)
IsWindowVisible = _declare(user32, "IsWindowVisible", _B, HWND)
GetAncestor = _declare(user32, "GetAncestor", HWND, HWND, _U)
GetWindow = _declare(user32, "GetWindow", HWND, HWND, _U)
GetWindowThreadProcessId = _declare(
    user32, "GetWindowThreadProcessId", _D, HWND, ctypes.POINTER(_D)
)
EnumWindows = _declare(user32, "EnumWindows", _B, WNDENUMPROC, LPARAM)
EnumChildWindows = _declare(user32, "EnumChildWindows", _B, HWND, WNDENUMPROC, LPARAM)
GetClassNameW = _declare(user32, "GetClassNameW", _I, HWND, wintypes.LPWSTR, _I)
GetWindowTextW = _declare(user32, "GetWindowTextW", _I, HWND, wintypes.LPWSTR, _I)
IsIconic = _declare(user32, "IsIconic", _B, HWND)
IsZoomed = _declare(user32, "IsZoomed", _B, HWND)
GetAsyncKeyState = _declare(user32, "GetAsyncKeyState", wintypes.SHORT, _I)
GetKeyState = _declare(user32, "GetKeyState", ctypes.c_short, _I)
MapVirtualKeyW = _declare(user32, "MapVirtualKeyW", _U, _U, _U)
VkKeyScanW = _declare(user32, "VkKeyScanW", wintypes.SHORT, wintypes.WCHAR)
OpenInputDesktop = _declare(user32, "OpenInputDesktop", HANDLE, _D, _B, _D)
CloseDesktop = _declare(user32, "CloseDesktop", _B, HANDLE)
GetUserObjectInformationW = _declare(
    user32, "GetUserObjectInformationW", _B, HANDLE, _I, _P, _D, ctypes.POINTER(_D)
)
SetProcessDpiAwarenessContext = _declare(user32, "SetProcessDpiAwarenessContext", _B, _P)
SetThreadDpiAwarenessContext = _declare(user32, "SetThreadDpiAwarenessContext", _P, _P)
GetWindowDpiAwarenessContext = _declare(user32, "GetWindowDpiAwarenessContext", _P, HWND)
GetDpiForWindow = _declare(user32, "GetDpiForWindow", _U, HWND)
GetDpiForSystem = _declare(user32, "GetDpiForSystem", _U)
SetWindowsHookExW = _declare(
    user32, "SetWindowsHookExW", HANDLE, _I, HOOKPROC, wintypes.HINSTANCE, _D
)
UnhookWindowsHookEx = _declare(user32, "UnhookWindowsHookEx", _B, HANDLE)
CallNextHookEx = _declare(user32, "CallNextHookEx", LRESULT, HANDLE, _I, WPARAM, LPARAM)
GetMessageW = _declare(user32, "GetMessageW", _I, ctypes.POINTER(MSG), HWND, _U, _U)
PeekMessageW = _declare(user32, "PeekMessageW", _B, ctypes.POINTER(MSG), HWND, _U, _U, _U)
TranslateMessage = _declare(user32, "TranslateMessage", _B, ctypes.POINTER(MSG))
DispatchMessageW = _declare(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(MSG))
PostMessageW = _declare(user32, "PostMessageW", _B, HWND, _U, WPARAM, LPARAM)
PostThreadMessageW = _declare(user32, "PostThreadMessageW", _B, _D, _U, WPARAM, LPARAM)
CreateWindowExW = _declare(
    user32,
    "CreateWindowExW",
    HWND,
    _D,
    _S,
    _S,
    _D,
    _I,
    _I,
    _I,
    _I,
    HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    _P,
)
DestroyWindow = _declare(user32, "DestroyWindow", _B, HWND)
RegisterClassExW = _declare(user32, "RegisterClassExW", wintypes.ATOM, ctypes.POINTER(WNDCLASSEXW))
UnregisterClassW = _declare(user32, "UnregisterClassW", _B, _S, wintypes.HINSTANCE)
DefWindowProcW = _declare(user32, "DefWindowProcW", LRESULT, HWND, _U, WPARAM, LPARAM)
SetLayeredWindowAttributes = _declare(
    user32, "SetLayeredWindowAttributes", _B, HWND, _D, wintypes.BYTE, _D
)
UpdateLayeredWindow = _declare(
    user32,
    "UpdateLayeredWindow",
    _B,
    HWND,
    wintypes.HDC,
    ctypes.POINTER(POINT),
    ctypes.POINTER(wintypes.SIZE),
    wintypes.HDC,
    ctypes.POINTER(POINT),
    wintypes.COLORREF,
    _P,
    _D,
)
SetWindowPos = _declare(user32, "SetWindowPos", _B, HWND, HWND, _I, _I, _I, _I, _U)
SetTimer = _declare(user32, "SetTimer", ctypes.c_size_t, HWND, ctypes.c_size_t, _U, _P)
MonitorFromWindow = _declare(user32, "MonitorFromWindow", HANDLE, HWND, _D)
GetMonitorInfoW = _declare(user32, "GetMonitorInfoW", _B, HANDLE, ctypes.POINTER(MONITORINFO))
GetWindowLongW = _declare(user32, "GetWindowLongW", ctypes.c_long, HWND, _I)
InvalidateRect = _declare(user32, "InvalidateRect", _B, HWND, ctypes.POINTER(RECT), _B)
BeginPaint = _declare(user32, "BeginPaint", wintypes.HDC, HWND, ctypes.POINTER(PAINTSTRUCT))
EndPaint = _declare(user32, "EndPaint", _B, HWND, ctypes.POINTER(PAINTSTRUCT))
FillRect = _declare(user32, "FillRect", _I, wintypes.HDC, ctypes.POINTER(RECT), wintypes.HBRUSH)
GetDC = _declare(user32, "GetDC", wintypes.HDC, HWND)
ReleaseDC = _declare(user32, "ReleaseDC", _I, HWND, wintypes.HDC)
GetClientRect = _declare(user32, "GetClientRect", _B, HWND, ctypes.POINTER(RECT))
GetWindowRect = _declare(user32, "GetWindowRect", _B, HWND, ctypes.POINTER(RECT))
IsWindowEnabled = _declare(user32, "IsWindowEnabled", _B, HWND)
GetDlgCtrlID = _declare(user32, "GetDlgCtrlID", _I, HWND)
GetDesktopWindow = _declare(user32, "GetDesktopWindow", HWND)
SendMessageTimeoutW = _declare(
    user32,
    "SendMessageTimeoutW",
    LRESULT,
    HWND,
    _U,
    WPARAM,
    _P,
    _U,
    _U,
    ctypes.POINTER(ctypes.c_size_t),
)
AttachThreadInput = _declare(user32, "AttachThreadInput", _B, _D, _D, _B)
BringWindowToTop = _declare(user32, "BringWindowToTop", _B, HWND)
PostQuitMessage = _declare(user32, "PostQuitMessage", None, _I)
LoadCursorW = _declare(user32, "LoadCursorW", wintypes.HANDLE, wintypes.HINSTANCE, _P)

# gdi32
CreateSolidBrush = _declare(gdi32, "CreateSolidBrush", wintypes.HBRUSH, wintypes.COLORREF)
DeleteObject = _declare(gdi32, "DeleteObject", _B, wintypes.HGDIOBJ)
CreateCompatibleDC = _declare(gdi32, "CreateCompatibleDC", wintypes.HDC, wintypes.HDC)
CreateCompatibleBitmap = _declare(
    gdi32, "CreateCompatibleBitmap", wintypes.HBITMAP, wintypes.HDC, _I, _I
)
SelectObject = _declare(gdi32, "SelectObject", wintypes.HGDIOBJ, wintypes.HDC, wintypes.HGDIOBJ)
BitBlt = _declare(gdi32, "BitBlt", _B, wintypes.HDC, _I, _I, _I, _I, wintypes.HDC, _I, _I, _D)
GetDIBits = _declare(
    gdi32,
    "GetDIBits",
    _I,
    wintypes.HDC,
    wintypes.HBITMAP,
    _U,
    _U,
    _P,
    ctypes.POINTER(BITMAPINFOHEADER),
    _U,
)
CreateDIBSection = _declare(
    gdi32,
    "CreateDIBSection",
    wintypes.HBITMAP,
    wintypes.HDC,
    ctypes.POINTER(BITMAPINFOHEADER),
    _U,
    ctypes.POINTER(ctypes.c_void_p),
    HANDLE,
    _D,
)
GdiFlush = _declare(gdi32, "GdiFlush", _B)
DeleteDC = _declare(gdi32, "DeleteDC", _B, wintypes.HDC)
CreateFontW = _declare(
    gdi32, "CreateFontW", wintypes.HFONT, _I, _I, _I, _I, _I, *([_D] * 8), wintypes.LPCWSTR
)
GetTextExtentPoint32W = _declare(
    gdi32, "GetTextExtentPoint32W", _B, wintypes.HDC, _S, _I, ctypes.POINTER(wintypes.SIZE)
)
SetBkMode = _declare(gdi32, "SetBkMode", _I, wintypes.HDC, _I)
SetTextColor = _declare(gdi32, "SetTextColor", wintypes.COLORREF, wintypes.HDC, wintypes.COLORREF)
TextOutW = _declare(gdi32, "TextOutW", _B, wintypes.HDC, _I, _I, _S, _I)

# imm32
ImmDisableIME = _declare(imm32, "ImmDisableIME", _B, _D)

# kernel32
GetTickCount = _declare(kernel32, "GetTickCount", _D)
GetCurrentThreadId = _declare(kernel32, "GetCurrentThreadId", _D)
OpenProcess = _declare(kernel32, "OpenProcess", HANDLE, _D, _B, _D)
GetProcessTimes = _declare(
    kernel32, "GetProcessTimes", _B, HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)
)
CloseHandle = _declare(kernel32, "CloseHandle", _B, HANDLE)
WaitForSingleObject = _declare(kernel32, "WaitForSingleObject", _D, HANDLE, _D)
GetExitCodeProcess = _declare(kernel32, "GetExitCodeProcess", _B, HANDLE, ctypes.POINTER(_D))
TerminateProcess = _declare(kernel32, "TerminateProcess", _B, HANDLE, _U)
CreateToolhelp32Snapshot = _declare(kernel32, "CreateToolhelp32Snapshot", HANDLE, _D, _D)
Process32FirstW = _declare(kernel32, "Process32FirstW", _B, HANDLE, ctypes.POINTER(PROCESSENTRY32W))
Process32NextW = _declare(kernel32, "Process32NextW", _B, HANDLE, ctypes.POINTER(PROCESSENTRY32W))
K32EnumProcesses = _declare(
    kernel32, "K32EnumProcesses", _B, ctypes.POINTER(_D), _D, ctypes.POINTER(_D)
)
QueryFullProcessImageNameW = _declare(
    kernel32, "QueryFullProcessImageNameW", _B, HANDLE, _D, wintypes.LPWSTR, ctypes.POINTER(_D)
)
ProcessIdToSessionId = _declare(kernel32, "ProcessIdToSessionId", _B, _D, ctypes.POINTER(_D))
GetModuleHandleW = _declare(kernel32, "GetModuleHandleW", wintypes.HMODULE, _S)
GetProcessId = _declare(kernel32, "GetProcessId", _D, HANDLE)
CreateMutexW = _declare(kernel32, "CreateMutexW", HANDLE, _P, _B, _S)

# shell32
ShellExecuteExW = _declare(shell32, "ShellExecuteExW", _B, ctypes.POINTER(SHELLEXECUTEINFOW))

# user32 (continued)
WaitForInputIdle = _declare(user32, "WaitForInputIdle", _D, HANDLE, _D)

# advapi32
OpenProcessToken = _declare(advapi32, "OpenProcessToken", _B, HANDLE, _D, ctypes.POINTER(HANDLE))
GetTokenInformation = _declare(
    advapi32, "GetTokenInformation", _B, HANDLE, _I, _P, _D, ctypes.POINTER(_D)
)
DuplicateTokenEx = _declare(
    advapi32, "DuplicateTokenEx", _B, HANDLE, _D, _P, _I, _I, ctypes.POINTER(HANDLE)
)
CreateProcessWithTokenW = _declare(
    advapi32,
    "CreateProcessWithTokenW",
    _B,
    HANDLE,
    _D,
    _S,
    wintypes.LPWSTR,
    _D,
    _P,
    _S,
    ctypes.POINTER(STARTUPINFOW),
    ctypes.POINTER(PROCESS_INFORMATION),
)

# -- helpers -------------------------------------------------------------------------------------


def process_image_name(pid: int) -> str | None:
    """Return the executable name for one process, or None if unavailable."""
    handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if not QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return os.path.basename(buffer.value) or None
    finally:
        CloseHandle(handle)


#: How long the names of running processes are used again, and when they were read.
_PROCESS_NAMES_SECONDS = 1.0
#: Up to this many new processes are cheaper to name one by one (0.03 ms each).
_PROCESSES_READ_ALONE = 32
_processes_read: tuple[float, list[tuple[int, str]]] = (float("-inf"), [])


def list_processes() -> list[tuple[int, str]]:
    """Return ``(pid, exe name)`` for every running process.

    Every lookup of a control asks for this, and reading the names is slow (10 ms) where reading
    the ids is not (0.3 ms). So the names are kept for a second, and only the names of the few
    processes that started since are read. Windows lists processes in the order they started, so
    one that got the id of another that ended is noticed too: it is not in the same place.
    """
    global _processes_read
    now = time.monotonic()
    read, known = _processes_read
    if now - read < _PROCESS_NAMES_SECONDS:
        running = _still_running(known, _process_ids())
        if running:
            _processes_read = (read, running)
            return list(running)
    found = _read_processes()
    _processes_read = (now, found)
    return list(found)


def _still_running(known: list[tuple[int, str]], pids: list[int]) -> list[tuple[int, str]] | None:
    """The processes ``pids`` with their names, those in ``known`` as they were read before.

    ``None`` when so many are new, or one of them is so protected, that they must all be read.
    """
    places = {pid: place for place, (pid, _) in enumerate(known)}
    found: list[tuple[int, str]] = []
    last = -1
    started = 0
    for pid in pids:
        place = places.get(pid, -1)
        if place > last:
            found.append(known[place])
            last = place
            continue
        started += 1
        name = process_image_name(pid) if started <= _PROCESSES_READ_ALONE else None
        if name is None:
            return None
        found.append((pid, name))
    return found


def _process_ids() -> list[int]:
    """The ids of the running processes, in the order they started."""
    size = 1024
    while True:
        ids = (wintypes.DWORD * size)()
        used = wintypes.DWORD()
        if not K32EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(used)):
            return []
        count = used.value // ctypes.sizeof(wintypes.DWORD)
        if count < size:
            return ids[:count]
        size *= 2


def _read_processes() -> list[tuple[int, str]]:
    snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot is None or snapshot == INVALID_HANDLE_VALUE:
        return []
    processes: list[tuple[int, str]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            processes.append((int(entry.th32ProcessID), entry.szExeFile))
            ok = Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        CloseHandle(snapshot)
    return processes


def foreground_window_for_process(process_id: int) -> int | None:
    """Return the foreground window only if its owner is this process or an ancestor."""
    hwnd = GetForegroundWindow()
    return int(hwnd) if hwnd and window_pid(hwnd) in _ancestry(process_id) else None


def host_window(process_id: int) -> int | None:
    """The main window of the program that this process belongs to.

    That is the nearest ancestor with a window, or the process itself. Of several windows only the
    foreground one is known to be the right one.
    """
    for owner in _ancestry(process_id):
        windows = [hwnd for hwnd in top_level_windows({owner}) if window_text(hwnd)]
        if windows:
            foreground = int(GetForegroundWindow() or 0)
            if foreground in windows:
                return foreground
            return windows[0] if len(windows) == 1 else None
    return None


def started_by(processes: Collection[int], since: float = 0.0) -> dict[int, str]:
    """The running processes that ``processes`` started, and those that these started, with their
    names. The starters may have ended. ``since`` (Unix seconds) leaves out older processes, whose
    parent only had the same id."""
    if not processes:
        return {}
    parents = _parents()
    found: set[int] = set()
    grew = True
    while grew:
        grew = False
        for pid, parent in parents.items():
            if pid in found or pid in processes or not (parent in processes or parent in found):
                continue
            created = process_creation_time(pid)
            if created is not None and created >= since:
                found.add(pid)
                grew = True
    names = dict(list_processes()) if found else {}
    return {pid: names[pid] for pid in sorted(found) if pid in names}


def _parents() -> dict[int, int]:
    """Each running process with the id of the one that started it; empty when unreadable."""
    snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot is None or snapshot == INVALID_HANDLE_VALUE:
        return {}
    parents: dict[int, int] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        available = Process32FirstW(snapshot, ctypes.byref(entry))
        while available:
            parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            available = Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        CloseHandle(snapshot)
    return parents


def _ancestry(process_id: int) -> list[int]:
    """The running process, its parent, and so on; empty when that cannot be read."""
    parents = _parents()
    found: list[int] = []
    while process_id in parents and process_id not in found:
        found.append(process_id)
        process_id = parents[process_id]
    return found


def pids_by_name(exe: str) -> list[int]:
    """PIDs of processes whose exe name equals ``exe`` (case-insensitive)."""
    wanted = exe.lower()
    return [pid for pid, name in list_processes() if name.lower() == wanted]


def _child_window_pids(hwnd: int, exclude: int) -> list[int]:
    """Processes owning child windows of ``hwnd`` (other than ``exclude``), in discovery order."""
    found: list[int] = []

    @WNDENUMPROC
    def callback(child: Any, _lparam: Any) -> bool:
        pid = window_pid(child)
        if pid != exclude and pid not in found:
            found.append(pid)
        return True

    EnumChildWindows(hwnd, callback, 0)
    return found


def window_shows(hwnd: int, process_id: int) -> bool:
    """Whether a top-level window is one of this process.

    A Store app draws inside an ``ApplicationFrameWindow``, which Windows owns through
    ``ApplicationFrameHost.exe``: that frame counts as the window of the app it holds.
    """
    return window_pid(hwnd) == process_id or (
        window_class_name(hwnd) == "ApplicationFrameWindow"
        and process_id in _child_window_pids(hwnd, 0)
    )


def windowed_processes() -> list[tuple[str, list[int], str]]:
    """Running applications that show a window: ``(exe name, pids, first window title)``.

    UWP apps live behind an ``ApplicationFrameWindow`` owned by ``ApplicationFrameHost.exe``; their
    real process is the owner of a child window, so that one is reported instead.
    """
    names = dict(list_processes())
    found: dict[str, tuple[list[int], str]] = {}
    for hwnd in top_level_windows():
        title = window_text(hwnd)
        if not title:
            continue
        owner = window_pid(hwnd)
        pids = [owner]
        if window_class_name(hwnd) == "ApplicationFrameWindow":
            pids = _child_window_pids(hwnd, owner) or pids
        for pid in pids:
            name = names.get(pid)
            if not name or name.lower() == "applicationframehost.exe":
                continue
            entry = found.setdefault(name, ([], title))
            if pid not in entry[0]:
                entry[0].append(pid)
    return sorted(
        ((name, sorted(pids), title) for name, (pids, title) in found.items()),
        key=lambda item: item[0].lower(),
    )


def window_framework(hwnd: int) -> str | None:
    """``wpf`` or ``winforms`` for a window made with that toolkit, told by its class name."""
    name = window_class_name(hwnd)
    if name.startswith("HwndWrapper["):
        return "wpf"
    if name.startswith("WindowsForms10."):
        return "winforms"
    return None


def process_frameworks() -> dict[int, str]:
    """The processes with a visible WPF or WinForms window: ``wpf`` or ``winforms`` by process id.

    A process with windows of both counts as WPF.
    """
    found: dict[int, str] = {}
    for hwnd in top_level_windows():
        framework = window_framework(hwnd)
        if framework is not None and found.get(window_pid(hwnd)) != "wpf":
            found[window_pid(hwnd)] = framework
    return found


def process_session(pid: int) -> int | None:
    """The Windows session a process runs in, or ``None`` when it cannot be read."""
    session = wintypes.DWORD(0)
    if not ProcessIdToSessionId(pid, ctypes.byref(session)):
        return None
    return int(session.value)


def running_processes() -> list[tuple[str, list[int], str]]:
    """Every application of the current session: ``(exe name, pids, first window title)``.

    Applications with a window come as :func:`windowed_processes` gives them. Processes without
    one, such as a helper an application starts hidden, follow with an empty title; only those
    in this process's session are listed, so services and other users' programs stay out.
    """
    windowed = windowed_processes()
    listed = {name.lower() for name, _pids, _title in windowed}
    session = process_session(os.getpid())
    background: dict[str, list[int]] = {}
    for pid, name in list_processes():
        # The UWP frame host stands in for other apps; windowed_processes leaves it out too.
        if pid in (0, 4) or not name or name.lower() in listed | {"applicationframehost.exe"}:
            continue
        if session is None or process_session(pid) != session:
            continue
        background.setdefault(name, []).append(pid)
    return sorted(
        [*windowed, *((name, sorted(pids), "") for name, pids in background.items())],
        key=lambda item: item[0].lower(),
    )


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def seconds_since_input() -> float:
    """How long ago the mouse or the keyboard was last used, in any program."""
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return float((GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


def has_attention(processes: Collection[int]) -> bool:
    """Whether the active window or the one under the mouse belongs to any of these processes."""
    if window_pid(GetForegroundWindow()) in processes:
        return True
    point = POINT()
    if not GetCursorPos(ctypes.byref(point)):
        return False
    return window_pid(WindowFromPoint(point)) in processes


def foreground_thread() -> int:
    """The thread that gets the keys typed now, or 0 when no window is in front."""
    window = GetForegroundWindow()
    return int(GetWindowThreadProcessId(window, None)) if window else 0


@contextlib.contextmanager
def shared_key_state() -> Generator[int]:
    """Let ``GetKeyState`` show which keys the window in front has read so far, for the block.

    Gives that window's thread, or 0 when it can't be done and ``GetKeyState`` tells nothing.
    """
    window = GetForegroundWindow()
    mine, theirs = GetCurrentThreadId(), foreground_thread()
    # Sharing the input queue of a window that hangs would make this process hang too.
    possible = theirs not in (0, mine) and not is_hung_window(window)
    attached = possible and bool(AttachThreadInput(mine, theirs, True))
    try:
        yield theirs if attached else 0
    finally:
        if attached:
            AttachThreadInput(mine, theirs, False)


def is_hung_window(hwnd: int) -> bool:
    """Ask Windows whether a window's UI thread has stopped processing messages."""
    user32.IsHungAppWindow.argtypes = [wintypes.HWND]
    user32.IsHungAppWindow.restype = wintypes.BOOL
    return bool(user32.IsHungAppWindow(hwnd))


def top_level_windows(pid_set: set[int] | None = None, visible_only: bool = True) -> list[int]:
    """HWNDs of top-level windows in z-order (topmost first), optionally filtered by process."""
    found: list[int] = []

    @WNDENUMPROC
    def callback(hwnd: Any, _lparam: Any) -> bool:
        if visible_only and not IsWindowVisible(hwnd):
            return True
        matches = pid_set is None or window_pid(hwnd) in pid_set
        if not matches and window_class_name(hwnd) == "ApplicationFrameWindow":

            @WNDENUMPROC
            def child_callback(child: Any, _child_lparam: Any) -> bool:
                nonlocal matches
                if pid_set is not None and window_pid(child) in pid_set:
                    matches = True
                    return False
                return True

            EnumChildWindows(hwnd, child_callback, 0)
        if matches:
            found.append(int(hwnd))
        return True

    EnumWindows(callback, 0)
    return found


def is_cloaked(hwnd: int) -> bool:
    """Whether DWM hides a visible window (shell helpers, windows on other virtual desktops)."""
    cloaked = wintypes.DWORD(0)
    failed = dwmapi.DwmGetWindowAttribute(
        hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
    )
    return not failed and bool(cloaked.value)


def desktop_windows() -> list[int]:
    """The desktop's top-level windows in z-order: the ones UI Automation lists under its root.

    Matches the children of the UIA root element without asking UIA. Its enumeration also visits
    every hidden window of every process, so one slow UIA provider (a game launcher, a peripheral
    overlay) makes it take seconds.
    """
    return [hwnd for hwnd in top_level_windows() if not is_cloaked(hwnd)]


def root_window(hwnd: int) -> int:
    """The top-level ancestor of ``hwnd`` (the window itself if it is top level)."""
    return int(GetAncestor(hwnd, GA_ROOT) or hwnd)


def child_windows(hwnd: int, depth: int | None = None) -> list[int]:
    """Child HWNDs in pre-order and z-order, optionally limited by HWND depth."""
    found: list[int] = []

    def visit(parent: int, level: int) -> None:
        child = int(GetWindow(parent, GW_CHILD) or 0)
        while child:
            found.append(child)
            if depth is None or level < depth:
                visit(child, level + 1)
            child = int(GetWindow(child, GW_HWNDNEXT) or 0)

    visit(hwnd, 1)
    return found


def window_owner(hwnd: int) -> int:
    """HWND of the owner window, or 0 when the window is unowned."""
    return int(GetWindow(hwnd, GW_OWNER) or 0)


def hosted_adapter_index(hwnd: int) -> int | None:
    """Find the hosted adapter directly below the root, in sibling Z-order."""
    root = int(GetAncestor(hwnd, GA_ROOT) or 0)
    child = hwnd
    while child and child != root:
        parent = int(GetAncestor(child, GA_PARENT) or 0)
        if parent == root:
            class_name = window_class_name(child)
            if not class_name:
                return None
            index = 1
            sibling = int(GetWindow(child, GW_HWNDPREV) or 0)
            while sibling:
                if window_class_name(sibling) == class_name:
                    index += 1
                sibling = int(GetWindow(sibling, GW_HWNDPREV) or 0)
            return index
        child = parent
    return None


def window_class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    GetClassNameW(hwnd, buffer, len(buffer))
    return buffer.value


def is_dialog_window(hwnd: int) -> bool:
    """Identify a visible top-level window that can take focus, such as a dialog.

    Tooltips, menus and other popups are tool windows or never activate, so they are excluded.
    No caption is required: dialogs with custom chrome have none.
    """
    if not IsWindowVisible(hwnd):
        return False
    if int(GetWindowLongW(hwnd, GWL_STYLE)) & WS_CHILD:
        return False
    ex_style = int(GetWindowLongW(hwnd, GWL_EXSTYLE)) & 0xFFFFFFFF
    return not ex_style & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)


def process_creation_time(pid: int) -> float | None:
    """Return the process creation time as Unix seconds, or None if unavailable."""
    handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return ticks / 10_000_000 - 11_644_473_600
    finally:
        CloseHandle(handle)


def window_text(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    GetWindowTextW(hwnd, buffer, len(buffer))
    return buffer.value


#: Most characters of a window's text the Spy reads, and how long a window may take to answer.
TEXT_LIMIT = 2048
TEXT_TIMEOUT_MS = 250


def _box(rect: Any) -> tuple[int, int, int, int]:
    return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))


def window_text_with_fallback(hwnd: int, *, timeout_ms: int = TEXT_TIMEOUT_MS) -> str | None:
    """Caption or control text; ``None`` when the window did not answer in time.

    ``GetWindowText`` does not ask another process's control for its text, so an empty answer is
    followed by a bounded ``WM_GETTEXT``: a hung window costs ``timeout_ms``, never a deadlock.
    """
    buffer = ctypes.create_unicode_buffer(TEXT_LIMIT + 1)
    if GetWindowTextW(hwnd, buffer, len(buffer)) and buffer.value:
        return buffer.value
    result = ctypes.c_size_t(0)
    answered = SendMessageTimeoutW(
        hwnd,
        WM_GETTEXT,
        len(buffer),
        ctypes.cast(buffer, ctypes.c_void_p),
        SMTO_ABORTIFHUNG,
        timeout_ms,
        ctypes.byref(result),
    )
    return buffer.value if answered else None


def await_answer(hwnd: int, timeout_ms: int) -> bool:
    """Wait until the window's thread takes messages again; ``False`` when it takes too long."""
    result = ctypes.c_size_t(0)
    return bool(
        SendMessageTimeoutW(
            hwnd, WM_NULL, 0, None, SMTO_ABORTIFHUNG, timeout_ms, ctypes.byref(result)
        )
    )


class Win32WindowBackend:
    """Reads one HWND with the real API; every field degrades to its default on failure."""

    def read(self, hwnd: int) -> RawWindow | None:
        if not IsWindow(hwnd):
            return None
        style = int(GetWindowLongW(hwnd, GWL_STYLE)) & 0xFFFFFFFF
        pid = wintypes.DWORD(0)
        thread = int(GetWindowThreadProcessId(hwnd, ctypes.byref(pid)))
        rect, client = RECT(), RECT()
        has_rect = bool(GetWindowRect(hwnd, ctypes.byref(rect)))
        has_client = bool(GetClientRect(hwnd, ctypes.byref(client)))
        parent = int(GetAncestor(hwnd, GA_PARENT) or 0)
        dpi = 0
        try:
            dpi = int(GetDpiForWindow(hwnd))
        except (AttributeError, OSError):  # Windows older than 10 1607
            log.debug("GetDpiForWindow unavailable", exc_info=True)
        class_name = window_class_name(hwnd)
        index = 1
        sibling = int(GetWindow(hwnd, GW_HWNDPREV) or 0)
        while sibling:
            if window_class_name(sibling) == class_name:
                index += 1
            sibling = int(GetWindow(sibling, GW_HWNDPREV) or 0)
        return RawWindow(
            class_name=class_name,
            index=index,
            unicode=bool(IsWindowUnicode(hwnd)),
            style=style,
            ex_style=int(GetWindowLongW(hwnd, GWL_EXSTYLE)) & 0xFFFFFFFF,
            text=window_text_with_fallback(hwnd),
            control_id=int(GetDlgCtrlID(hwnd)) if style & WS_CHILD else None,
            process_id=int(pid.value) or None,
            thread_id=thread or None,
            owner=window_owner(hwnd),
            parent=0 if parent == int(GetDesktopWindow() or 0) else parent,
            rect=_box(rect) if has_rect else None,
            client_rect=_box(client) if has_client else None,
            visible=bool(IsWindowVisible(hwnd)),
            enabled=bool(IsWindowEnabled(hwnd)),
            dpi=dpi or None,
        )


def shell_execute(
    path: str, parameters: str = "", directory: str | None = None, *, verb: str = "runas"
) -> tuple[int, int]:
    """Start ``path`` through the shell with ``verb``; returns ``(process handle, pid)``.

    With ``runas`` the shell asks for elevation (UAC) unless the caller is already elevated. The
    handle is the caller's to close. Raises ``OSError`` (``winerror`` 1223 when the prompt was
    declined) and ``OSError`` without a code when the launch produced no process.
    """
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    # Without a window in front, the permission prompt would only flash in the taskbar.
    info.hwnd = GetForegroundWindow()
    info.lpVerb = verb
    info.lpFile = path
    info.lpParameters = parameters or None
    info.lpDirectory = directory
    info.nShow = SW_SHOWNORMAL
    if not ShellExecuteExW(ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    handle = int(info.hProcess or 0)
    if not handle:
        raise OSError(f"{path} did not start a process that can be followed")
    return handle, int(GetProcessId(handle))


def start_with_normal_rights(command: list[str], cwd: str, env: dict[str, str]) -> tuple[int, int]:
    """Start ``command`` without this process's administrator rights; ``(process handle, pid)``.

    It gets the rights of the desktop's shell, which are the signed-in user's normal ones. The
    handle is the caller's to close. Raises ``OSError`` (``winerror`` 740 for a program that always
    asks for administrator rights).
    """
    shell = window_pid(GetShellWindow() or 0)
    if not shell:
        raise OSError("Windows has no desktop to take the normal rights from")

    def check(succeeded: Any) -> None:
        if not succeeded:
            raise ctypes.WinError(ctypes.get_last_error())

    process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, shell)
    check(process)
    own, primary = HANDLE(), HANDLE()
    try:
        check(OpenProcessToken(process, TOKEN_DUPLICATE, ctypes.byref(own)))
        check(
            DuplicateTokenEx(
                own,
                TOKEN_START_PROCESS,
                None,
                SECURITY_IMPERSONATION,
                TOKEN_PRIMARY,
                ctypes.byref(primary),
            )
        )
        startup, started = STARTUPINFOW(), PROCESS_INFORMATION()
        startup.cb = ctypes.sizeof(STARTUPINFOW)
        variables = sorted(env.items(), key=lambda item: item[0].upper())
        block = "".join(f"{name}={value}\0" for name, value in variables) + "\0"
        check(
            CreateProcessWithTokenW(
                primary,
                0,
                None,
                ctypes.create_unicode_buffer(subprocess.list2cmdline(command)),
                CREATE_UNICODE_ENVIRONMENT,
                ctypes.create_unicode_buffer(block),
                cwd,
                ctypes.byref(startup),
                ctypes.byref(started),
            )
        )
        CloseHandle(started.hThread)
        return int(started.hProcess), int(started.dwProcessId)
    finally:
        for handle in (own, primary):
            if handle:
                CloseHandle(handle)
        CloseHandle(process)


def process_exit_code(handle: int) -> int | None:
    """The exit code of the process behind ``handle``; ``None`` while it is still running."""
    code = wintypes.DWORD(0)
    if not GetExitCodeProcess(handle, ctypes.byref(code)):
        return None
    return None if code.value == STILL_ACTIVE else int(code.value)


def process_is_elevated(pid: int) -> bool | None:
    """True/False for the process token's elevation, ``None`` if access was denied."""
    process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        return None
    try:
        token = HANDLE()
        if not OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            elevation = TOKEN_ELEVATION()
            returned = wintypes.DWORD(0)
            if not GetTokenInformation(
                token,
                TOKEN_ELEVATION_CLASS,
                ctypes.byref(elevation),
                ctypes.sizeof(elevation),
                ctypes.byref(returned),
            ):
                return None
            return bool(elevation.TokenIsElevated)
        finally:
            CloseHandle(token)
    finally:
        CloseHandle(process)


def current_process_is_elevated() -> bool:
    return bool(process_is_elevated(os.getpid()))


def process_is_out_of_reach(pid: int) -> bool:
    """Whether ``pid`` runs as administrator and this process doesn't.

    Windows also refuses to say it about some of those, so a refusal counts as yes. A process that
    has ended doesn't.
    """
    if current_process_is_elevated():
        return False
    elevated = process_is_elevated(pid)
    return process_exists(pid) if elevated is None else elevated


def process_exists(pid: int) -> bool:
    """Whether Windows has a process ``pid``, also one that this process may not open."""
    process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if process:
        CloseHandle(process)
        return True
    return ctypes.get_last_error() == ERROR_ACCESS_DENIED


def window_rect(hwnd: int) -> Rect | None:
    """The window's bounds in screen pixels; ``None`` when the window is gone."""
    box = RECT()
    if not GetWindowRect(hwnd, ctypes.byref(box)):
        return None
    return Rect(box.left, box.top, box.right - box.left, box.bottom - box.top)


def drawn_window_size(hwnd: int) -> tuple[int, int] | None:
    """The size the application itself draws the window at; ``None`` when it cannot be read.

    It differs from :func:`window_rect` when Windows stretches the window on screen: the
    application is not DPI aware, or only for another monitor's scaling.
    """
    previous = SetThreadDpiAwarenessContext(GetWindowDpiAwarenessContext(hwnd))
    if not previous:
        return None
    try:
        rect = window_rect(hwnd)
    finally:
        SetThreadDpiAwarenessContext(previous)
    return None if rect is None else (rect.width, rect.height)


def monitor_rect(hwnd: int) -> Rect:
    """The bounds of the monitor that shows most of the window."""
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not GetMonitorInfoW(monitor, ctypes.byref(info)):
        return virtual_screen_rect()
    box = info.rcMonitor
    return Rect(box.left, box.top, box.right - box.left, box.bottom - box.top)


def monitor_scale(hwnd: int) -> float:
    """The display scaling of the window's monitor, such as 1.5.

    ``GetDpiForWindow`` reports 100% for an application that is not DPI aware on any monitor.
    """
    x, y = wintypes.UINT(0), wintypes.UINT(0)
    try:
        failed = ctypes.WinDLL("shcore").GetDpiForMonitor(
            wintypes.HANDLE(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)),
            MDT_EFFECTIVE_DPI,
            ctypes.byref(x),
            ctypes.byref(y),
        )
    except (AttributeError, OSError):
        failed = True
    return 1.0 if failed or not x.value else x.value / USER_DEFAULT_SCREEN_DPI


def virtual_screen_rect() -> Rect:
    return Rect(
        GetSystemMetrics(SM_XVIRTUALSCREEN),
        GetSystemMetrics(SM_YVIRTUALSCREEN),
        GetSystemMetrics(SM_CXVIRTUALSCREEN),
        GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def _tap_alt() -> None:
    events = (INPUT * 2)()
    for i, flags in enumerate((0, KEYEVENTF_KEYUP)):
        events[i].type = INPUT_KEYBOARD
        events[i].ki.wVk = VK_MENU
        events[i].ki.dwFlags = flags
    SendInput(2, events, ctypes.sizeof(INPUT))


def raise_window(hwnd: int) -> bool:
    """Show ``hwnd`` above the other windows without activating it or taking keyboard focus.

    A plain ``HWND_TOP`` is ignored when the foreground window is another process's, so the window
    is made topmost and then returned to the normal band, which leaves it above the foreground
    window. A minimized window is restored. Returns whether Windows accepted the z-order change.
    """
    if IsIconic(hwnd):
        ShowWindow(hwnd, SW_SHOWNOACTIVATE)
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
    was_topmost = _is_topmost(hwnd)
    raised = bool(SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags))
    if raised and not was_topmost:
        SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    return raised


def place_above(hwnd: int, window: int, siblings: Collection[int] = ()) -> None:
    """Put ``hwnd`` directly above another process's ``window`` in the z-order.

    Windows in front of ``window`` stay in front of both. Neither window is activated. Several
    ``siblings`` can belong above one window: they share the place instead of taking it in turns.
    """
    above = int(GetWindow(window, GW_HWNDPREV) or 0)
    while above != int(hwnd) and above in siblings:
        above = int(GetWindow(above, GW_HWNDPREV) or 0)
    if above == int(hwnd):
        return
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
    topmost = _is_topmost(window)
    if _is_topmost(hwnd) != topmost:
        SetWindowPos(hwnd, HWND_TOPMOST if topmost else HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    if above and _is_topmost(above) == topmost:
        SetWindowPos(hwnd, above, 0, 0, 0, 0, flags)
    elif not topmost:
        # The window is the first of the normal band. A plain HWND_TOP is ignored when the
        # foreground window is another process's (see raise_window).
        SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
        SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    else:
        SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)


def _is_topmost(hwnd: int) -> bool:
    return bool(GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)


def move_resize_window(
    hwnd: int,
    x: int | None = None,
    y: int | None = None,
    width: int | None = None,
    height: int | None = None,
) -> bool:
    """Move (``x`` and ``y``) and/or resize (``width`` and ``height``) a window in physical pixels.

    The window is neither activated nor reordered. Returns whether Windows accepted the change.
    """
    flags = SWP_NOZORDER | SWP_NOACTIVATE
    if x is None or y is None:
        flags |= SWP_NOMOVE
    if width is None or height is None:
        flags |= SWP_NOSIZE
    return bool(SetWindowPos(hwnd, 0, x or 0, y or 0, width or 0, height or 0, flags))


#: How long a request for the foreground is given before it is made again.
_FOREGROUND_RETRY = 0.25


def bring_to_foreground(hwnd: int, timeout: float = 0.5) -> bool:
    """Make ``hwnd`` the foreground window; returns whether it succeeded.

    Windows may refuse for a moment, after a key press in another program for example, so it is
    asked again until ``timeout`` seconds have passed.
    """
    if IsIconic(hwnd):
        ShowWindow(hwnd, SW_RESTORE)
    if GetForegroundWindow() == hwnd:
        return True
    _ask_for_foreground(hwnd)
    asked = time.monotonic()
    deadline = asked + timeout
    while (now := time.monotonic()) < deadline:
        if GetForegroundWindow() == hwnd:
            return True
        if now - asked >= _FOREGROUND_RETRY:
            _ask_for_foreground(hwnd)
            asked = now
        time.sleep(0.02)
    return GetForegroundWindow() == hwnd


def _ask_for_foreground(hwnd: int) -> None:
    AllowSetForegroundWindow(ASFW_ANY)
    SetForegroundWindow(hwnd)
    BringWindowToTop(hwnd)
    # When another process owns the foreground, Windows can deny the request.
    # Temporarily join its input queue so SetForegroundWindow can transfer focus.
    foreground = GetForegroundWindow()
    if foreground == hwnd or (foreground and is_hung_window(foreground)):
        return  # sharing the input queue of a window that hangs would make this process hang too
    foreground_thread = GetWindowThreadProcessId(foreground, None) if foreground else 0
    current_thread = GetCurrentThreadId()
    attached = bool(
        foreground_thread
        and foreground_thread != current_thread
        and AttachThreadInput(current_thread, foreground_thread, True)
    )
    try:
        if attached:
            SetForegroundWindow(hwnd)
            BringWindowToTop(hwnd)
    finally:
        if attached:
            AttachThreadInput(current_thread, foreground_thread, False)
