# plugins/macros/plugin.py
"""Плагин макросов и горячих клавиш (в духе VoiceAttack).

Инструменты: горячие клавиши, нажатие клавиши, ввод текста, клик мыши,
прокрутка и запуск именованных макросов. Макрос — список шагов в config.json:

    "macros": {
        "мой_макрос": [
            {"hotkey": ["ctrl", "s"]},
            {"press": "enter"},
            {"type": "текст"},
            {"wait": 0.5},
            {"open_url": "https://example.com"},
            {"open_app": "notepad"},
            {"click": [800, 400]},
            {"scroll": -5}
        ]
    }

LLM может запускать готовые макросы (macro_run) и отдельные действия
(macro_hotkey/macro_press/macro_type_text/macro_click/macro_scroll).
"""

import os
import subprocess
import sys
import time

from plugins.base_plugin import BasePlugin

MAX_STEPS = 50
MAX_WAIT = 10.0  # секунд на один шаг wait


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


class MacrosPlugin(BasePlugin):
    name = "Макросы и горячие клавиши"
    version = "1.1"
    author = "VoiceControl Home"
    description = "Горячие клавиши, ввод текста, клики мыши и именованные макросы из config.json"

    def get_tools(self):
        return [
            _tool("macro_hotkey",
                  "Нажать комбинацию клавиш одновременно, например ['ctrl','shift','s'] или ['win','r'].",
                  {"keys": {"type": "array", "items": {"type": "string"},
                            "description": "Клавиши комбинации, например ['ctrl','c']"}}, ["keys"]),
            _tool("macro_press",
                  "Нажать одну клавишу: enter, tab, esc, space, f1-f12, стрелки и т.п.",
                  {"key": {"type": "string", "description": "Имя клавиши"}}, ["key"]),
            _tool("macro_type_text",
                  "Напечатать текст как с клавиатуры (в активное окно).",
                  {"text": {"type": "string", "description": "Текст для ввода"}}, ["text"]),
            _tool("macro_click",
                  "Кликнуть мышью по координатам экрана (x, y). double=true — двойной клик.",
                  {"x": {"type": "integer"}, "y": {"type": "integer"},
                   "double": {"type": "boolean", "description": "Двойной клик"}}, ["x", "y"]),
            _tool("macro_scroll",
                  "Прокрутить колесо мыши: dy>0 вверх, dy<0 вниз (щелчков, обычно от -10 до 10).",
                  {"dy": {"type": "integer", "description": "Число щелчков колеса"}}, ["dy"]),
            _tool("macro_list",
                  "Показать список именованных макросов из настроек плагина.", {}),
            _tool("macro_run",
                  "Запустить именованный макрос из настроек плагина (список — macro_list).",
                  {"name": {"type": "string", "description": "Имя макроса"}}, ["name"]),
        ]

    def get_tool_handlers(self):
        return {
            "macro_hotkey": self._hotkey,
            "macro_press": self._press,
            "macro_type_text": self._type_text,
            "macro_click": self._click,
            "macro_scroll": self._scroll,
            "macro_list": self._list,
            "macro_run": self._run,
        }

    def get_config_schema(self):
        return {
            "type_interval": {
                "type": "number",
                "label": "Пауза между символами при вводе текста (сек)",
                "default": 0.02,
            },
        }

    def on_load(self):
        self.app.log("⌨️ Плагин 'Макросы и горячие клавиши' загружен", "success")

    def on_unload(self):
        self.app.log("⌨️ Плагин 'Макросы и горячие клавиши' выгружен", "info")

    @staticmethod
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

    # ---------- базовые действия ----------

    @staticmethod
    def _pyautogui():
        import pyautogui  # есть в requirements.txt; FAILSAFE включён по умолчанию
        return pyautogui

    def _hotkey(self, args):
        keys = [str(k).lower() for k in (args.get("keys") or []) if str(k).strip()]
        if not keys:
            return {"error": "Не указана комбинация клавиш"}
        try:
            self._pyautogui().hotkey(*keys)
            return {"success": True, "keys": keys}
        except Exception as e:
            return {"error": f"Ошибка горячих клавиш: {e}"}

    def _press(self, args):
        key = (args.get("key") or "").strip().lower()
        if not key:
            return {"error": "Не указана клавиша"}
        try:
            self._pyautogui().press(key)
            return {"success": True, "key": key}
        except Exception as e:
            return {"error": f"Ошибка нажатия клавиши: {e}"}

    def _type_text(self, args):
        text = args.get("text") or ""
        if not text:
            return {"error": "Пустой текст"}
        interval = float(self.config.get("type_interval", 0.02) or 0)
        try:
            self._pyautogui().typewrite(text, interval=interval)
            return {"success": True, "length": len(text)}
        except Exception as e:
            return {"error": f"Ошибка ввода текста: {e}"}

    def _click(self, args):
        try:
            x, y = int(args.get("x")), int(args.get("y"))
        except (TypeError, ValueError):
            return {"error": "Нужны числовые координаты x и y"}
        try:
            self._pyautogui().click(x, y, clicks=2 if args.get("double") else 1)
            return {"success": True, "x": x, "y": y}
        except Exception as e:
            return {"error": f"Ошибка клика: {e}"}

    def _scroll(self, args):
        try:
            dy = int(args.get("dy"))
        except (TypeError, ValueError):
            return {"error": "Нужен числовой dy"}
        dy = max(-50, min(50, dy))
        try:
            self._pyautogui().scroll(dy)
            return {"success": True, "dy": dy}
        except Exception as e:
            return {"error": f"Ошибка прокрутки: {e}"}

    # ---------- именованные макросы ----------

    def _macros(self):
        macros = self.config.get("macros") or {}
        return macros if isinstance(macros, dict) else {}

    def _list(self, args):
        return {"macros": sorted(self._macros().keys())}

    def _run(self, args):
        name = (args.get("name") or "").strip()
        steps = self._macros().get(name)
        if steps is None:
            return {"error": f"Макрос не найден: {name}. Доступны: {', '.join(self._list({})['macros']) or 'нет'}"}
        return self._run_steps(name, steps)

    def _run_steps(self, name, steps):
        if not isinstance(steps, list) or not steps:
            return {"error": f"Макрос '{name}' пустой или некорректный"}
        executed = 0
        for step in steps[:MAX_STEPS]:
            if not isinstance(step, dict):
                continue
            result = self._run_step(step)
            if "error" in result:
                return {"error": f"Макрос '{name}', шаг {executed + 1}: {result['error']}",
                        "executed_steps": executed}
            executed += 1
        return {"success": True, "macro": name, "executed_steps": executed}

    def _run_step(self, step):
        if "hotkey" in step:
            return self._hotkey({"keys": step["hotkey"]})
        if "press" in step:
            return self._press({"key": step["press"]})
        if "type" in step:
            return self._type_text({"text": step["type"]})
        if "wait" in step:
            time.sleep(max(0.0, min(MAX_WAIT, float(step["wait"] or 0))))
            return {"success": True}
        if "click" in step:
            coords = step["click"] or []
            if len(coords) != 2:
                return {"error": "click нужен [x, y]"}
            return self._click({"x": coords[0], "y": coords[1]})
        if "scroll" in step:
            return self._scroll({"dy": step["scroll"]})
        if "open_url" in step:
            url = str(step["open_url"] or "")
            if not url.startswith(("http://", "https://")):
                return {"error": "open_url нужен http/https URL"}
            self._open_external(url)
            return {"success": True}
        if "open_app" in step:
            app = str(step["open_app"] or "")
            if not app:
                return {"error": "open_app: пустое имя программы"}
            self._open_external(app)
            return {"success": True}
        return {"error": f"Неизвестный шаг макроса: {sorted(step.keys())}"}
