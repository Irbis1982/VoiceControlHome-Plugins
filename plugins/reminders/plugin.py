# plugins/reminders/plugin.py
"""Время и организация: текущее время, таймеры, напоминания, заметки.

Таймеры живут только до выключения программы. Напоминания и заметки
хранятся в %APPDATA%\\VoiceControlHome\\reminders_data.json; просроченные
на момент запуска напоминания срабатывают сразу при загрузке плагина.
"""

import json
import os
import threading
import time as time_module
from datetime import datetime, timedelta
from pathlib import Path

from plugins.base_plugin import BasePlugin

WEEKDAYS_RU = ["понедельник", "вторник", "среда", "четверг",
               "пятница", "суббота", "воскресенье"]
MAX_TIMER_SECONDS = 7 * 24 * 3600


def _data_path():
    try:
        from app_paths import DATA_DIR
        return DATA_DIR / "reminders_data.json"
    except Exception:
        pass
    import sys
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming"))
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / "VoiceControlHome" / "reminders_data.json"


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


class RemindersPlugin(BasePlugin):
    name = "Напоминания и заметки"
    version = "1.1"
    author = "VoiceControl Home"
    description = "Текущее время, таймеры, напоминания по времени и заметки с поиском"

    def __init__(self, app, plugin_dir=None):
        super().__init__(app, plugin_dir)
        self._data = None
        self._timers = {}      # id -> {"timer": Timer, "label": str, "ends_at": datetime}
        self._scheduled = {}   # reminder_id -> Timer
        self._timer_seq = 0

    # ---------- хранилище ----------

    def _ensure_data(self):
        if self._data is not None:
            return self._data
        path = _data_path()
        data = {"notes": [], "reminders": [], "next_id": 1}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data.update(loaded)
            except Exception as e:
                self.app.log(f"⚠️ Не удалось прочитать напоминания/заметки: {e}", "warning")
        self._data = data
        return data

    def _save_data(self):
        path = _data_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._ensure_data(), ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(path)

    def _next_id(self):
        data = self._ensure_data()
        nid = int(data.get("next_id") or 1)
        data["next_id"] = nid + 1
        return nid

    # ---------- срабатывание ----------

    def _announce(self, text):
        self.app.log(f"🔔 {text}", "success")
        if self.config.get("speak_reminders", True):
            tts = getattr(self.app, "tts", None)
            say = getattr(tts, "say", None)
            if callable(say):
                try:
                    say(text)
                except Exception as e:
                    self.app.log(f"⚠️ Не удалось озвучить напоминание: {e}", "warning")

    def _fire_timer(self, timer_id):
        info = self._timers.pop(timer_id, None)
        label = (info or {}).get("label") or "Таймер сработал"
        self._announce(f"⏰ Время вышло: {label}")

    def _fire_reminder(self, reminder_id):
        self._scheduled.pop(reminder_id, None)
        data = self._ensure_data()
        for rem in data["reminders"]:
            if rem["id"] == reminder_id and not rem.get("done"):
                rem["done"] = True
                rem["fired_at"] = datetime.now().isoformat(timespec="seconds")
                self._save_data()
                self._announce(f"Напоминание: {rem['text']}")
                return

    def _schedule_reminder(self, rem):
        when = datetime.fromisoformat(rem["at"])
        delay = max(0.0, (when - datetime.now()).total_seconds())
        timer = threading.Timer(delay, self._fire_reminder, args=(rem["id"],))
        timer.daemon = True
        timer.start()
        self._scheduled[rem["id"]] = timer

    # ---------- плагинные хуки ----------

    def on_load(self):
        data = self._ensure_data()
        now = datetime.now()
        overdue = 0
        for rem in data["reminders"]:
            if rem.get("done"):
                continue
            when = datetime.fromisoformat(rem["at"])
            if when <= now:
                overdue += 1
                rem["done"] = True
                rem["fired_at"] = now.isoformat(timespec="seconds")
                self._announce(f"Просроченное напоминание: {rem['text']}")
            else:
                self._schedule_reminder(rem)
        if overdue:
            self._save_data()
        pending = sum(1 for r in data["reminders"] if not r.get("done"))
        self.app.log(f"🗓️ Плагин 'Напоминания и заметки' загружен "
                     f"(заметок: {len(data['notes'])}, активных напоминаний: {pending})",
                     "success")

    def on_unload(self):
        for info in self._timers.values():
            info["timer"].cancel()
        for timer in self._scheduled.values():
            timer.cancel()
        self._timers.clear()
        self._scheduled.clear()
        self.app.log("🗓️ Плагин 'Напоминания и заметки' выгружен", "info")

    def get_config_schema(self):
        return {
            "speak_reminders": {
                "type": "boolean",
                "label": "Озвучивать напоминания и таймеры",
                "default": True,
            },
        }

    def get_tools(self):
        return [
            _tool("time_now",
                  "Текущие дата и время. format: date — дата, time — время, weekday — день недели, datetime — всё сразу.",
                  {"format": {"type": "string", "enum": ["date", "time", "datetime", "weekday"]}}),
            _tool("timer_set",
                  "Поставить таймер на seconds секунд ИЛИ minutes минут (укажи одно из двух), "
                  "label — что напомнить, когда время выйдет. Таймер живёт до выключения программы.",
                  {"seconds": {"type": "integer", "description": "Секунд (если minutes не указан)"},
                   "minutes": {"type": "integer", "description": "Минут"},
                   "label": {"type": "string", "description": "Текст по истечении, например 'чайник'"}}, []),
            _tool("timer_list", "Показать активные таймеры и когда они сработают.", {}),
            _tool("timer_cancel", "Отменить таймер по его id (из timer_list).",
                  {"id": {"type": "integer", "description": "Номер таймера"}}, ["id"]),
            _tool("reminder_add",
                  "Напоминание: text — что напомнить, at — время HH:MM (сегодня, а если уже прошло — завтра) "
                  "ИЛИ in_minutes — через сколько минут. Напоминания сохраняются и срабатывают после перезапуска.",
                  {"text": {"type": "string", "description": "Текст напоминания"},
                   "at": {"type": "string", "description": "Время HH:MM, например 14:30"},
                   "in_minutes": {"type": "integer", "description": "Через минут"}}, ["text"]),
            _tool("reminder_list", "Показать активные (невыполненные) напоминания.", {}),
            _tool("reminder_done", "Отметить напоминание выполненным по id (из reminder_list).",
                  {"id": {"type": "integer"}}, ["id"]),
            _tool("reminder_delete", "Удалить напоминание по id.",
                  {"id": {"type": "integer"}}, ["id"]),
            _tool("note_add", "Сохранить заметку.",
                  {"text": {"type": "string", "description": "Текст заметки"}}, ["text"]),
            _tool("note_list", "Показать последние заметки.",
                  {"limit": {"type": "integer", "description": "Сколько показать (по умолчанию 10)"}}),
            _tool("note_find", "Найти заметки по части текста.",
                  {"query": {"type": "string", "description": "Что искать"}}, ["query"]),
            _tool("note_delete", "Удалить заметку по id.",
                  {"id": {"type": "integer"}}, ["id"]),
        ]

    def get_tool_handlers(self):
        return {
            "time_now": self._time_now,
            "timer_set": self._timer_set,
            "timer_list": self._timer_list,
            "timer_cancel": self._timer_cancel,
            "reminder_add": self._reminder_add,
            "reminder_list": self._reminder_list,
            "reminder_done": self._reminder_done,
            "reminder_delete": self._reminder_delete,
            "note_add": self._note_add,
            "note_list": self._note_list,
            "note_find": self._note_find,
            "note_delete": self._note_delete,
        }

    # ---------- время ----------

    def _time_now(self, args):
        fmt = (args.get("format") or "datetime").lower()
        now = datetime.now()
        if fmt == "date":
            return {"success": True, "date": now.strftime("%d.%m.%Y")}
        if fmt == "time":
            return {"success": True, "time": now.strftime("%H:%M:%S")}
        if fmt == "weekday":
            return {"success": True, "weekday": WEEKDAYS_RU[now.weekday()]}
        return {"success": True,
                "datetime": now.strftime("%d.%m.%Y %H:%M:%S"),
                "weekday": WEEKDAYS_RU[now.weekday()]}

    # ---------- таймеры ----------

    def _timer_set(self, args):
        seconds = args.get("seconds")
        minutes = args.get("minutes")
        if seconds is None and minutes is None:
            return {"error": "Укажи seconds или minutes"}
        try:
            total = int(minutes) * 60 if minutes is not None else int(seconds)
        except (TypeError, ValueError):
            return {"error": "seconds/minutes должны быть числами"}
        if total <= 0:
            return {"error": "Время должно быть положительным"}
        if total > MAX_TIMER_SECONDS:
            return {"error": "Максимум — 7 суток"}
        label = (args.get("label") or "Таймер").strip() or "Таймер"
        self._timer_seq += 1
        timer_id = self._timer_seq
        ends_at = datetime.now() + timedelta(seconds=total)
        timer = threading.Timer(total, self._fire_timer, args=(timer_id,))
        timer.daemon = True
        timer.start()
        self._timers[timer_id] = {"timer": timer, "label": label, "ends_at": ends_at}
        return {"success": True, "id": timer_id, "label": label,
                "seconds": total, "ends_at": ends_at.strftime("%H:%M:%S")}

    def _timer_list(self, args):
        now = datetime.now()
        items = [{"id": tid, "label": info["label"],
                  "left_seconds": max(0, int((info["ends_at"] - now).total_seconds()))}
                 for tid, info in sorted(self._timers.items())]
        return {"success": True, "timers": items}

    def _timer_cancel(self, args):
        try:
            timer_id = int(args.get("id"))
        except (TypeError, ValueError):
            return {"error": "Нужен числовой id"}
        info = self._timers.pop(timer_id, None)
        if info is None:
            return {"error": f"Таймер не найден: {timer_id}"}
        info["timer"].cancel()
        return {"success": True, "cancelled": timer_id, "label": info["label"]}

    # ---------- напоминания ----------

    def _reminder_add(self, args):
        text = (args.get("text") or "").strip()
        if not text:
            return {"error": "Не указан текст напоминания"}
        at = (args.get("at") or "").strip()
        in_minutes = args.get("in_minutes")
        now = datetime.now()
        if in_minutes is not None:
            try:
                when = now + timedelta(minutes=int(in_minutes))
            except (TypeError, ValueError):
                return {"error": "in_minutes должно быть целым числом"}
            if int(in_minutes) < 0:
                return {"error": "in_minutes не может быть отрицательным"}
        elif at:
            try:
                hour_s, minute_s = at.split(":")
                when = now.replace(hour=int(hour_s), minute=int(minute_s), second=0, microsecond=0)
            except Exception:
                return {"error": "Время нужно в формате HH:MM, например 14:30"}
            if when <= now:
                when += timedelta(days=1)
        else:
            return {"error": "Укажи at (HH:MM) или in_minutes"}
        rem = {"id": self._next_id(), "text": text,
               "at": when.isoformat(timespec="seconds"), "done": False}
        self._ensure_data()["reminders"].append(rem)
        self._save_data()
        self._schedule_reminder(rem)
        return {"success": True, "id": rem["id"], "text": text,
                "at": when.strftime("%d.%m.%Y %H:%M")}

    def _pending_reminders(self):
        return [r for r in self._ensure_data()["reminders"] if not r.get("done")]

    def _reminder_list(self, args):
        items = [{"id": r["id"], "text": r["text"],
                  "at": datetime.fromisoformat(r["at"]).strftime("%d.%m.%Y %H:%M")}
                 for r in sorted(self._pending_reminders(), key=lambda r: r["at"])]
        return {"success": True, "reminders": items}

    def _find_reminder(self, reminder_id):
        for rem in self._ensure_data()["reminders"]:
            if rem["id"] == reminder_id:
                return rem
        return None

    def _reminder_done(self, args):
        try:
            rid = int(args.get("id"))
        except (TypeError, ValueError):
            return {"error": "Нужен числовой id"}
        rem = self._find_reminder(rid)
        if rem is None:
            return {"error": f"Напоминание не найдено: {rid}"}
        rem["done"] = True
        timer = self._scheduled.pop(rid, None)
        if timer:
            timer.cancel()
        self._save_data()
        return {"success": True, "id": rid, "text": rem["text"]}

    def _reminder_delete(self, args):
        try:
            rid = int(args.get("id"))
        except (TypeError, ValueError):
            return {"error": "Нужен числовой id"}
        data = self._ensure_data()
        before = len(data["reminders"])
        data["reminders"] = [r for r in data["reminders"] if r["id"] != rid]
        if len(data["reminders"]) == before:
            return {"error": f"Напоминание не найдено: {rid}"}
        timer = self._scheduled.pop(rid, None)
        if timer:
            timer.cancel()
        self._save_data()
        return {"success": True, "deleted": rid}

    # ---------- заметки ----------

    def _note_add(self, args):
        text = (args.get("text") or "").strip()
        if not text:
            return {"error": "Пустая заметка"}
        note = {"id": self._next_id(), "text": text,
                "created": datetime.now().isoformat(timespec="seconds")}
        self._ensure_data()["notes"].append(note)
        self._save_data()
        return {"success": True, "id": note["id"], "text": text}

    def _note_list(self, args):
        try:
            limit = max(1, min(100, int(args.get("limit") or 10)))
        except (TypeError, ValueError):
            limit = 10
        notes = self._ensure_data()["notes"][-limit:]
        return {"success": True, "notes": [
            {"id": n["id"], "text": n["text"], "created": n["created"]} for n in reversed(notes)]}

    def _note_find(self, args):
        query = (args.get("query") or "").strip().lower()
        if not query:
            return {"error": "Не указан запрос"}
        found = [n for n in self._ensure_data()["notes"] if query in n["text"].lower()]
        return {"success": True, "notes": [
            {"id": n["id"], "text": n["text"], "created": n["created"]} for n in reversed(found)]}

    def _note_delete(self, args):
        try:
            nid = int(args.get("id"))
        except (TypeError, ValueError):
            return {"error": "Нужен числовой id"}
        data = self._ensure_data()
        before = len(data["notes"])
        data["notes"] = [n for n in data["notes"] if n["id"] != nid]
        if len(data["notes"]) == before:
            return {"error": f"Заметка не найдена: {nid}"}
        self._save_data()
        return {"success": True, "deleted": nid}
