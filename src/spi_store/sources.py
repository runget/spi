"""Источники каталога: репозиторий SPI, APT, Flatpak и наборы драйверов."""

from __future__ import annotations

import glob
import os
import re
import subprocess
from typing import Dict, List, Optional, Sequence, Tuple

from .model import App, SOURCE_APT, SOURCE_DRIVERS, SOURCE_FLATPAK, SOURCE_SPI
from .util import has_command, run_capture

DEFAULT_REPO_DIR = "/etc/spi/repo"
DEFAULT_DRIVER_DB = "/etc/spi/repo/drivers.txt"
DEFAULT_APT_LISTS = "/var/lib/apt/lists"

def repo_dir() -> str:
    return os.environ.get("SPI_REPO_DIR", DEFAULT_REPO_DIR)


def driver_db_path() -> str:
    return os.environ.get("SPI_DRIVER_LOCAL", DEFAULT_DRIVER_DB)


def apt_lists_dir() -> str:
    return os.environ.get("SPI_APT_LISTS", DEFAULT_APT_LISTS)


# ---------------------------------------------------------------------------
# Репозиторий SPI
# ---------------------------------------------------------------------------


def parse_spi_line(raw: str) -> Optional[Dict[str, str]]:
    """Разбирает строку формата ``название|разработчик|описание|url|категория``."""
    line = (raw or "").strip()
    if not line or line.startswith("#") or "|" not in line:
        return None
    parts = [part.strip() for part in line.split("|")]
    if len(parts) < 4:
        return None
    name, developer, description, url = parts[:4]
    category = parts[4] if len(parts) > 4 and parts[4] else "other"
    if not name or not url:
        return None
    if not re.match(r"^https?://", url):
        return None
    return {
        "name": name,
        "developer": developer,
        "description": description,
        "url": url,
        "category": category,
    }


def load_spi_packages(directory: Optional[str] = None) -> List[App]:
    """Загружает пакеты из локального списка SPI."""
    path = os.path.join(directory or repo_dir(), "packages.txt")
    apps: List[App] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                record = parse_spi_line(line)
                if not record:
                    continue
                apps.append(
                    App(
                        name=record["name"],
                        developer=record["developer"],
                        description=record["description"],
                        category=record["category"],
                        source=SOURCE_SPI,
                        identifier=record["name"],
                        url=record["url"],
                    )
                )
    except OSError:
        return []
    return apps


# ---------------------------------------------------------------------------
# APT
# ---------------------------------------------------------------------------


def _parse_apt_stanza(stanza: str) -> Optional[Dict[str, object]]:
    fields: Dict[str, str] = {}
    description_lines: List[str] = []
    in_description = False

    for line in stanza.split("\n"):
        if not line:
            continue
        if line[0] in " \t":
            if in_description:
                description_lines.append(line.strip())
            continue
        in_description = False
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key == "Description":
            in_description = True
            if value:
                description_lines.append(value)
            continue
        fields[key] = value

    name = fields.get("Package")
    if not name:
        return None

    description = description_lines[0] if description_lines else ""
    long_description = " ".join(description_lines)

    try:
        size = int(fields.get("Installed-Size", "0")) * 1024
    except ValueError:
        size = 0
    try:
        download_size = int(fields.get("Size", "0"))
    except ValueError:
        download_size = 0
    if download_size > 0:
        size = download_size

    category = (fields.get("Section") or "other").lower()

    return {
        "name": name,
        "version": fields.get("Version", ""),
        "developer": fields.get("Maintainer", ""),
        "description": description,
        "long_description": long_description,
        "category": category,
        "size": size,
        "url": fields.get("Homepage", ""),
    }


def load_apt_packages(lists_directory: Optional[str] = None) -> List[App]:
    """Читает локальные индексы APT и строит каталог пакетов.

    На Debian 12+ индексы хранятся только в сжатом виде (``*.lz4``), поэтому
    используется ``apt-cache dumpavail``. Если распакованные файлы
    ``*_Packages`` есть, они читаются напрямую — это быстрее.
    """
    directory = lists_directory or apt_lists_dir()
    apps: List[App] = []
    seen = set()

    files = sorted(glob.glob(os.path.join(directory, "*_Packages")))
    if files:
        for path in files:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    content = handle.read()
            except OSError:
                continue
            _extend_apt_apps(apps, seen, content)
        if apps:
            return apps

    if not has_command("apt-cache"):
        return apps

    code, output = run_capture(["apt-cache", "dumpavail"], timeout=180)
    if code != 0:
        return apps
    _extend_apt_apps(apps, seen, output)
    return apps


def _extend_apt_apps(apps: List[App], seen: set, content: str) -> None:
    for stanza in content.split("\n\n"):
        if not stanza.strip():
            continue
        record = _parse_apt_stanza(stanza)
        if not record:
            continue
        name = record["name"]
        if name in seen:
            continue
        seen.add(name)
        apps.append(
            App(
                name=name,
                developer=record["developer"],
                description=record["description"],
                category=record["category"],
                source=SOURCE_APT,
                identifier=name,
                version=record["version"],
                size=record["size"],
                url=record["url"],
                extra=record["long_description"],
            )
        )


# ---------------------------------------------------------------------------
# Flatpak
# ---------------------------------------------------------------------------


def flatpak_available() -> bool:
    return has_command("flatpak")


