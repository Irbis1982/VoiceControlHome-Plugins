# plugins/pc_control/plugin.py
"""Плагин управления компьютером: громкость, блокировка, скриншот,
запуск программ/URL, буфер обмена, информация о системе, питание."""

import ctypes
import os
import platform
import shutil
import subprocess
import sys
import time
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


def _open_external(target):
    try:
        from platform_utils import open_external
        return open_external(target)
    except Exception:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif sys.platform.startswith("linux"):
            subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.startfile(target)  # noqa: S606
        return True


def _run_ok(argv):
    try:
        return subprocess.run(argv, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except Exception:
        return False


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
    version = "1.1"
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
        if sys.platform.startswith("win"):
            if action == "mute":
                _press_key(VK_VOLUME_MUTE)
                return {"success": True, "action": "mute"}
            vk = {"up": VK_VOLUME_UP, "down": VK_VOLUME_DOWN}.get(action)
            if vk is None:
                return {"error": f"Неизвестное действие громкости: {action}"}
            for _ in range(steps):
                _press_key(vk)
            return {"success": True, "action": action, "steps": steps}
        if sys.platform == "darwin":
            if action == "mute":
                ok = _run_ok(["osascript", "-e",
                              "set volume output muted (not output muted)"])
            elif action in ("up", "down"):
                delta = steps * 5 if action == "up" else -steps * 5
                ok = _run_ok(["osascript", "-e",
                              f"set volume output volume (output volume + ({delta}))"])
            else:
                return {"error": f"Неизвестное действие громкости: {action}"}
            return ({"success": True, "action": action, "steps": steps} if ok
                    else {"error": "Не удалось изменить громкость (osascript)"})
        # Linux: pactl (PulseAudio/PipeWire) или wpctl
        if shutil.which("pactl"):
            if action == "mute":
                ok = _run_ok(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])
            elif action in ("up", "down"):
                sign = "+" if action == "up" else "-"
                ok = _run_ok(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{sign}{steps * 5}%"])
            else:
                return {"error": f"Неизвестное действие громкости: {action}"}
            return ({"success": True, "action": action, "steps": steps} if ok
                    else {"error": "Не удалось изменить громкость (pactl)"})
        if shutil.which("wpctl") and action in ("up", "down", "mute"):
            vol = f"{steps * 0.05:.2f}{'+' if action == 'up' else '-'}"
            ok = _run_ok(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"]) if action == "mute" \
                else _run_ok(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", vol])
            return ({"success": True, "action": action, "steps": steps} if ok
                    else {"error": "Не удалось изменить громкость (wpctl)"})
        return {"error": "Громкость на этой платформе недоступна: установите pactl/wpctl (Linux)"}

    def _lock(self, args):
        try:
            from platform_utils import lock_workstation
            ok = lock_workstation()
        except Exception:
            if sys.platform.startswith("win"):
                ctypes.windll.user32.LockWorkStation()
                ok = True
            else:
                ok = False
        if not ok:
            return {"error": "Не удалось заблокировать экран на этой платформе"}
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
            if target.lower().endswith(".app"):
                _open_external(target)
            elif target.lower().endswith(".exe") or (sys.platform.startswith("win") is False and os.access(target, os.X_OK)):
                subprocess.Popen([target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                _open_external(target)
            return {"success": True, "app": app, "path": target}
        except Exception as e:
            return {"error": f"Ошибка запуска: {e}"}

    def _open_url(self, args):
        url = (args.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return {"error": "Нужен корректный URL с http/https"}
        try:
            _open_external(url)
            return {"success": True, "url": url}
        except Exception as e:
            return {"error": f"Ошибка открытия URL: {e}"}

    @staticmethod
    def _uptime_seconds():
        try:
            if sys.platform.startswith("win"):
                return ctypes.windll.kernel32.GetTickCount64() // 1000
            if sys.platform == "darwin":
                out = subprocess.run(["sysctl", "-n", "kern.boottime"],
                                     capture_output=True, text=True, timeout=5)
                sec = int((out.stdout or "").split("sec = ")[-1].split()[0])
                return max(0, int(time.time()) - sec)
            return int(float(Path("/proc/uptime").read_text().split()[0]))
        except Exception:
            return 0

    def _system_info(self, args):
        disk = shutil.disk_usage(Path.home().anchor or "/")
        uptime_sec = self._uptime_seconds()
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
        if not sys.platform.startswith("win"):
            raise RuntimeError("нативный буфер обмена только для Windows; установите pyperclip")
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
                try:
                    from platform_utils import suspend_computer
                    ok = suspend_computer()
                except Exception:
                    ok = False
                if ok:
                    return {"success": True, "action": "sleep"}
                return {"error": "Не удалось перевести компьютер в сон на этой платформе"}
            if action in ("shutdown", "restart"):
                if sys.platform.startswith("win"):
                    flag = "/s" if action == "shutdown" else "/r"
                    subprocess.Popen(["shutdown", flag, "/t", "60"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return {"success": True, "action": action, "delay_seconds": 60,
                            "note": "Отмена: shutdown /a"}
                if sys.platform == "darwin":
                    flag = "-h" if action == "shutdown" else "-r"
                    subprocess.Popen(["shutdown", flag, "now"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return {"success": True, "action": action}
                verb = "poweroff" if action == "shutdown" else "reboot"
                subprocess.Popen(["systemctl", verb],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return {"success": True, "action": action}
            return {"error": f"Неизвестное действие питания: {action}"}
        except Exception as e:
            return {"error": f"Ошибка питания: {e}"}
