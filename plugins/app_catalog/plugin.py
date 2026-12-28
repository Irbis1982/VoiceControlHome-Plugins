# plugins/app_catalog/plugin.py
"""Каталог установленных программ.

apps_scan собирает все программы из реестра Windows (Uninstall, App Paths),
PATH и папок из настроек, определяет главный exe каждой программы
(у Light Alloy, например, это LA.exe) и сохраняет каталог в
%APPDATA%\\VoiceControlHome\\app_catalog.json. После этого программы
запускаются по имени: apps_find ищет, apps_launch запускает.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from plugins.base_plugin import BasePlugin

UNINSTALL_ROOTS = [
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "HKLM"),
    (r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", "HKLM"),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "HKCU"),
]
APPPATHS_ROOTS = [
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
]
EXCLUDE_STEMS = (
    "unins", "uninstall", "setup", "install", "update", "crashpad",
    "oaload", "helper", "service", "tray", "watchdog", "updater",
)


def _catalog_path():
    try:
        from app_paths import DATA_DIR
        return DATA_DIR / "app_catalog.json"
    except Exception:
        pass
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming"))
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / "VoiceControlHome" / "app_catalog.json"


def _normalize(text):
    text = (text or "").lower().replace("ё", "е")
    return re.sub(r"[^0-9a-zа-я]+", "", text)


def _is_excluded_exe(path):
    stem = Path(path).stem.lower()
    return any(stem.startswith(p) or p in stem for p in EXCLUDE_STEMS)


def _parse_exe_from_string(value):
    """Достать путь к .exe из строки вида '\"C:\\\\x\\\\unins000.exe\" /S'."""
    if not value:
        return None
    value = str(value).strip()
    match = re.match(r'^"([^"]+\.exe)"', value, re.IGNORECASE)
    if match:
        return match.group(1)
    match = re.match(r"^(\S+\.exe)\b", value, re.IGNORECASE)
    return match.group(1) if match else None


def _parse_desktop_file(path):
    """Linux .desktop -> {name, path} запускаемого бинаря (или None)."""
    try:
        import shlex
        values = {}
        in_entry = False
        for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if line.startswith("["):
                in_entry = line == "[Desktop Entry]"
                continue
            if in_entry and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
        if values.get("Type") not in (None, "Application"):
            return None
        name = values.get("Name")
        exec_line = values.get("Exec") or ""
        if not name or not exec_line:
            return None
        tokens = [t for t in shlex.split(exec_line) if not t.startswith("%")]
        # Пропускаем `env VAR=...` обёртку
        while tokens and tokens[0] == "env":
            tokens = tokens[1:]
            while tokens and "=" in tokens[0]:
                tokens = tokens[1:]
        if not tokens:
            return None
        binary = os.path.expandvars(os.path.expanduser(tokens[0]))
        resolved = shutil.which(binary) if "/" not in binary else binary
        return {"name": name, "path": resolved or binary}
    except Exception:
        return None


def _pick_main_exe(display_name, install_location):
    """Главный exe программы в её папке: не установщик, лучший по имени/размеру."""
    folder = Path(install_location)
    if not folder.is_dir():
        return None
    candidates = []
    for exe in folder.glob("*.exe"):
        if _is_excluded_exe(str(exe)):
            continue
        stem_norm = _normalize(exe.stem)
        name_norm = _normalize(display_name)
        score = 0
        if stem_norm and stem_norm in name_norm:
            score += 100
        if name_norm.startswith(stem_norm) and stem_norm:
            score += 50
        try:
            score += min(exe.stat().st_size / 1e6, 20)  # больший exe чуть предпочтительнее
        except OSError:
            pass
        candidates.append((score, str(exe)))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]


def _reg_values(key, names):
    import winreg
    out = {}
    for name in names:
        try:
            # Только модульная функция: у PyHKEY этого метода может не быть.
            out[name] = winreg.QueryValueEx(key, name)[0]
        except Exception:
            out[name] = None
    return out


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


class AppCatalogPlugin(BasePlugin):
    name = "Каталог программ"
    version = "1.1"
    author = "VoiceControl Home"
    description = "Сканирует установленные программы, запоминает, где они лежат, и запускает по имени"

    def get_tools(self):
        return [
            _tool("apps_scan",
                  "Просканировать компьютер: найти все установленные программы и сохранить каталог "
                  "(где лежит каждый exe). Вызывать при первой просьбе запустить незнакомую программу "
                  "или когда программа не находится.", {}),
            _tool("apps_find",
                  "Найти программу в каталоге по части названия (например 'winamp', 'light alloy', 'aimp'). "
                  "Возвращает совпадения с путями.",
                  {"query": {"type": "string", "description": "Часть названия программы"}}, ["query"]),
            _tool("apps_launch",
                  "Запустить программу по имени из каталога (например: 'winamp', 'light alloy'). "
                  "args — необязательные аргументы, например путь к файлу для воспроизведения.",
                  {"name": {"type": "string", "description": "Название программы"},
                   "args": {"type": "string", "description": "Аргументы запуска (опционально)"}}, ["name"]),
            _tool("apps_list",
                  "Показать список программ из каталога (можно фильтровать по началу названия).",
                  {"prefix": {"type": "string", "description": "Начало названия (опционально)"},
                   "limit": {"type": "integer", "description": "Максимум строк (по умолчанию 50)"}}),
        ]

    def get_tool_handlers(self):
        return {
            "apps_scan": self._scan_tool,
            "apps_find": self._find_tool,
            "apps_launch": self._launch_tool,
            "apps_list": self._list_tool,
        }

    def get_config_schema(self):
        return {
            "extra_dirs": {
                "type": "string",
                "label": "Папки с портативными программами (через ;)",
                "default": "",
            },
        }

    def on_load(self):
        path = _catalog_path()
        if path.exists():
            try:
                count = len(self._load_catalog().get("apps", []))
                self.app.log(f"🗂️ Каталог программ: {count} программ ({path})", "success")
                return
            except Exception:
                pass
        self.app.log("🗂️ Плагин 'Каталог программ' загружен (каталог ещё не построен — скажи «просканируй компьютер»)", "info")

    def on_unload(self):
        self.app.log("🗂️ Плагин 'Каталог программ' выгружен", "info")

    # ---------- сканирование ----------

    def _scan(self):
        try:
            import winreg
        except ImportError:
            winreg = None  # не-Windows: реестр пропускаем, работают PATH/платформенные источники

        apps = {}  # lower(path) -> запись, приоритет: реестр > App Paths > PATH > ручные папки

        def add(name, path, source, version=None, install_location=None):
            if not name or not path:
                return
            key = str(path).lower()
            if key in apps:
                return
            apps[key] = {
                "name": str(name).strip(),
                "path": str(path),
                "source": source,
                "version": version,
                "install_location": install_location,
            }

        # 1) Реестр Uninstall
        stats = {"uninstall": 0, "app_paths": 0, "path": 0, "extra_dirs": 0, "manual": 0, "platform_apps": 0}
        hive_map = ({"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}
                    if winreg is not None else {})
        for subpath, hive_name in UNINSTALL_ROOTS:
            try:
                root = winreg.OpenKey(hive_map[hive_name], subpath)
            except (OSError, KeyError, AttributeError, TypeError):
                continue
            try:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        sub = winreg.OpenKey(root, winreg.EnumKey(root, i))
                    except OSError:
                        continue
                    try:
                        vals = _reg_values(sub, ["DisplayName", "DisplayVersion",
                                                  "InstallLocation", "DisplayIcon", "UninstallString"])
                    finally:
                        sub.Close()
                    name = vals["DisplayName"]
                    if not name:
                        continue
                    exe = None
                    icon = vals.get("DisplayIcon") or ""
                    icon_exe = _parse_exe_from_string(re.sub(r",-?\d+$", "", str(icon)).strip())
                    if icon_exe and Path(icon_exe).exists() and not _is_excluded_exe(icon_exe):
                        exe = icon_exe
                    if not exe and vals.get("InstallLocation"):
                        exe = _pick_main_exe(name, vals["InstallLocation"])
                    if not exe:
                        uninst = _parse_exe_from_string(vals.get("UninstallString"))
                        if uninst and not _is_excluded_exe(uninst):
                            exe = uninst
                    if exe:
                        before = len(apps)
                        add(name, exe, "uninstall", vals.get("DisplayVersion"), vals.get("InstallLocation"))
                        stats["uninstall"] += len(apps) - before
            finally:
                root.Close()

        # 2) App Paths
        for hive_name in ("HKLM", "HKCU"):
            try:
                root = winreg.OpenKey(hive_map[hive_name], APPPATHS_ROOTS[0])
            except (OSError, KeyError, AttributeError, TypeError):
                continue
            try:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    subname = winreg.EnumKey(root, i)
                    try:
                        sub = winreg.OpenKey(root, subname)
                        try:
                            exe = winreg.QueryValueEx(sub, "")[0]
                        except Exception:
                            exe = None
                        finally:
                            sub.Close()
                    except OSError:
                        continue
                    if exe and Path(exe).exists():
                        before = len(apps)
                        add(subname[:-4] if subname.lower().endswith(".exe") else subname,
                            exe, "app_paths")
                        stats["app_paths"] += len(apps) - before
            finally:
                root.Close()

        # 3) PATH (разделитель и расширения — по платформе)
        for folder in (os.environ.get("PATH") or "").split(os.pathsep):
            folder = folder.strip().strip('"')
            if not folder or not Path(folder).is_dir():
                continue
            try:
                if sys.platform.startswith("win"):
                    exes = list(Path(folder).glob("*.exe"))
                else:
                    exes = [p for p in Path(folder).iterdir()
                            if p.is_file() and os.access(p, os.X_OK)]
            except OSError:
                continue
            for exe in exes:
                before = len(apps)
                add(exe.stem, str(exe), "path")
                stats["path"] += len(apps) - before

        # 3b) Платформенные приложения: Linux .desktop / macOS .app
        if sys.platform == "darwin":
            for base in (Path("/Applications"), Path.home() / "Applications"):
                if not base.is_dir():
                    continue
                for bundle in sorted(base.glob("*.app")):
                    before = len(apps)
                    add(bundle.stem, str(bundle), "macos_app")
                    stats["platform_apps"] += len(apps) - before
        elif sys.platform.startswith("linux"):
            desktop_dirs = [Path("/usr/share/applications"),
                            Path("/usr/local/share/applications"),
                            Path.home() / ".local" / "share" / "applications"]
            for base in desktop_dirs:
                if not base.is_dir():
                    continue
                for desktop_file in sorted(base.glob("*.desktop")):
                    entry = _parse_desktop_file(desktop_file)
                    if not entry:
                        continue
                    before = len(apps)
                    add(entry["name"], entry["path"], "desktop")
                    stats["platform_apps"] += len(apps) - before

        # 4) Ручные папки (портативные программы) из настроек
        extra_dirs = [d.strip() for d in str(self.config.get("extra_dirs") or "").split(";") if d.strip()]
        for folder in extra_dirs:
            folder = os.path.expandvars(os.path.expanduser(folder))
            if not Path(folder).is_dir():
                continue
            for exe in Path(folder).glob("*.exe"):
                if _is_excluded_exe(str(exe)):
                    continue
                before = len(apps)
                add(exe.stem, str(exe), "extra_dirs")
                stats["extra_dirs"] += len(apps) - before

        # 5) Ручные записи (config["manual"] = [{"name": ..., "path": ...}])
        for entry in self.config.get("manual") or []:
            if isinstance(entry, dict) and entry.get("name") and entry.get("path"):
                before = len(apps)
                add(entry["name"], os.path.expandvars(os.path.expanduser(str(entry["path"]))), "manual")
                stats["manual"] += len(apps) - before

        catalog = {
            "scanned_at": datetime.now().isoformat(timespec="seconds"),
            "count": len(apps),
            "sources": stats,
            "apps": sorted(apps.values(), key=lambda a: a["name"].lower()),
        }
        path = _catalog_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
        return catalog

    def _load_catalog(self):
        return json.loads(_catalog_path().read_text(encoding="utf-8"))

    def _catalog_or_scan(self):
        path = _catalog_path()
        if path.exists():
            try:
                return self._load_catalog(), False
            except Exception:
                pass
        return self._scan(), True

    # ---------- поиск ----------

    @staticmethod
    def _score(query_norm, app):
        name_norm = _normalize(app.get("name", ""))
        stem_norm = _normalize(Path(app.get("path", "")).stem)
        if not name_norm or not query_norm:
            return 0
        if query_norm == name_norm or query_norm == stem_norm:
            return 100
        if name_norm.startswith(query_norm):
            return 80
        if query_norm in name_norm:
            return 60
        if query_norm in stem_norm:
            return 55
        tokens = re.findall(r"[0-9a-zа-я]+", (app.get("name", "") or "").lower())
        query_tokens = re.findall(r"[0-9a-zа-я]+", query_norm)
        if query_tokens and all(any(qt in tok for tok in tokens) for qt in query_tokens):
            return 50
        return 0

    def _find(self, query, limit=10):
        catalog, _scanned = self._catalog_or_scan()
        query_norm = _normalize(query)
        scored = []
        for app in catalog.get("apps", []):
            score = self._score(query_norm, app)
            if score:
                scored.append((score, app))
        scored.sort(key=lambda item: (-item[0], item[1]["name"].lower()))
        return scored[:limit]

    # ---------- инструменты ----------

    def _scan_tool(self, args):
        catalog = self._scan()
        if "error" in catalog:
            return catalog
        return {
            "success": True,
            "count": catalog["count"],
            "sources": catalog["sources"],
            "catalog_file": str(_catalog_path()),
            "scanned_at": catalog["scanned_at"],
        }

    def _find_tool(self, args):
        query = (args.get("query") or "").strip()
        if not query:
            return {"error": "Не указан запрос"}
        matches = self._find(query)
        if not matches:
            return {"error": f"Не найдено: {query}. Попробуй apps_scan для обновления каталога.",
                    "matches": []}
        return {"success": True, "matches": [
            {"name": app["name"], "path": app["path"], "score": score} for score, app in matches]}

    def _list_tool(self, args):
        prefix = _normalize(args.get("prefix") or "")
        try:
            limit = max(1, min(200, int(args.get("limit") or 50)))
        except (TypeError, ValueError):
            limit = 50
        catalog, _scanned = self._catalog_or_scan()
        names = [a["name"] for a in catalog.get("apps", [])
                 if not prefix or _normalize(a["name"]).startswith(prefix)]
        return {"success": True, "count": len(names), "names": names[:limit],
                "truncated": len(names) > limit}

    def _launch_tool(self, args):
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "Не указано название программы"}
        matches = self._find(name, limit=5)
        if not matches:
            return {"error": f"Программа не найдена в каталоге: {name}. Запусти сканирование: apps_scan"}
        top_score = matches[0][0]
        top = [app for score, app in matches if score == top_score]
        if len(top) > 1:
            return {"error": "Несколько совпадений с одинаковым результатом, уточни название:",
                    "candidates": [{"name": a["name"], "path": a["path"]} for a in top]}
        app = top[0]
        exe = app["path"]
        if not Path(exe).exists():
            return {"error": f"Файл программы не найден (каталог устарел?): {exe}. Запусти apps_scan"}
        extra = []
        raw_args = (args.get("args") or "").strip()
        if raw_args:
            import shlex
            extra = shlex.split(raw_args, posix=False)
        try:
            if exe.lower().endswith(".app"):
                subprocess.Popen(["open", exe, *extra], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen([exe, *extra], cwd=str(Path(exe).parent),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            return {"success": True, "name": app["name"], "path": exe, "score": top_score}
        except Exception as e:
            return {"error": f"Ошибка запуска {app['name']}: {e}"}
