# plugins/pc_control/plugin.py
"""Плагин управления компьютером: громкость, блокировка, скриншот,
запуск программ/URL, буфер обмена, информация о системе, питание."""

import ctypes
import os
import platform
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from plugins.base_plugin import BasePlugin

# Виртуальные коды клавиш громкости/медиа
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF


def _press_key(vk):
    user32 = ctypes.windll.user32
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP


def _expand(path):
    if not path:
        return None
    return os.path.expandvars(os.path.expanduser(str(path).strip()))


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


class PCControlPlugin(BasePlugin):
    name = "Управление компьютером"
    version = "1.0"
    author = "VoiceControl Home"
    description = "Громкость, блокировка, скриншот, запуск программ, буфер обмена, информация о системе"

    def get_tools(self):
        return [
            _tool("pc_volume",
                  "Изменить громкость: action=up/down/mute, steps — число нажатий (1-20, по умолчанию 5).",
                  {"action": {"type": "string", "enum": ["up", "down", "mute"]},
                   "steps": {"type": "integer", "description": "Число нажатий клавиши громкости"}},
                  ["action"]),
            _tool("pc_lock", "Заблокировать компьютер (экран блокировки Windows).", {}),
            _tool("pc_screenshot",
                  "Сделать снимок экрана и сохранить PNG. path можно не указывать — сохранится в папку скриншотов из настроек.",
                  {"path": {"type": "string", "description": "Куда сохранить PNG (опционально)"}}),
            _tool("pc_open_app",
                  "Запустить программу по имени (notepad, calc, chrome) или по пути к exe.",
                  {"app": {"type": "string", "description": "Имя программы или путь к exe"}}, ["app"]),
            _tool("pc_open_url",
                  "Открыть URL в браузере по умолчанию. Только http/https.",
                  {"url": {"type": "string", "description": "URL, например https://example.com"}}, ["url"]),
            _tool("pc_system_info",
                  "Информация о компьютере: ОС, процессор, диск, время работы, температура не поддерживается.",
                  {}),
            _tool("pc_clipboard",
                  "Работа с буфером обмена: action=get — прочитать, action=set — записать текст.",
                  {"action": {"type": "string", "enum": ["get", "set"]},
                   "text": {"type": "string", "description": "Текст для записи (action=set)"}},
                  ["action"]),
            _tool("pc_power",
                  "Питание: action=sleep/shutdown/restart. Выполняется ТОЛЬКО при confirm=true — всегда уточняй подтверждение у пользователя.",
                  {"action": {"type": "string", "enum": ["sleep", "shutdown", "restart"]},
                   "confirm": {"type": "boolean", "description": "Явное подтверждение пользователя"}},
                  ["action", "confirm"]),
        ]

    def get_tool_handlers(self):
        return {
            "pc_volume": self._volume,
            "pc_lock": self._lock,
            "pc_screenshot": self._screenshot,
            "pc_open_app": self._open_app,
            "pc_open_url": self._open_url,
            "pc_system_info": self._system_info,
            "pc_clipboard": self._clipboard,
            "pc_power": self._power,
        }

    def get_config_schema(self):
        return {
            "screenshot_dir": {
                "type": "string",
                "label": "Папка для скриншотов (пусто — %USERPROFILE%/Pictures/VoiceControlHome)",
                "default": "",
            },
        }

    def on_load(self):
        self.app.log("🖥️ Плагин 'Управление компьютером' загружен", "success")

    def on_unload(self):
        self.app.log("🖥️ Плагин 'Управление компьютером' выгружен", "info")

    # ---------- реализации ----------

    def _volume(self, args):
        action = (args.get("action") or "").lower()
        steps = max(1, min(20, int(args.get("steps") or 5)))
        if action == "mute":
            _press_key(VK_VOLUME_MUTE)
            return {"success": True, "action": "mute"}
        vk = {"up": VK_VOLUME_UP, "down": VK_VOLUME_DOWN}.get(action)
        if vk is None:
            return {"error": f"Неизвестное действие громкости: {action}"}
        for _ in range(steps):
            _press_key(vk)
        return {"success": True, "action": action, "steps": steps}

    def _lock(self, args):
        ctypes.windll.user32.LockWorkStation()
        return {"success": True, "action": "locked"}

    def _screenshot(self, args):
        try:
            from PIL import ImageGrab
        except ImportError:
            return {"error": "Нужен Pillow (PIL.ImageGrab) — он есть в requirements.txt"}
        path = _expand(args.get("path"))
        if not path:
            folder = _expand(self.config.get("screenshot_dir"))
            if not folder:
                folder = str(Path.home() / "Pictures" / "VoiceControlHome")
            path = str(Path(folder) / f"screenshot_{datetime.now():%Y%m%d_%H%M%S}.png")
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            ImageGrab.grab().save(path)
            return {"success": True, "path": path}
        except Exception as e:
            return {"error": f"Ошибка скриншота: {e}"}

    def _open_app(self, args):
        app = (args.get("app") or "").strip()
        if not app:
            return {"error": "Не указана программа"}
        expanded = _expand(app) or app
        target = expanded if (Path(expanded).exists() or os.sep in expanded or ":" in expanded) else shutil.which(expanded)
        if not target:
            target = shutil.which(expanded + ".exe")
        if not target:
            return {"error": f"Программа не найдена: {app}"}
        try:
            if target.lower().endswith(".exe"):
                subprocess.Popen([target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                os.startfile(target)  # noqa: S606 — запуск по команде пользователя
            return {"success": True, "app": app, "path": target}
        except Exception as e:
            return {"error": f"Ошибка запуска: {e}"}

    def _open_url(self, args):
        url = (args.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return {"error": "Нужен корректный URL с http/https"}
        try:
            os.startfile(url)  # noqa: S606
            return {"success": True, "url": url}
        except Exception as e:
            return {"error": f"Ошибка открытия URL: {e}"}

    def _system_info(self, args):
        disk = shutil.disk_usage("C:\\")
        uptime_sec = ctypes.windll.kernel32.GetTickCount64() // 1000
        return {
            "os": platform.platform(),
            "computer": platform.node(),
            "processor": platform.processor() or "не определён",
            "disk_total_gb": round(disk.total / 2**30, 1),
            "disk_free_gb": round(disk.free / 2**30, 1),
            "uptime_hours": round(uptime_sec / 3600, 1),
        }

    def _clipboard(self, args):
        action = (args.get("action") or "").lower()
        if action not in ("get", "set"):
            return {"error": f"Неизвестное действие: {action}"}
        text = args.get("text") or ""
        try:
            import pyperclip
            if action == "get":
                return {"success": True, "text": pyperclip.paste()}
            pyperclip.copy(text)
            return {"success": True, "length": len(text)}
        except ImportError:
            pass  # фолбэк на нативный буфер обмена Windows (CF_UNICODETEXT)
        try:
            return self._clipboard_native(action, text)
        except Exception as e:
            return {"error": f"Ошибка буфера обмена: {e}"}

    @staticmethod
    def _clipboard_native(action, text):
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        # На 64 битах без restype указатели обрежутся до int — задаём явно.
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.SetClipboardData.restype = ctypes.c_void_p
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
        if not user32.OpenClipboard(None):
            return {"error": "Не удалось открыть буфер обмена"}
        try:
            if action == "set":
                data = (text + "\0").encode("utf-16-le")
                handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                ptr = kernel32.GlobalLock(handle)
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(handle)
                user32.EmptyClipboard()
                user32.SetClipboardData(CF_UNICODETEXT, handle)
                return {"success": True, "length": len(text)}
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return {"success": True, "text": ""}
            ptr = kernel32.GlobalLock(handle)
            try:
                value = ctypes.c_wchar_p(ptr).value or ""
            finally:
                kernel32.GlobalUnlock(handle)
            return {"success": True, "text": value}
        finally:
            user32.CloseClipboard()

    def _power(self, args):
        action = (args.get("action") or "").lower()
        if args.get("confirm") is not True:
            return {"error": "Требуется явное подтверждение: confirm=true. "
                              "Сначала спроси пользователя и только потом вызывай снова."}
        try:
            if action == "sleep":
                ctypes.windll.powrprof.SetSuspendState(False, True, False)
                return {"success": True, "action": "sleep"}
            if action == "shutdown":
                subprocess.Popen(["shutdown", "/s", "/t", "60"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return {"success": True, "action": "shutdown", "delay_seconds": 60,
                        "note": "Отмена: shutdown /a"}
            if action == "restart":
                subprocess.Popen(["shutdown", "/r", "/t", "60"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return {"success": True, "action": "restart", "delay_seconds": 60,
                        "note": "Отмена: shutdown /a"}
            return {"error": f"Неизвестное действие питания: {action}"}
        except Exception as e:
            return {"error": f"Ошибка питания: {e}"}
