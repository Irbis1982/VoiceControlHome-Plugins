# plugins/window_manager/plugin.py
"""Оконный менеджер: список окон, фокус, сворачивание/закрытие,
перемещение и приклеивание окон к краям экрана (Windows, ctypes user32)."""

import ctypes
import shutil
import subprocess
import sys
from ctypes import wintypes

from plugins.base_plugin import BasePlugin

SW_SHOWMAXIMIZED = 3
SW_SHOWMINIMIZED = 6
SW_RESTORE = 9
WM_CLOSE = 0x0010
SWP_NOZORDER = 0x0004


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _tool(name, description, properties, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
            },
        },
    }


def _normalize(text):
    return (text or "").lower().replace("ё", "е")


class WindowManagerPlugin(BasePlugin):
    name = "Оконный менеджер"
    version = "1.0"
    author = "VoiceControl Home"
    description = "Список открытых окон, фокус по названию, сворачивание/закрытие, перемещение и приклеивание к краям экрана"

    def get_tools(self):
        return [
            _tool("windows_list", "Показать список открытых окон с заголовками (и процессами).", {}),
            _tool("windows_focus",
                  "Сфокусироваться на окне по части заголовка, например 'браузер', 'winamp', 'калькулятор'.",
                  {"query": {"type": "string", "description": "Часть заголовка окна"}}, ["query"]),
            _tool("windows_minimize", "Свернуть окно по части заголовка.",
                  {"query": {"type": "string", "description": "Часть заголовка окна"}}, ["query"]),
            _tool("windows_close",
                  "Закрыть окно по части заголовка (программа может спросить про несохранённые данные).",
                  {"query": {"type": "string", "description": "Часть заголовка окна"}}, ["query"]),
            _tool("windows_maximize", "Развернуть окно на полный экран по части заголовка.",
                  {"query": {"type": "string", "description": "Часть заголовка окна"}}, ["query"]),
            _tool("windows_move",
                  "Переместить окно в точку (x, y); width/height — необязательный новый размер в пикселях.",
                  {"query": {"type": "string", "description": "Часть заголовка окна"},
                   "x": {"type": "integer"}, "y": {"type": "integer"},
                   "width": {"type": "integer"}, "height": {"type": "integer"}},
                  ["query", "x", "y"]),
            _tool("windows_snap",
                  "Приклеить окно к половине экрана: side=left или right, либо на весь экран side=full.",
                  {"query": {"type": "string", "description": "Часть заголовка окна"},
                   "side": {"type": "string", "enum": ["left", "right", "full"]}},
                  ["query", "side"]),
        ]

    def get_tool_handlers(self):
        return {
            "windows_list": lambda a: self._list_windows(),
            "windows_focus": lambda a: self._focus(a.get("query")),
            "windows_minimize": lambda a: self._window_action(a.get("query"), "minimize"),
            "windows_close": lambda a: self._window_action(a.get("query"), "close"),
            "windows_maximize": lambda a: self._window_action(a.get("query"), "maximize"),
            "windows_move": self._move,
            "windows_snap": self._snap,
        }

    def on_load(self):
        self.app.log("🪟 Плагин 'Оконный менеджер' загружен", "success")

    def on_unload(self):
        self.app.log("🪟 Плагин 'Оконный менеджер' выгружен", "info")

    # ---------- перечисление окон ----------

    @staticmethod
    def _run_text(argv, timeout=10):
        try:
            out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
            return out.stdout or ""
        except Exception:
            return ""

    @staticmethod
    def _as_escape(text):
        return str(text).replace("\\", "\\\\").replace('"', '\\"')

    def _enumerate_linux(self):
        if shutil.which("wmctrl"):
            windows = []
            for line in self._run_text(["wmctrl", "-l", "-p"]).splitlines():
                parts = line.split(None, 3)
                if len(parts) < 4:
                    continue
                win_id, _desktop, pid, title = parts
                windows.append({"id": win_id, "hwnd": 0, "title": title.strip(),
                                "pid": int(pid) if pid.isdigit() else 0, "process": ""})
            return windows
        if shutil.which("xdotool"):
            windows = []
            for win_id in self._run_text(["xdotool", "search", "--onlyvisible", "--name", "."]).split():
                title = self._run_text(["xdotool", "getwindowname", win_id]).strip()
                if not title:
                    continue
                pid_text = self._run_text(["xdotool", "getwindowpid", win_id]).strip()
                windows.append({"id": win_id, "hwnd": 0, "title": title,
                                "pid": int(pid_text) if pid_text.isdigit() else 0, "process": ""})
            return windows
        return []

    def _enumerate_macos(self):
        script = (
            'tell application "System Events"\n'
            ' set outText to ""\n'
            ' repeat with p in (every process whose background only is false)\n'
            '  try\n'
            '   repeat with w in windows of p\n'
            '    set outText to outText & (name of p) & "|" & (name of w) & linefeed\n'
            '   end repeat\n'
            '  end try\n'
            ' end repeat\n'
            ' return outText\n'
            'end tell'
        )
        windows = []
        for line in self._run_text(["osascript", "-e", script], timeout=15).splitlines():
            if "|" not in line:
                continue
            proc, title = line.split("|", 1)
            if title.strip():
                windows.append({"id": f"{proc}|{title}", "hwnd": 0,
                                "title": title.strip(), "pid": 0, "process": proc.strip()})
        return windows

    def _enumerate_windows(self):
        if sys.platform.startswith("linux"):
            return self._enumerate_linux()
        if sys.platform == "darwin":
            return self._enumerate_macos()
        user32 = ctypes.windll.user32
        results = []

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = buffer.value.strip()
            if not title:
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            results.append({"id": str(int(hwnd)), "hwnd": int(hwnd), "title": title,
                            "pid": int(pid.value), "process": ""})
            return True

        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(enum_proc(callback), 0)
        return results

    def _find_window(self, query):
        """(окно, None) или (None, словарь ошибки с кандидатами)."""
        query = (query or "").strip()
        if not query:
            return None, {"error": "Не указано название окна"}
        windows = self._enumerate_windows()
        if not windows:
            return None, {"error": "Открытых окон не найдено"}
        q = _normalize(query)
        scored = []
        for win in windows:
            title_norm = _normalize(win["title"])
            if q == title_norm:
                score = 100
            elif title_norm.startswith(q):
                score = 80
            elif q in title_norm:
                score = 60
            else:
                continue
            scored.append((score, win))
        if not scored:
            return None, {"error": f"Окно не найдено: {query}",
                          "open_windows": [w["title"] for w in windows[:15]]}
        scored.sort(key=lambda item: -item[0])
        top_score = scored[0][0]
        top = [win for score, win in scored if score == top_score]
        if len(top) > 1:
            return None, {"error": "Несколько окон совпадают, уточни название:",
                          "candidates": [w["title"] for w in top]}
        return top[0], None

    # ---------- действия ----------

    def _show(self, hwnd, cmd):
        ctypes.windll.user32.ShowWindow(wintypes.HWND(hwnd), cmd)

    # ---------- платформенные действия (Linux/macOS) ----------

    def _platform_action(self, win, action):
        wid = str(win.get("id", ""))
        if sys.platform.startswith("linux"):
            if shutil.which("xdotool"):
                cmds = {
                    "focus": ["xdotool", "windowactivate", wid],
                    "close": ["xdotool", "windowclose", wid],
                    "minimize": ["xdotool", "windowminimize", wid],
                    "maximize": ["xdotool", "windowactivate", wid],
                }
                if action == "maximize":
                    self._run_text(["xdotool", "windowactivate", wid])
                    self._run_text(["xdotool", "key", "super+Up"])
                    return {"success": True, "action": action, "window": win["title"]}
                self._run_text(cmds[action])
                return {"success": True, "action": action, "window": win["title"]}
            if shutil.which("wmctrl"):
                if action == "focus":
                    self._run_text(["wmctrl", "-i", "-a", wid])
                elif action == "close":
                    self._run_text(["wmctrl", "-i", "-c", wid])
                elif action == "minimize":
                    self._run_text(["wmctrl", "-i", "-r", wid, "-b", "add,hidden"])
                elif action == "maximize":
                    self._run_text(["wmctrl", "-i", "-r", wid, "-b",
                                    "add,maximized_vert,maximized_horz"])
                return {"success": True, "action": action, "window": win["title"]}
            return {"error": "Для Linux нужен wmctrl или xdotool"}
        if sys.platform == "darwin":
            proc = self._as_escape(win.get("process", ""))
            title = self._as_escape(win["title"])
            scripts = {
                "focus": f'tell application "{proc}" to activate',
                "close": (f'tell application "System Events" to tell process "{proc}" '
                          f'to close window "{title}"'),
                "minimize": (f'tell application "System Events" to tell process "{proc}" '
                             f'to set miniaturized of window "{title}" to true'),
                "maximize": (f'tell application "System Events" to tell process "{proc}" '
                             f'to set zoomed of window "{title}" to true'),
            }
            self._run_text(["osascript", "-e", scripts[action]], timeout=15)
            return {"success": True, "action": action, "window": win["title"]}
        return {"error": "Платформа не поддерживается оконным менеджером"}

    def _platform_move(self, win, x, y, width, height):
        if sys.platform.startswith("linux"):
            wid = str(win.get("id", ""))
            if shutil.which("xdotool"):
                self._run_text(["xdotool", "windowmove", wid, str(x), str(y)])
                if width and height:
                    self._run_text(["xdotool", "windowsize", wid, str(width), str(height)])
                return {"success": True, "window": win["title"],
                        "rect": {"x": x, "y": y, "width": width, "height": height}}
            if shutil.which("wmctrl"):
                w = width if width else -1
                h = height if height else -1
                self._run_text(["wmctrl", "-i", "-r", wid, "-e", f"0,{x},{y},{w},{h}"])
                return {"success": True, "window": win["title"],
                        "rect": {"x": x, "y": y, "width": width, "height": height}}
            return {"error": "Для Linux нужен wmctrl или xdotool"}
        if sys.platform == "darwin":
            proc = self._as_escape(win.get("process", ""))
            title = self._as_escape(win["title"])
            script = (f'tell application "System Events" to tell process "{proc}" '
                      f'to set position of window "{title}" to {{{x}, {y}}}')
            self._run_text(["osascript", "-e", script], timeout=15)
            if width and height:
                script = (f'tell application "System Events" to tell process "{proc}" '
                          f'to set size of window "{title}" to {{{width}, {height}}}')
                self._run_text(["osascript", "-e", script], timeout=15)
            return {"success": True, "window": win["title"],
                    "rect": {"x": x, "y": y, "width": width, "height": height}}
        return {"error": "Платформа не поддерживается оконным менеджером"}

    def _work_area_nonwindows(self):
        if sys.platform.startswith("linux") and shutil.which("xdotool"):
            parts = self._run_text(["xdotool", "getdisplaygeometry"]).split()
            if len(parts) == 2:
                return 0, 0, int(parts[0]), int(parts[1])
        if sys.platform == "darwin":
            out = self._run_text(
                ["osascript", "-e", 'tell application "Finder" to get bounds of window of desktop'],
                timeout=15)
            nums = [int(n) for n in out.replace(",", " ").split() if n.lstrip("-").isdigit()]
            if len(nums) >= 4:
                return nums[0], nums[1], nums[2] - nums[0], nums[3] - nums[1]
        return 0, 0, 1920, 1080

    def _focus(self, query):
        win, error = self._find_window(query)
        if error:
            return error
        if not sys.platform.startswith("win"):
            result = self._platform_action(win, "focus")
            if result.get("success"):
                return {"success": True, "focused": win["title"]}
            return result
        user32 = ctypes.windll.user32
        if user32.IsIconic(wintypes.HWND(win["hwnd"])):
            self._show(win["hwnd"], SW_RESTORE)
        user32.SetForegroundWindow(wintypes.HWND(win["hwnd"]))
        return {"success": True, "focused": win["title"]}

    def _window_action(self, query, action):
        win, error = self._find_window(query)
        if error:
            return error
        if not sys.platform.startswith("win"):
            return self._platform_action(win, action)
        hwnd = wintypes.HWND(win["hwnd"])
        if action == "minimize":
            self._show(win["hwnd"], SW_SHOWMINIMIZED)
        elif action == "maximize":
            self._show(win["hwnd"], SW_SHOWMAXIMIZED)
        elif action == "close":
            ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return {"success": True, "action": action, "window": win["title"]}

    def _move(self, args):
        win, error = self._find_window(args.get("query"))
        if error:
            return error
        try:
            x, y = int(args.get("x")), int(args.get("y"))
            width = int(args["width"]) if args.get("width") is not None else None
            height = int(args["height"]) if args.get("height") is not None else None
        except (TypeError, ValueError):
            return {"error": "x, y (и width/height, если заданы) должны быть числами"}
        if not sys.platform.startswith("win"):
            return self._platform_move(win, x, y, width, height)
        hwnd = wintypes.HWND(win["hwnd"])
        if width is None or height is None:
            rect = _RECT()
            if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return {"error": f"Не удалось узнать размер окна: {win['title']}"}
            width = width or (rect.right - rect.left)
            height = height or (rect.bottom - rect.top)
        ok = ctypes.windll.user32.SetWindowPos(hwnd, None, x, y, width, height, SWP_NOZORDER)
        if not ok:
            return {"error": f"Не удалось переместить окно: {win['title']}"}
        return {"success": True, "window": win["title"],
                "rect": {"x": x, "y": y, "width": width, "height": height}}

    def _snap(self, args):
        side = (args.get("side") or "").strip().lower()
        if side not in ("left", "right", "full"):
            return {"error": "side должен быть left, right или full"}
        win, error = self._find_window(args.get("query"))
        if error:
            return error
        if not sys.platform.startswith("win"):
            if side == "full":
                self._platform_action(win, "maximize")
                return {"success": True, "window": win["title"], "side": side}
            left, top, screen_w, screen_h = self._work_area_nonwindows()
            half = screen_w // 2
            x = left if side == "left" else left + half
            width = half if side == "left" else screen_w - half
            result = self._platform_move(win, x, top, width, screen_h)
            if result.get("success"):
                result["side"] = side
            return result
        hwnd = wintypes.HWND(win["hwnd"])
        if side == "full":
            self._show(win["hwnd"], SW_SHOWMAXIMIZED)
            return {"success": True, "window": win["title"], "side": side}
        work = _RECT()
        if not ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(work), 0):
            return {"error": "Не удалось узнать рабочую область экрана"}
        screen_w = work.right - work.left
        half = screen_w // 2
        if side == "left":
            x, width = work.left, half
        else:
            x, width = work.left + half, screen_w - half
        if ctypes.windll.user32.IsIconic(hwnd):
            self._show(win["hwnd"], SW_RESTORE)
        ok = ctypes.windll.user32.SetWindowPos(
            hwnd, None, x, work.top, width, work.bottom - work.top, SWP_NOZORDER)
        if not ok:
            return {"error": f"Не удалось приклеить окно: {win['title']}"}
        return {"success": True, "window": win["title"], "side": side,
                "rect": {"x": x, "y": work.top, "width": width,
                         "height": work.bottom - work.top}}

    def _list_windows(self, args=None):
        if sys.platform.startswith("linux") and not shutil.which("wmctrl") and not shutil.which("xdotool"):
            return {"error": "Для списка окон на Linux нужен wmctrl или xdotool"}
        try:
            windows = self._enumerate_windows()
        except Exception as e:
            return {"error": f"Ошибка перечисления окон: {e}"}
        return {"success": True, "count": len(windows),
                "windows": [{"title": w["title"], "pid": w["pid"]} for w in windows]}
