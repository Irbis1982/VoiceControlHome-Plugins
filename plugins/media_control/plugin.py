# plugins/media_control/plugin.py
"""Медиа-плагин: play/pause/next/prev/stop, громкость, вкладки браузера,
поиск на YouTube. Медиа-клавиши работают с любым активным плеером/браузером,
вкладки — с сфокусированным окном браузера (Chrome и др.)."""

import ctypes
import time
from urllib.parse import quote_plus, urlparse

from plugins.base_plugin import BasePlugin

VK_MEDIA_NEXT = 0xB0
VK_MEDIA_PREV = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF


def _press_key(vk):
    user32 = ctypes.windll.user32
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP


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


class MediaControlPlugin(BasePlugin):
    name = "Медиа и браузер"
    version = "1.0"
    author = "VoiceControl Home"
    description = "Управление воспроизведением, вкладками браузера и поиск видео на YouTube"

    def get_tools(self):
        return [
            _tool("media_play_pause", "Поставить на паузу или продолжить воспроизведение (медиаклавиша).", {}),
            _tool("media_next", "Следующий трек/видео (медиаклавиша).", {}),
            _tool("media_prev", "Предыдущий трек/видео (медиаклавиша).", {}),
            _tool("media_stop", "Остановить воспроизведение (медиаклавиша).", {}),
            _tool("media_volume",
                  "Громкость медиа-клавишами: action=up/down/mute, steps — число нажатий (1-20).",
                  {"action": {"type": "string", "enum": ["up", "down", "mute"]},
                   "steps": {"type": "integer", "description": "Число нажатий"}}, ["action"]),
            _tool("media_youtube_search",
                  "Найти видео на YouTube по запросу и открыть результаты в браузере.",
                  {"query": {"type": "string", "description": "Что искать, например: lofi радио"}}, ["query"]),
            _tool("media_browser_new_tab",
                  "Открыть новую вкладку в активном окне браузера. url — необязательно; без него — сайт по умолчанию из настроек плагина.",
                  {"url": {"type": "string", "description": "URL для новой вкладки (опционально)"}}),
            _tool("media_browser_close_tab", "Закрыть активную вкладку браузера (Ctrl+W).", {}),
            _tool("media_browser_next_tab", "Перейти к следующей вкладке браузера (Ctrl+Tab).", {}),
            _tool("media_browser_prev_tab", "Перейти к предыдущей вкладке браузера (Ctrl+Shift+Tab).", {}),
            _tool("media_browser_reload", "Обновить страницу в активной вкладке браузера (F5).", {}),
        ]

    def get_tool_handlers(self):
        return {
            "media_play_pause": lambda a: self._media_key(VK_MEDIA_PLAY_PAUSE, "play_pause"),
            "media_next": lambda a: self._media_key(VK_MEDIA_NEXT, "next"),
            "media_prev": lambda a: self._media_key(VK_MEDIA_PREV, "prev"),
            "media_stop": lambda a: self._media_key(VK_MEDIA_STOP, "stop"),
            "media_volume": self._volume,
            "media_youtube_search": self._youtube_search,
            "media_browser_new_tab": self._new_tab,
            "media_browser_close_tab": lambda a: self._browser_hotkey(["ctrl", "w"], "close_tab"),
            "media_browser_next_tab": lambda a: self._browser_hotkey(["ctrl", "tab"], "next_tab"),
            "media_browser_prev_tab": lambda a: self._browser_hotkey(["ctrl", "shift", "tab"], "prev_tab"),
            "media_browser_reload": lambda a: self._browser_hotkey(["f5"], "reload"),
        }

    def get_config_schema(self):
        return {
            "default_site": {
                "type": "string",
                "label": "Сайт по умолчанию для новой вкладки (пусто — просто новая вкладка)",
                "default": "",
            },
        }

    def on_load(self):
        self.app.log("🎵 Плагин 'Медиа и браузер' загружен", "success")

    def on_unload(self):
        self.app.log("🎵 Плагин 'Медиа и браузер' выгружен", "info")

    # ---------- реализации ----------

    def _media_key(self, vk, name):
        _press_key(vk)
        return {"success": True, "action": name}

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

    def _youtube_search(self, args):
        query = (args.get("query") or "").strip()
        if not query:
            return {"error": "Не указан поисковый запрос"}
        url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
        try:
            import os
            os.startfile(url)  # noqa: S606
            return {"success": True, "query": query, "url": url}
        except Exception as e:
            return {"error": f"Ошибка открытия YouTube: {e}"}

    def _browser_hotkey(self, keys, name):
        try:
            import pyautogui
            pyautogui.hotkey(*keys)
            return {"success": True, "action": name}
        except Exception as e:
            return {"error": f"Ошибка управления браузером: {e}"}

    def _new_tab(self, args):
        url = (args.get("url") or "").strip()
        if not url:
            url = (self.config.get("default_site") or "").strip()
        if url:
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                return {"error": "Нужен корректный URL с http/https"}
        try:
            import pyautogui
            pyautogui.hotkey("ctrl", "t")
            time.sleep(0.3)
            if url:
                pyautogui.hotkey("ctrl", "l")
                pyautogui.typewrite(url, interval=0.02)
                pyautogui.press("enter")
            return {"success": True, "url": url or None}
        except Exception as e:
            return {"error": f"Ошибка новой вкладки: {e}"}