def _split_flatpak_columns(line: str) -> List[str]:
    if "\t" in line:
        return [cell.strip() for cell in line.split("\t")]
    parts = re.split(r"\s{2,}", line.strip())
    return [part.strip() for part in parts]


def flatpak_category(identifier: str, name: str) -> str:
    """Определяет категорию Flatpak-приложения по идентификатору и имени."""
    blob = (identifier + " " + name).lower()
    rules = (
        (("gimp", "inkscape", "krita", "drawing", "paint", "photo"), "graphics"),
        (("audio", "sound", "music", "rhythm", "audacity"), "sound"),
        (("video", "kdenlive", "shotcut", "player"), "video"),
        (("game", "steam", "lutris", "heroic"), "games"),
        (("code", "ide", "editor", "studio"), "development"),
        (("browser", "firefox", "chrome", "chromium"), "internet"),
        (("office", "document", "writer", "calc", "presentation"), "office"),
        (("chat", "telegram", "discord", "signal"), "communication"),
        (("vpn", "network", "proxy"), "network"),
        (("terminal", "shell", "console"), "utilities"),
    )
    for needles, category in rules:
        for needle in needles:
            if needle in blob:
                return category
    return "other"


def flatpak_remote_rows(updates: bool = False, timeout: int = 45) -> List[List[str]]:
    """Строки ``flatpak remote-ls`` для пользовательской и системной установок.

    ``flatpak search`` без поискового запроса завершается ошибкой, поэтому для
    полного каталога используется ``remote-ls``. Обе области установки
    опрашиваются отдельно: так видны и пользовательские, и системные приложения.
    """
    if not flatpak_available():
        return []

    base = ["flatpak", "remote-ls"]
    if updates:
        base.append("--updates")
    base.extend(["--app", "--columns=application,name,description,version"])

    def collect() -> List[List[str]]:
        result: List[List[str]] = []
        seen = set()
        for scope in ("--user", "--system"):
            code, output = run_capture(base[:2] + [scope] + base[2:], timeout=timeout)
            if code != 0:
                continue
            for line in output.splitlines():
                if not line.strip():
                    continue
                cells = _split_flatpak_columns(line)
                if not cells:
                    continue
                identifier = cells[0]
                if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", identifier):
                    continue
                if "." not in identifier or identifier in seen:
                    continue
                seen.add(identifier)
                while len(cells) < 4:
                    cells.append("")
                result.append(cells[:4])
        return result

    rows = collect()
    if not rows:
        # Первый запуск: flathub ещё не подключён. Подключаем и пробуем снова.
        for scope in ("--user", "--system"):
            run_capture(
                ["flatpak", "remote-add", scope, "--if-not-exists", "flathub",
                 "https://dl.flathub.org/repo/flathub.flatpakrepo"],
                timeout=20,
            )
        rows = collect()
    return rows


def load_flatpak_apps(timeout: int = 45) -> List[App]:
    """Строит каталог приложений из настроенных Flatpak-источников."""
    apps: List[App] = []
    for cells in flatpak_remote_rows(timeout=timeout):
        identifier = cells[0]
        name = cells[1] or identifier
        description = cells[2]
        version = cells[3]
        apps.append(
            App(
                name=name,
                developer="Flatpak",
                description=description,
                category=flatpak_category(identifier, name),
                source=SOURCE_FLATPAK,
                identifier=identifier,
                version=version,
            )
        )
    return apps


def flatpak_installed_ids() -> List[str]:
    """Идентификаторы установленных Flatpak-приложений (пользователь + система)."""
    if not flatpak_available():
        return []
    identifiers = []
    for args in (["flatpak", "list", "--app", "--columns=application"],
                 ["flatpak", "list", "--system", "--app", "--columns=application"]):
        code, output = run_capture(args, timeout=25)
        if code != 0:
            continue
        for line in output.splitlines():
            line = line.strip()
            if line:
                identifiers.append(line)
    return identifiers


# ---------------------------------------------------------------------------
# Драйверы
# ---------------------------------------------------------------------------


def parse_driver_db(content: str) -> List[Dict[str, object]]:
    """Разбирает базу драйверов вида ``тип:пакет1 пакет2``."""
    records: List[Dict[str, object]] = []
    for raw in (content or "").splitlines():
        line = raw.strip().rstrip("\r")
        if not line or line.startswith("#") or ":" not in line:
            continue
        kind, _, packages = line.partition(":")
        kind = kind.strip()
        if not re.match(r"^[A-Za-z0-9_.+-]+$", kind):
            continue
        package_list = [item for item in packages.split() if re.match(r"^[A-Za-z0-9.+:_-]+$", item)]
        records.append({"kind": kind, "packages": package_list})
    return records


def load_drivers(path: Optional[str] = None) -> List[App]:
    """Загружает наборы драйверов из локальной базы."""
    target = path or driver_db_path()
    try:
        with open(target, "r", encoding="utf-8", errors="replace") as handle:
            content = handle.read()
    except OSError:
        return []

    apps = []
    for record in parse_driver_db(content):
        packages = record["packages"]
        apps.append(
            App(
                name=str(record["kind"]),
                developer="SPI / %s" % (" ".join(packages) if packages else "набор драйверов"),
                description="Набор драйверов: %s" % (", ".join(packages) if packages else "нет пакетов"),
                category="drivers",
                source=SOURCE_DRIVERS,
                identifier=str(record["kind"]),
                packages=packages,
            )
        )
    return apps


# ---------------------------------------------------------------------------
# Сводка по источникам
# ---------------------------------------------------------------------------


