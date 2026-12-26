# plugins/window_manager/plugin.py
"""Оконный менеджер: список окон, фокус, сворачивание/закрытие,
перемещение и приклеивание окон к краям экрана (Windows, ctypes user32)."""

import ctypes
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

    def _enumerate_windows(self):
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
            results.append({"hwnd": int(hwnd), "title": title, "pid": int(pid.value)})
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

    def _focus(self, query):
        win, error = self._find_window(query)
        if error:
            return error
        user32 = ctypes.windll.user32
        if user32.IsIconic(wintypes.HWND(win["hwnd"])):
            self._show(win["hwnd"], SW_RESTORE)
        user32.SetForegroundWindow(wintypes.HWND(win["hwnd"]))
        return {"success": True, "focused": win["title"]}

    def _window_action(self, query, action):
        win, error = self._find_window(query)
        if error:
            return error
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
        try:
            windows = self._enumerate_windows()
        except Exception as e:
            return {"error": f"Ошибка перечисления окон: {e}"}
        return {"success": True, "count": len(windows),
                "windows": [{"title": w["title"], "pid": w["pid"]} for w in windows]}
