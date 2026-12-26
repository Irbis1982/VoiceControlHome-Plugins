# plugins/morning_brief/plugin.py
"""Утренний брифинг: одной фразой — время, погода, курсы валют
(встроенные инструменты приложения), активные напоминания и заметки."""

from datetime import datetime

from plugins.base_plugin import BasePlugin

WEEKDAYS_RU = ["понедельник", "вторник", "среда", "четверг",
               "пятница", "суббота", "воскресенье"]
MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня",
             "июля", "августа", "сентября", "октября", "ноября", "декабря"]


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


class MorningBriefPlugin(BasePlugin):
    name = "Утренний брифинг"
    version = "1.0"
    author = "VoiceControl Home"
    description = "Сводка одной фразой: время и дата, погода, курсы валют, активные напоминания и заметки"

    def get_tools(self):
        return [
            _tool("brief_now",
                  "Утренний брифинг (или сводка в любое время): дата и время, погода в городе, "
                  "заданном в настройках плагина, курсы валют из настроек, активные напоминания "
                  "и число заметок. Возвращает и структурированные данные, и готовый текст summary "
                  "для озвучки. Город не передавай аргументом — только настройка плагина.",
                  {}),
        ]

    def get_tool_handlers(self):
        return {"brief_now": self._brief_now}

    def get_config_schema(self):
        return {
            "city": {
                "type": "string",
                "label": "Город для погоды в брифинге",
                "default": "Москва",
            },
            "currencies": {
                "type": "string",
                "label": "Валюты через запятую (например USD,EUR)",
                "default": "USD,EUR",
            },
        }

    def on_load(self):
        self.app.log("🌅 Плагин 'Утренний брифинг' загружен", "success")

    def on_unload(self):
        self.app.log("🌅 Плагин 'Утренний брифинг' выгружен", "info")

    # ---------- сборка брифинга ----------

    def _greeting(self, hour):
        if 5 <= hour < 12:
            return "Доброе утро"
        if 12 <= hour < 18:
            return "Добрый день"
        if 18 <= hour < 23:
            return "Добрый вечер"
        return "Добрая ночь"

    def _tool_result(self, tool_name, arguments=None):
        tool_mgr = getattr(self.app, "tool_mgr", None)
        if tool_mgr is None:
            return {"error": "менеджер инструментов недоступен"}
        try:
            return tool_mgr.execute_tool(tool_name, arguments or {}) or {}
        except Exception as e:
            return {"error": str(e)}

    def _reminders_summary(self):
        """Активные напоминания и число заметок — через плагин напоминаний, если он загружен."""
        result = {"reminders": [], "notes_count": 0}
        loader = getattr(self.app, "plugin_loader", None)
        plugin = None
        if loader is not None:
            try:
                plugin = loader.get_plugin("Напоминания и заметки")
            except Exception:
                plugin = None
        if plugin is None or not hasattr(plugin, "_ensure_data"):
            return result
        try:
            data = plugin._ensure_data()
            pending = [r for r in data.get("reminders", []) if not r.get("done")]
            pending.sort(key=lambda r: r.get("at", ""))
            result["reminders"] = [
                {"text": r.get("text", ""),
                 "at": datetime.fromisoformat(r["at"]).strftime("%d.%m %H:%M") if r.get("at") else ""}
                for r in pending
            ]
            result["notes_count"] = len(data.get("notes", []))
        except Exception:
            pass
        return result

    def _brief_now(self, args):
        now = datetime.now()
        # Город — только из конфига плагина (перечитываем с диска: мог измениться в GUI/другом окне).
        try:
            self._load_config()
        except Exception:
            pass
        city = str(self.config.get("city") or "Москва").strip()
        currencies = [c.strip().upper() for c in str(self.config.get("currencies") or "USD,EUR").split(",") if c.strip()]

        weather = self._tool_result("get_weather", {"city": city}) if city else {}
        rates = {}
        for cur in currencies[:5]:
            res = self._tool_result("get_currency_rate", {"currency": cur})
            if isinstance(res, dict) and "error" not in res:
                rates[cur] = res.get("rate")
        reminders = self._reminders_summary()

        parts = [f"{self._greeting(now.hour)}! Сегодня {WEEKDAYS_RU[now.weekday()]}, "
                 f"{now.day} {MONTHS_RU[now.month - 1]}, время {now:%H:%M}."]
        if isinstance(weather, dict) and "error" not in weather:
            parts.append(f"Погода: {weather.get('city', city)} — {weather.get('description', 'неизвестно')}, "
                         f"температура {weather.get('temperature', '?')}°C, ветер {weather.get('windspeed', '?')} м/с.")
        else:
            parts.append("Погода сейчас недоступна.")
        if rates:
            rates_text = ", ".join(f"{cur} {rate} руб." for cur, rate in rates.items() if rate is not None)
            if rates_text:
                parts.append(f"Курсы валют: {rates_text}.")
        if reminders["reminders"]:
            joined = "; ".join(
                (f"{r['text']} (на {r['at']})" if r.get("at") else r["text"])
                for r in reminders["reminders"][:5])
            parts.append(f"Активных напоминаний: {len(reminders['reminders'])}. {joined}.")
        else:
            parts.append("Активных напоминаний нет.")
        if reminders["notes_count"]:
            parts.append(f"Заметок сохранено: {reminders['notes_count']}.")

        return {
            "success": True,
            "datetime": now.strftime("%d.%m.%Y %H:%M"),
            "weekday": WEEKDAYS_RU[now.weekday()],
            "weather": weather if isinstance(weather, dict) else {},
            "rates": rates,
            "reminders": reminders["reminders"],
            "notes_count": reminders["notes_count"],
            "summary": " ".join(parts),
        }
