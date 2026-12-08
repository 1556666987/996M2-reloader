import tkinter as tk
from tkinter import ttk
from tkinter import messagebox
import threading
import time
import json
import os
import re
import sys
import win32api
import win32gui
import win32process
import win32con
import pywintypes
import psutil
import pywinauto
from pywinauto.application import Application
import pystray
from PIL import Image
import ctypes
from ctypes import wintypes

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
    RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    RESOURCE_DIR = APP_DIR

CONFIG_PATH = os.path.join(APP_DIR, "config.json")
TRAY_ICON_PATH = os.path.join(RESOURCE_DIR, "icon.ico")
VK_CONTROL = 0x11
VK_S = 0x53
CTRL_S_TRIGGER_DELAY_MS = 200
WM_TRAYICON = win32con.WM_USER + 20
TRAY_UID = 1
ID_TRAY_SHOW = 1000
ID_TRAY_EXIT = 1001

# 未设置自定义记录时使用的默认布局。坐标使用 Windows 虚拟桌面坐标，
# 当前机器上 DISPLAY1 位于主屏左侧，窗口放在 1 号屏幕右半边。
DEFAULT_WINDOW_LAYOUT = {
    "m2server": {
        "screen": r"\\.\DISPLAY1",
        "x": -760,
        "y": 5,
        "width": 754,
        "height": 516,
    },
    "client_console": {
        "screen": r"\\.\DISPLAY1",
        "x": -765,
        "y": 517,
        "width": 759,
        "height": 519,
    },
}
# 客户端控制台窗口的判定条件：类名为经典控制台窗口，标题为 exe 完整路径，
# 只用其中的文件名关键字匹配，避免目录名变化导致找不到窗口。
CLIENT_CONSOLE_CLASS = "ConsoleWindowClass"
CLIENT_CONSOLE_TITLE_KEYWORD = "game.exe"
_app = None

def tray_wnd_proc(hwnd, msg, wparam, lparam):
    global _app
    if msg == WM_TRAYICON:
        event = lparam & 0xFFFF
        if event in (win32con.WM_RBUTTONDOWN, win32con.WM_RBUTTONUP, win32con.WM_CONTEXTMENU):
            if _app:
                _app.show_tray_menu()
        elif event == win32con.WM_LBUTTONDBLCLK:
            if _app:
                _app.show_main_window()
        return 0
    elif msg == win32con.WM_COMMAND:
        cmd = wparam & 0xFFFF
        if cmd == ID_TRAY_SHOW:
            if _app:
                _app.show_main_window()
            return 0
        if cmd == ID_TRAY_EXIT:
            if _app:
                _app.exit_app()
            return 0
    elif msg == win32con.WM_DESTROY:
        win32gui.PostQuitMessage(0)
        return 0
    return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

class LOGFONTW(ctypes.Structure):
    _fields_ = [("lfHeight", wintypes.LONG), ("lfWidth", wintypes.LONG),
        ("lfEscapement", wintypes.LONG), ("lfOrientation", wintypes.LONG),
        ("lfWeight", wintypes.LONG), ("lfItalic", wintypes.BYTE),
        ("lfUnderline", wintypes.BYTE), ("lfStrikeOut", wintypes.BYTE),
        ("lfCharSet", wintypes.BYTE), ("lfOutPrecision", wintypes.BYTE),
        ("lfClipPrecision", wintypes.BYTE), ("lfQuality", wintypes.BYTE),
        ("lfPitchAndFamily", wintypes.BYTE), ("lfFaceName", wintypes.WCHAR * 32)]

def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}

def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except:
        return False

FONTS = [
    "Consolas", "Lucida Console", "Tahoma",
    "微软雅黑", "宋体", "黑体", "新宋体",
    "Cascadia Code", "Cascadia Mono", "Courier New",
    "Fixedsys", "Segoe UI", "Arial",
]

class App:
    def __init__(self):
        global _app
        _app = self
        self.running = True
        self.tray_running = True
        self.tray_hwnd = None
        self.tray_hicon = None
        self.tray_icon = None
        self.m2_pid = None
        self.m2_hwnd = None
        self.check_vars = {}
        # 界面显示文本 -> 跨版本稳定键（去快捷键/加速键的纯名字），用于读写配置。
        self.item_keys = {}

        cfg = load_config()
        self.cfg_font = cfg.get("font_name", "Segoe UI")
        self.cfg_size = cfg.get("font_size", "22")
        self._font_cache = {}
        self._auto_font_after_id = None

        self.root = tk.Tk()
        self.root.title("M2Server 重载管理 By:老刀 QQ:1556666987")
        self.root.geometry("480x580")
        self.root.resizable(False, True)
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.root.withdraw()  # 启动后默认只显示托盘图标

        self.build_ui()
        self.load_data()
        self.start_polling()
        self.start_tray_icon()
        self._start_auto_font()
        # 启动时立即恢复窗口布局；Ctrl+S 时还会再次恢复，适配目标程序重启或移动。
        self.root.after(100, self._restore_window_layout)

        self.root.mainloop()

    def build_ui(self):
        ttk.Label(
            self.root,
            text="重新加载子项（Ctrl+S 触发执行）",
            font=("", 11, "bold"),
        ).pack(pady=(10, 5))

        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(fill="x", padx=10, pady=5)
        ttk.Button(btn_frame, text="全选", command=self.select_all, width=10).pack(side="left", padx=2)
        ttk.Button(btn_frame, text="取消全选", command=self.deselect_all, width=10).pack(side="left", padx=2)
        ttk.Button(btn_frame, text="退出", command=self.exit_app, width=8).pack(side="left", padx=2)
        ttk.Button(btn_frame, text="刷新", command=self.refresh, width=8).pack(side="right", padx=2)

        layout_frame = ttk.Frame(self.root)
        layout_frame.pack(fill="x", padx=10, pady=(0, 5))
        ttk.Button(layout_frame, text="记录窗口", command=self.record_windows, width=10).pack(side="left", padx=2)
        ttk.Button(layout_frame, text="清除记录", command=self.clear_window_record, width=10).pack(side="left", padx=2)
        ttk.Label(layout_frame, text="Ctrl+S 时自动恢复窗口布局").pack(side="left", padx=(10, 2))

        container = ttk.Frame(self.root)
        container.pack(fill="both", expand=True, padx=10, pady=5)

        canvas = tk.Canvas(container, highlightthickness=0, bg="#f0f0f0")
        self.items_canvas = canvas
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        self.items_frame = ttk.Frame(canvas)

        self.items_frame.bind("<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.items_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.items_frame.bind("<MouseWheel>", self._on_mousewheel)

        # 字体设置区域
        font_frame = ttk.LabelFrame(self.root, text="日志窗口字体设置", padding=10)
        font_frame.pack(fill="x", padx=10, pady=5)

        row1 = ttk.Frame(font_frame)
        row1.pack(fill="x")
        ttk.Label(row1, text="字体:").pack(side="left")
        self.font_var = tk.StringVar(value=self.cfg_font)
        self.font_combo = ttk.Combobox(row1, textvariable=self.font_var, values=FONTS, width=20, state="readonly")
        self.font_combo.pack(side="left", padx=(5, 15))

        ttk.Label(row1, text="大小:").pack(side="left")
        self.size_var = tk.StringVar(value=self.cfg_size)
        self.size_entry = ttk.Entry(row1, textvariable=self.size_var, width=6)
        self.size_entry.pack(side="left", padx=(5, 10))

        ttk.Button(row1, text="修改字体", command=self.apply_font).pack(side="left", padx=5)

        row2 = ttk.Frame(font_frame)
        row2.pack(fill="x", pady=(5, 0))
        self.auto_font_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(row2, text="每秒自动枚举窗口并应用字体", variable=self.auto_font_var, command=self._on_auto_font_toggle).pack(side="left")

        # 状态栏
        self.status_var = tk.StringVar(value="就绪，等待 Ctrl+S...")
        ttk.Label(
            self.root,
            textvariable=self.status_var,
            relief="sunken",
            anchor="w",
        ).pack(fill="x", padx=10, pady=(0, 10))

    def _on_mousewheel(self, event):
        self.items_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def apply_font(self):
        font_name = self.font_var.get()
        try:
            font_size = int(self.size_var.get())
        except:
            self.status_var.set("字体大小必须为数字")
            return

        if not self._refresh_connection():
            self.status_var.set("未连接到 M2Server，请先刷新")
            return

        target_memo = self._find_memo(self.m2_hwnd)
        if not target_memo:
            self.status_var.set("未找到日志编辑器(TMemo)")
            return

        if self._do_apply_font(target_memo, font_name, font_size):
            cfg = load_config()
            cfg["font_name"] = font_name
            cfg["font_size"] = font_size
            save_config(cfg)
            self.cfg_font, self.cfg_size = font_name, str(font_size)
            self.status_var.set(f"字体已更新: {font_name} {font_size}")
        else:
            self.status_var.set("创建字体失败")

    def _find_memo(self, parent_hwnd):
        target_memo = None
        def find(hwnd):
            nonlocal target_memo
            if win32gui.GetClassName(hwnd) == "TMemo":
                target_memo = hwnd
                return False
            def cb(c, _):
                find(c)
                return True
            win32gui.EnumChildWindows(hwnd, cb, None)
        find(parent_hwnd)
        return target_memo

    def _do_apply_font(self, memo_hwnd, font_name, font_size):
        lf = LOGFONTW()
        lf.lfHeight = -font_size
        lf.lfCharSet = 134
        lf.lfFaceName = font_name
        hfont = ctypes.windll.gdi32.CreateFontIndirectW(ctypes.byref(lf))
        if hfont:
            ctypes.windll.user32.SendMessageW(memo_hwnd, 0x0030, hfont, 1)
            ctypes.windll.user32.InvalidateRect(memo_hwnd, None, True)
            return True
        return False

    def _start_auto_font(self):
        self._auto_font_tick()

    def _auto_font_tick(self):
        if not self.auto_font_var.get():
            self._auto_font_after_id = self.root.after(1000, self._auto_font_tick)
            return

        font_name = self.cfg_font
        try:
            font_size = int(self.cfg_size)
        except:
            self._auto_font_after_id = self.root.after(1000, self._auto_font_tick)
            return

        hwnds = []
        def enum_cb(hwnd, _):
            # 与窗口定位保持一致：按菜单结构 + 进程名识别 M2 主窗体，不依赖标题，
            # 否则新三端（标题无 KUAFU）的日志框不会自动应用字体。
            if win32gui.IsWindowVisible(hwnd) and self._menu_has_reload_group(hwnd):
                if self._process_matches(hwnd, "M2Server.exe"):
                    hwnds.append(hwnd)
            return True
        win32gui.EnumWindows(enum_cb, None)

        applied = 0
        for hwnd in hwnds:
            memo = self._find_memo(hwnd)
            if not memo:
                continue
            cache_key = (hwnd, font_name, font_size)
            if self._font_cache.get(hwnd) == cache_key:
                continue
            if self._do_apply_font(memo, font_name, font_size):
                self._font_cache[hwnd] = cache_key
                applied += 1

        stale = [h for h in self._font_cache if not win32gui.IsWindow(h)]
        for h in stale:
            del self._font_cache[h]

        if applied:
            self.status_var.set(f"自动字体: 已应用 {applied} 个窗口")

        self._auto_font_after_id = self.root.after(1000, self._auto_font_tick)

    def _on_auto_font_toggle(self):
        if self.auto_font_var.get():
            self._font_cache.clear()
            self.status_var.set("自动字体设置已开启")
        else:
            self.status_var.set("自动字体设置已关闭")

    def _save_selected(self):
        # 只保存稳定键，换版本后菜单文本变了也能重新勾上。
        selected = [
            self.item_keys[t]
            for t, v in self.check_vars.items()
            if v.get() and t in self.item_keys
        ]
        cfg = load_config()
        cfg["selected_items"] = selected
        save_config(cfg)

    def _on_check_changed(self, *args):
        self._save_selected()

    def select_all(self):
        for v in self.check_vars.values():
            v.set(True)
        self._save_selected()

    def deselect_all(self):
        for v in self.check_vars.values():
            v.set(False)
        self._save_selected()

    def refresh(self):
        self.load_data()

    @staticmethod
    def _copy_default_layout():
        return {
            key: value.copy()
            for key, value in DEFAULT_WINDOW_LAYOUT.items()
        }

    def _process_matches(self, hwnd, expected_name, expected_path=None):
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            process = psutil.Process(pid)
            if process.name().lower() != expected_name.lower():
                return False
            if expected_path:
                try:
                    actual_path = os.path.normcase(os.path.normpath(process.exe()))
                except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
                    actual_path = ""
                if actual_path and actual_path != expected_path:
                    return False
            return True
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, OSError):
            return False

    def _find_target_windows(self, require_visible=True):
        """定位 M2Server 主窗口与客户端控制台窗口。

        M2Server 不按标题识别：老三端标题含 KUAFU，新三端标题不含，且标题会随
        版本、端口变化，不能作为特征。改用“进程名 M2Server.exe + 顶层窗口的
        菜单里存在 控制→重新加载 两级结构”判定，这是 M2 主窗体独有的结构：
        实测进程内其他顶层窗口（Tfrm*、TOtherForm、TPUtilWindow 等）都没有菜单。
        客户端控制台按“窗口类名 + 标题包含 game.exe”判定，这样 exe 所在目录
        变化（client/客户端、版本目录不同）也不会失配。
        """
        targets = {"m2server": None, "client_console": None}

        def enum_cb(hwnd, _):
            try:
                # 记录模式跳过隐藏/最小化窗口，避免把 -32000 坐标写入配置；恢复
                # 模式允许找到最小化窗口，再先恢复其正常状态后设置布局。
                if not win32gui.IsWindow(hwnd):
                    return True
                if require_visible and (not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd)):
                    return True

                if (
                    targets["m2server"] is None
                    and self._menu_has_reload_group(hwnd)
                    and self._process_matches(hwnd, "M2Server.exe")
                ):
                    targets["m2server"] = hwnd

                title = win32gui.GetWindowText(hwnd)
                if (
                    targets["client_console"] is None
                    and title
                    and win32gui.GetClassName(hwnd) == CLIENT_CONSOLE_CLASS
                    and CLIENT_CONSOLE_TITLE_KEYWORD in title.lower()
                ):
                    targets["client_console"] = hwnd
            except Exception:
                return True
            return targets["m2server"] is None or targets["client_console"] is None

        try:
            win32gui.EnumWindows(enum_cb, None)
        except pywintypes.error:
            # 窗口在枚举期间被关闭时，EnumWindows 可能返回系统错误；保留
            # 已经找到的句柄，由调用方决定是否继续或提示缺失。
            pass
        return targets

    @staticmethod
    def _menu_item_text(menu, index):
        """按位置读取菜单项文本。pywin32 没有 GetMenuString，直接调 user32。"""
        buf = ctypes.create_unicode_buffer(256)
        try:
            user32 = ctypes.windll.user32
            user32.GetMenuStringW.argtypes = (
                wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT,
            )
            user32.GetMenuStringW.restype = ctypes.c_int
            length = user32.GetMenuStringW(
                menu, index, buf, len(buf), win32con.MF_BYPOSITION
            )
        except Exception:
            return ""
        return buf.value[:length] if length and length > 0 else ""

    @staticmethod
    def _menu_display_text(text):
        """界面显示名：去掉 `\\t` 快捷键提示和 `&` 加速键标记，得到与 Windows 菜单
        实际渲染一致的名字（菜单里 `物品数据(&I)` 显示为 `物品数据(I)`）。"""
        return text.split("\t", 1)[0].replace("&", "").strip()

    @staticmethod
    def _menu_has_reload_group(hwnd):
        """顶层菜单是否存在“控制 → 重新加载”两级结构，用于确认 M2 主窗体。"""
        try:
            menu = win32gui.GetMenu(hwnd)
            if not menu:
                return False
            for index in range(win32gui.GetMenuItemCount(menu)):
                if "控制" not in App._menu_item_text(menu, index):
                    continue
                sub = win32gui.GetSubMenu(menu, index)
                if not sub:
                    continue
                for sub_index in range(win32gui.GetMenuItemCount(sub)):
                    if "重新加载" in App._menu_item_text(sub, sub_index):
                        return True
        except (OSError, pywintypes.error):
            pass
        return False

    @staticmethod
    def _normalize_menu_text(text):
        """把菜单项文本归一化成跨版本稳定的名字。

        老三端与新三端的菜单文本不同，例如老三端是 `怪物数据(&K)`，新三端是
        `怪物数据(&J)\tCtrl+J`：加速键字母、快捷键后缀都可能变。去掉制表符之后的
        快捷键提示、`(&X)` 加速键标记和 `&` 前缀后，纯名字（`怪物数据`）才是两端
        共有、可以写进配置并在另一版本继续使用的匹配键。
        """
        stable = text.split("\t", 1)[0] if isinstance(text, str) else ""
        stable = re.sub(r"\(&[0-9A-Za-z\u4e00-\u9fff]\)", "", stable)
        stable = stable.replace("&", "")
        return stable.strip()

    def _find_reload_menu(self):
        """连接当前 M2Server 进程，返回“控制 → 重新加载”子菜单对象。

        用主窗口句柄定位，不拼接窗口标题正则，新旧三端都能连上。
        """
        app = Application(backend="win32").connect(process=self.m2_pid)
        dlg = app.window(handle=self.m2_hwnd)
        for item in dlg.menu().items():
            if "控制" in item.text():
                for sub in item.sub_menu().items():
                    if "重新加载" in sub.text():
                        return sub.sub_menu()
        return None

    @staticmethod
    def _all_monitors():
        monitors = []
        for monitor_handle, _, _ in win32api.EnumDisplayMonitors():
            info = win32api.GetMonitorInfo(monitor_handle)
            rect = info.get("Monitor") or info.get("Work")
            work = info.get("Work") or info.get("Monitor")
            if not rect or not work:
                continue
            monitors.append({
                "device": info.get("Device", ""),
                "monitor": [int(v) for v in rect],
                "work": [int(v) for v in work],
                "primary": bool(info.get("Flags", 0) & win32con.MONITORINFOF_PRIMARY),
            })
        return monitors

    @staticmethod
    def _rect_overlap_area(a, b):
        left = max(a[0], b[0])
        top = max(a[1], b[1])
        right = min(a[2], b[2])
        bottom = min(a[3], b[3])
        if right <= left or bottom <= top:
            return 0
        return (right - left) * (bottom - top)

    def _resolve_monitor(self, geometry):
        """按“设备名 → 记录的工作区重叠最多 → 主屏”三级顺序定位目标显示器。

        返回 (显示器字典或 None, 提示文本)。提示文本非空时说明发生了降级匹配，
        调用方应当在状态栏告知用户，而不是静默按绝对坐标摆放。
        """
        monitors = self._all_monitors()
        if not monitors:
            return None, "未检测到显示器"

        device = geometry.get("screen") or ""
        for monitor in monitors:
            if device and monitor["device"] == device:
                return monitor, ""

        recorded = geometry.get("work")
        if not isinstance(recorded, (list, tuple)) or len(recorded) != 4:
            recorded = geometry.get("monitor")
        if isinstance(recorded, (list, tuple)) and len(recorded) == 4:
            try:
                recorded = [int(v) for v in recorded]
            except (TypeError, ValueError):
                recorded = None
            if recorded is not None:
                best = None
                best_area = 0
                for monitor in monitors:
                    area = self._rect_overlap_area(recorded, monitor["work"])
                    if area > best_area:
                        best, best_area = monitor, area
                if best is not None:
                    return best, (
                        f"记录的显示器 {device or '(空)'} 不存在，"
                        f"已按位置匹配到 {best['device']}"
                    )

        primary = next((m for m in monitors if m["primary"]), monitors[0])
        return primary, f"记录的显示器 {device or '(空)'} 不存在，已回退到主屏 {primary['device']}"

    @staticmethod
    def _window_layout_info(hwnd):
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
        monitor_info = win32api.GetMonitorInfo(monitor)
        work = [int(v) for v in (monitor_info.get("Work") or monitor_info.get("Monitor"))]
        monitor_rect = [int(v) for v in monitor_info.get("Monitor")]
        return {
            "screen": monitor_info.get("Device", ""),
            "x": int(left),
            "y": int(top),
            "width": int(right - left),
            "height": int(bottom - top),
            # 设备名在换线、换口、改主屏顺序后会变，多存一份显示器几何信息，
            # 恢复时就能用“重叠最多”找回原本那块屏。
            "monitor": monitor_rect,
            "work": work,
            # 相对所在显示器工作区左上角的偏移：显示器整体挪位后仍能落回同一相对位置。
            "offset_x": int(left) - work[0],
            "offset_y": int(top) - work[1],
        }

    @staticmethod
    def _monitor_work_area(device_name):
        for monitor in App._all_monitors():
            if monitor["device"] == device_name:
                return tuple(monitor["work"])
        return None

    @staticmethod
    def _sync_console_buffer(hwnd, client_width, client_height):
        """Synchronize a classic console buffer with its resized pixel viewport."""
        if win32gui.GetClassName(hwnd) != "ConsoleWindowClass":
            return

        kernel32 = ctypes.windll.kernel32
        kernel32.GetConsoleWindow.restype = wintypes.HWND
        # The GUI app normally has no console of its own. Avoid stealing an
        # interactive console when the script is launched from a terminal.
        if kernel32.GetConsoleWindow():
            return

        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if not kernel32.AttachConsole(pid):
            return

        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        FILE_SHARE_READ = 0x00000001
        FILE_SHARE_WRITE = 0x00000002
        OPEN_EXISTING = 3
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        class COORD(ctypes.Structure):
            _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

        class SMALL_RECT(ctypes.Structure):
            _fields_ = [
                ("Left", wintypes.SHORT),
                ("Top", wintypes.SHORT),
                ("Right", wintypes.SHORT),
                ("Bottom", wintypes.SHORT),
            ]

        class CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
            _fields_ = [
                ("dwSize", COORD),
                ("dwCursorPosition", COORD),
                ("wAttributes", wintypes.WORD),
                ("srWindow", SMALL_RECT),
                ("dwMaximumWindowSize", COORD),
            ]

        class CONSOLE_FONT_INFO(ctypes.Structure):
            _fields_ = [("nFont", wintypes.DWORD), ("dwFontSize", COORD)]

        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.GetConsoleScreenBufferInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(CONSOLE_SCREEN_BUFFER_INFO),
        ]
        kernel32.GetConsoleScreenBufferInfo.restype = wintypes.BOOL
        kernel32.SetConsoleWindowInfo.argtypes = [
            wintypes.HANDLE,
            wintypes.BOOL,
            ctypes.POINTER(SMALL_RECT),
        ]
        kernel32.SetConsoleWindowInfo.restype = wintypes.BOOL
        kernel32.SetConsoleScreenBufferSize.argtypes = [wintypes.HANDLE, COORD]
        kernel32.SetConsoleScreenBufferSize.restype = wintypes.BOOL
        kernel32.GetCurrentConsoleFont.argtypes = [
            wintypes.HANDLE,
            wintypes.BOOL,
            ctypes.POINTER(CONSOLE_FONT_INFO),
        ]
        kernel32.GetCurrentConsoleFont.restype = wintypes.BOOL

        handle = kernel32.CreateFileW(
            "CONOUT$",
            GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            0,
            None,
        )
        if handle == INVALID_HANDLE_VALUE:
            kernel32.FreeConsole()
            return

        try:
            info = CONSOLE_SCREEN_BUFFER_INFO()
            if not kernel32.GetConsoleScreenBufferInfo(handle, ctypes.byref(info)):
                return

            # Classic console dimensions are character-based. Use the active
            # font metrics to convert the pixel client area into columns/rows.
            font_info = CONSOLE_FONT_INFO()
            if kernel32.GetCurrentConsoleFont(handle, False, ctypes.byref(font_info)):
                cell_width = max(1, int(font_info.dwFontSize.X))
                cell_height = max(1, int(font_info.dwFontSize.Y))
            else:
                cell_width, cell_height = 8, 16
            columns = max(1, int(client_width / cell_width))
            rows = max(1, int(client_height / cell_height))

            # Do not use GetScrollInfo().nPage here. During a resize conhost
            # can briefly report the previous (or a horizontally scrolled)
            # viewport page. Treating that stale value as the target width can
            # shrink the character buffer and make the whole console window
            # narrower than the requested layout. The resized client area and
            # current font metrics provide a stable target instead.
            columns = min(columns, 32767)
            rows = min(rows, 32767)

            buffer_width = max(columns, int(info.dwCursorPosition.X) + 1)
            buffer_height = max(int(info.dwSize.Y), int(info.srWindow.Top) + rows)
            current_top = max(0, min(int(info.srWindow.Top), buffer_height - rows))

            # A larger viewport needs a larger buffer first. When narrowing,
            # the viewport must fit the existing buffer before the buffer can
            # be reduced to the target width.
            if buffer_width > int(info.dwSize.X) or buffer_height > int(info.dwSize.Y):
                if not kernel32.SetConsoleScreenBufferSize(handle, COORD(buffer_width, buffer_height)):
                    return
            viewport = SMALL_RECT(0, current_top, columns - 1, current_top + rows - 1)
            if not kernel32.SetConsoleWindowInfo(handle, True, ctypes.byref(viewport)):
                return
            if buffer_width < int(info.dwSize.X) or buffer_height < int(info.dwSize.Y):
                kernel32.SetConsoleScreenBufferSize(handle, COORD(buffer_width, buffer_height))
        finally:
            kernel32.CloseHandle(handle)
            kernel32.FreeConsole()

    def _clamped_window_position(self, geometry):
        """算出窗口应当摆放的位置，返回 (x, y, width, height, 提示文本)。

        显示器按设备名匹配；匹配不上时用记录的工作区做重叠匹配，再不行才回退主屏，
        并把降级情况通过提示文本反馈给状态栏。坐标越界、窗口比屏幕大都会在此修正，
        保证窗口至少完整可见。
        """
        width = max(1, int(geometry["width"]))
        height = max(1, int(geometry["height"]))
        x = int(geometry["x"])
        y = int(geometry["y"])

        monitor, note = self._resolve_monitor(geometry)
        if not monitor:
            return x, y, width, height, note

        notes = [note] if note else []
        left, top, right, bottom = monitor["work"]
        work_width = max(1, right - left)
        work_height = max(1, bottom - top)

        # 只有在设备名没匹配上（即显示器排列变了）时，才按相对偏移还原；
        # 设备名匹配成功时以配置里的绝对坐标为准，便于手工微调坐标。
        if note:
            offset_x = geometry.get("offset_x")
            offset_y = geometry.get("offset_y")
            if isinstance(offset_x, int) and isinstance(offset_y, int):
                x, y = left + offset_x, top + offset_y

        # 窗口比工作区还大时，夹取会失效（max_x 会小于 left），先收缩到工作区尺寸。
        if width > work_width:
            width = work_width
            notes.append(f"窗口过宽，已收缩到 {work_width}px")
        if height > work_height:
            height = work_height
            notes.append(f"窗口过高，已收缩到 {work_height}px")

        max_x = max(left, right - width)
        max_y = max(top, bottom - height)
        clamped_x = min(max(x, left), max_x)
        clamped_y = min(max(y, top), max_y)
        if (clamped_x, clamped_y) != (x, y):
            notes.append("坐标越界，已拉回屏幕内")
        return clamped_x, clamped_y, width, height, "；".join(notes)

    def record_windows(self):
        targets = self._find_target_windows()
        missing = []
        if not targets["m2server"]:
            missing.append("M2Server 主窗口")
        if not targets["client_console"]:
            missing.append("客户端控制台窗口")
        if missing:
            messagebox.showwarning(
                "无法记录窗口",
                "以下窗口未找到，已中止记录：\n" + "、".join(missing),
                parent=self.root,
            )
            self.status_var.set("记录窗口失败：两个目标窗口必须同时存在")
            return

        cfg = load_config()
        cfg["window_layout"] = {
            "m2server": self._window_layout_info(targets["m2server"]),
            "client_console": self._window_layout_info(targets["client_console"]),
        }
        if save_config(cfg):
            self.status_var.set("已记录 M2Server 和客户端控制台窗口布局")
        else:
            self.status_var.set("窗口布局保存失败，请检查配置文件权限")

    @staticmethod
    def _primary_monitor():
        monitors = App._all_monitors()
        if not monitors:
            return None
        return next((m for m in monitors if m["primary"]), monitors[0])

    def _primary_baseline_geometry(self, key, hwnd):
        """清除记录后写入配置的基准几何：主屏 + (0,0)，尺寸沿用窗口当前尺寸。"""
        primary = self._primary_monitor()
        if primary is None:
            return None
        work = primary["work"]
        width = DEFAULT_WINDOW_LAYOUT[key]["width"]
        height = DEFAULT_WINDOW_LAYOUT[key]["height"]
        if hwnd and win32gui.IsWindow(hwnd):
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            width = max(1, int(right - left))
            height = max(1, int(bottom - top))
        return {
            "screen": primary["device"],
            "x": 0,
            "y": 0,
            "width": width,
            "height": height,
            "monitor": list(primary["monitor"]),
            "work": list(work),
            "offset_x": 0 - work[0],
            "offset_y": 0 - work[1],
        }

    def clear_window_record(self):
        """清除布局记录：配置文件改写为“主屏 +(0,0)”，两个窗口同时移到主屏 (0,0)。

        窗口只移动位置，尺寸保持不变；窗口未找到时仍然写入基准配置，并在状态栏说明。
        """
        primary = self._primary_monitor()
        if primary is None:
            self.status_var.set("清除窗口布局失败：未检测到显示器")
            return

        targets = self._find_target_windows(require_visible=False)
        moved = []
        missing = []
        placement_notes = []
        layout = {}

        for key, label in (("m2server", "M2Server"), ("client_console", "客户端控制台")):
            hwnd = targets.get(key)
            if not hwnd:
                missing.append(label)
                layout[key] = self._primary_baseline_geometry(key, None)
                continue
            try:
                # 先恢复显示，最小化状态下 GetWindowRect 取到的是 -32000，尺寸不可信。
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                elif not win32gui.IsWindowVisible(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                width = max(1, int(right - left))
                height = max(1, int(bottom - top))
                # 主屏 (0,0) 即虚拟桌面原点；尺寸不变，所以不必夹取。
                self._apply_window_placement(hwnd, 0, 0, width, height)
                layout[key] = self._primary_baseline_geometry(key, hwnd)
                moved.append(label)
            except (OSError, pywintypes.error) as exc:
                missing.append(label)
                placement_notes.append(f"{label} 移动失败：{exc}")
                layout[key] = self._primary_baseline_geometry(key, None)

        cfg = load_config()
        cfg["window_layout"] = layout
        if not save_config(cfg):
            self.status_var.set("清除窗口布局失败，请检查配置文件权限")
            return

        message = "已清除记录：配置改为主屏 (0,0)"
        message += "，窗口已移到主屏 (0,0)：" + ("、".join(moved) if moved else "无")
        if missing:
            message += "；未找到或移动失败：" + "、".join(missing)
        if placement_notes:
            message += "；" + "；".join(placement_notes)
        self.status_var.set(message)

    # 布局中允许从配置读写的字段。screen/加上坐标尺寸是基础字段，
    # monitor/work/offset_* 是后加的显示器几何信息，旧配置里没有也要能正常用。
    LAYOUT_FIELDS = (
        "screen", "x", "y", "width", "height",
        "monitor", "work", "offset_x", "offset_y",
    )
    LAYOUT_INT_FIELDS = ("x", "y", "width", "height", "offset_x", "offset_y")
    LAYOUT_RECT_FIELDS = ("monitor", "work")

    @classmethod
    def _valid_layout_value(cls, field, value):
        """校验配置里的单个字段，脏数据直接忽略，避免恢复时整项静默失败。"""
        if field in cls.LAYOUT_INT_FIELDS:
            return isinstance(value, int) and not isinstance(value, bool)
        if field in cls.LAYOUT_RECT_FIELDS:
            return (
                isinstance(value, (list, tuple))
                and len(value) == 4
                and all(isinstance(v, int) and not isinstance(v, bool) for v in value)
            )
        return isinstance(value, str)

    def _active_window_layout(self):
        layout = self._copy_default_layout()
        custom = load_config().get("window_layout")
        if not isinstance(custom, dict):
            return layout
        for key in layout:
            value = custom.get(key)
            if not isinstance(value, dict):
                continue
            for field in self.LAYOUT_FIELDS:
                if field in value and self._valid_layout_value(field, value[field]):
                    layout[key][field] = value[field]
        return layout

    def _apply_window_placement(self, hwnd, x, y, width, height):
        """把窗口摆到指定位置和尺寸，并让控制台重新同步缓冲区。"""
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        elif not win32gui.IsWindowVisible(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
        win32gui.SetWindowPos(
            hwnd,
            0,
            x,
            y,
            width,
            height,
            win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER | win32con.SWP_FRAMECHANGED,
        )
        # WM_SIZE 的 lParam 要求客户区尺寸，而不是包含边框的外框尺寸。
        # 手动拖动窗口时 Windows 也会按客户区尺寸发送该消息。
        _, _, client_width, client_height = win32gui.GetClientRect(hwnd)
        size_lparam = win32api.MAKELONG(client_width, client_height)
        win32gui.SendMessage(hwnd, win32con.WM_SIZE, win32con.SIZE_RESTORED, size_lparam)
        win32gui.InvalidateRect(hwnd, None, True)
        win32gui.UpdateWindow(hwnd)
        if win32gui.GetClassName(hwnd) == "ConsoleWindowClass":
            self._sync_console_buffer(hwnd, client_width, client_height)
            # conhost may recalculate its viewport asynchronously in
            # response to WM_SIZE. Repeat after that pass and repaint.
            self.root.after(100, self._resync_console_window, hwnd)
            self.root.after(300, self._resync_console_window, hwnd)

    def _restore_window_layout(self):
        targets = self._find_target_windows(require_visible=False)
        layout = self._active_window_layout()
        restored = []
        missing = []
        notes = []
        for key, label in (("m2server", "M2Server"), ("client_console", "客户端控制台")):
            hwnd = targets.get(key)
            if not hwnd:
                missing.append(label)
                continue
            geometry = layout[key]
            try:
                x, y, width, height, note = self._clamped_window_position(geometry)
                self._apply_window_placement(hwnd, x, y, width, height)
                restored.append(label)
                if note:
                    notes.append(f"{label}：{note}")
            except (KeyError, TypeError, ValueError, OSError):
                missing.append(label)

        if missing:
            self.status_var.set(
                "窗口布局：已调整 " + ("、".join(restored) if restored else "无")
                + "；未找到或调整失败：" + "、".join(missing)
                + ("；" + "；".join(notes) if notes else "")
            )
        elif restored:
            message = "窗口布局已恢复：" + "、".join(restored)
            if notes:
                message += "；" + "；".join(notes)
            self.status_var.set(message)
        return targets

    def _resync_console_window(self, hwnd):
        if not win32gui.IsWindow(hwnd) or win32gui.GetClassName(hwnd) != "ConsoleWindowClass":
            return
        try:
            _, _, client_width, client_height = win32gui.GetClientRect(hwnd)
            self._sync_console_buffer(hwnd, client_width, client_height)
            win32gui.InvalidateRect(hwnd, None, True)
            win32gui.UpdateWindow(hwnd)
        except (OSError, pywintypes.error):
            pass

    def load_data(self):
        for w in self.items_frame.winfo_children():
            w.destroy()
        self.check_vars.clear()
        self.item_keys.clear()

        self.status_var.set("正在获取菜单...")
        self.root.update()

        items = self._fetch_reload_items()
        cfg = load_config()
        saved_selected = cfg.get("selected_items")
        has_saved = bool(saved_selected)
        # 旧配置保存的是老三端原始文本（带 & 与快捷键），统一归一化后再比对。
        saved_keys = {self._normalize_menu_text(t) for t in saved_selected} if has_saved else set()

        default_prefixes = [
            "物品数据", "怪物数据", "重载爆率", "重载套装",
            "Buff", "LuaFunc函数库", "LuaCond条件函数库",
            "QFunction", "QManage", "重载机器人", "所有NPC",
        ]

        for stable, display in items:
            if has_saved:
                checked = stable in saved_keys
            else:
                checked = any(stable.startswith(p) or p in stable for p in default_prefixes)
            var = tk.BooleanVar(value=checked)
            var.trace_add("write", self._on_check_changed)
            cb = ttk.Checkbutton(self.items_frame, text=display, variable=var)
            cb.pack(anchor="w", padx=5, pady=1)
            cb.bind("<MouseWheel>", self._on_mousewheel)
            self.check_vars[display] = var
            self.item_keys[display] = stable

        if not items:
            self.status_var.set("未找到 M2Server 窗口或重新加载子项")
        else:
            cnt = sum(1 for v in self.check_vars.values() if v.get())
            self.status_var.set(f"就绪，共 {len(items)} 项（已勾选 {cnt} 项），等待 Ctrl+S...")

    def _fetch_reload_items(self):
        """返回 [(稳定键, 界面显示文本)]。

        稳定键由 `_normalize_menu_text` 归一化得到，不含快捷键提示和加速键字母，
        因此老三端保存的勾选在新三端仍然有效；显示文本保留快捷键提示便于阅读。
        """
        target_hwnd = self._find_target_windows(require_visible=True).get("m2server")
        if not target_hwnd:
            return []

        self.m2_hwnd = target_hwnd
        _, pid = win32process.GetWindowThreadProcessId(self.m2_hwnd)
        try:
            pname = psutil.Process(pid).name()
            if pname.lower() != "m2server.exe":
                return []
        except:
            return []

        self.m2_pid = pid

        try:
            reload_menu = self._find_reload_menu()
            if not reload_menu:
                return []
            items = []
            for r in reload_menu.items():
                raw = r.text()
                stable = self._normalize_menu_text(raw)
                display = self._menu_display_text(raw)
                if not stable or not display:
                    continue
                items.append((stable, display))
            return items
        except:
            pass

        return []

    def start_polling(self):
        self.poll_running = True
        self.ctrl_s_was_pressed = False
        self._last_trigger = 0.0
        t = threading.Thread(target=self._poll_thread, daemon=True)
        t.start()

    def _poll_thread(self):
        ctypes.windll.user32.GetAsyncKeyState.restype = ctypes.c_short

        while self.poll_running:
            ctrl_down = bool(ctypes.windll.user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
            s_down = bool(ctypes.windll.user32.GetAsyncKeyState(VK_S) & 0x8000)
            now_pressed = ctrl_down and s_down

            if now_pressed and not self.ctrl_s_was_pressed:
                now = time.time()
                if now - self._last_trigger >= 1.0:
                    self._last_trigger = now
                    self.root.after(CTRL_S_TRIGGER_DELAY_MS, self.execute_checked)

            self.ctrl_s_was_pressed = now_pressed
            time.sleep(0.05)

    def _refresh_connection(self):
        # 执行/改字体时允许 M2 处于最小化状态；窗口判定里已含进程名与菜单结构校验，
        # 这里只需刷新句柄与 PID，避免 M2 重启后句柄过期。
        target_hwnd = self._find_target_windows(require_visible=False).get("m2server")
        if not target_hwnd:
            return False
        self.m2_hwnd = target_hwnd
        _, pid = win32process.GetWindowThreadProcessId(target_hwnd)
        self.m2_pid = pid
        return True

    def execute_checked(self):
        # Ctrl+S 时先恢复两个目标窗口布局，即使当前没有勾选重载项也执行。
        self._restore_window_layout()
        checked = [t for t, v in self.check_vars.items() if v.get()]
        if not checked:
            self.status_var.set("没有选中任何项目")
            return

        # 每次执行前重新扫描窗口句柄（防止M2重启后句柄过期）
        if not self._refresh_connection():
            self.status_var.set("未连接到 M2Server，请先刷新")
            return

        self.status_var.set(f"正在执行 {len(checked)} 个项目...")
        self.root.update()

        try:
            reload_menu = self._find_reload_menu()
            if not reload_menu:
                self.status_var.set("未找到重新加载菜单")
                return

            # 按归一化名字匹配：新老三端的加速键字母、快捷键后缀不同，同一项在
            # 两端算出来的稳定键相同，因此勾选可以跨版本复用。
            menu_items = []
            for r in reload_menu.items():
                raw = r.text()
                if not raw.strip():
                    continue
                menu_items.append((
                    self._normalize_menu_text(raw),
                    r,
                    self._menu_display_text(raw),
                ))

            for target_text in checked:
                stable = self.item_keys.get(target_text) or self._normalize_menu_text(target_text)
                for item_stable, item, display in menu_items:
                    if item_stable != stable:
                        continue
                    mid = item.item_id()
                    win32gui.PostMessage(self.m2_hwnd, win32con.WM_COMMAND, mid, 0)
                    self.status_var.set(f"执行: {display}")
                    self.root.update()
                    time.sleep(0.3)
                    break
                else:
                    self.status_var.set(f"菜单项未找到: {target_text}")
                    self.root.update()

            self.status_var.set("任务完成")
        except Exception as e:
            self.status_var.set(f"执行失败: {e}")

    def start_tray_icon(self):
        t = threading.Thread(target=self._tray_thread, daemon=True)
        t.start()

    def _tray_thread(self):
        try:
            image = Image.open(TRAY_ICON_PATH)
        except:
            image = Image.new("RGB", (64, 64), "#2f6fed")

        menu = pystray.Menu(
            pystray.MenuItem("显示", lambda icon, item: self.show_main_window(), default=True),
            pystray.MenuItem("退出", lambda icon, item: self.exit_app()),
        )
        self.tray_icon = pystray.Icon("M2ServerReload", image, "M2Server 重载管理", menu)
        self.tray_icon.run()

    def show_main_window(self):
        if self.root.winfo_exists():
            self.root.after(0, self._show_main_window)

    def _show_main_window(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(100, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def show_tray_menu(self):
        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, ID_TRAY_SHOW, "显示")
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, None)
        win32gui.AppendMenu(menu, win32con.MF_STRING, ID_TRAY_EXIT, "退出")
        pos = win32gui.GetCursorPos()
        win32gui.SetForegroundWindow(self.tray_hwnd)
        cmd = win32gui.TrackPopupMenu(
            menu,
            win32con.TPM_RIGHTBUTTON | 0x0100,  # TPM_RETURNCMD
            pos[0], pos[1], 0, self.tray_hwnd, None
        )
        win32gui.PostMessage(self.tray_hwnd, win32con.WM_NULL, 0, 0)
        if cmd == ID_TRAY_SHOW:
            self.show_main_window()
        elif cmd == ID_TRAY_EXIT:
            self.exit_app()

    def remove_tray_icon(self):
        if self.tray_icon:
            try:
                self.tray_icon.stop()
            except:
                pass

    def exit_app(self):
        self.poll_running = False
        self.running = False
        self.tray_running = False
        if self._auto_font_after_id:
            self.root.after_cancel(self._auto_font_after_id)
            self._auto_font_after_id = None
        self.remove_tray_icon()
        if self.tray_hwnd:
            try:
                win32gui.DestroyWindow(self.tray_hwnd)
            except:
                pass
        self.root.after(0, self.root.destroy)

    def on_closing(self):
        self.root.withdraw()


if __name__ == "__main__":
    App()
