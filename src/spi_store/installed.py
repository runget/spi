"""Определение установленного состояния приложений.

Используются dpkg (система), flatpak (профиль пользователя и системы) и
локальный файл состояния, куда записывается точное имя deb-пакета после
установки через магазин SPI. Эвристики сопоставления применяются только как
запасной вариант и всегда проверяются по списку установленных пакетов.
"""

from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

from .model import (
    App,
    SOURCE_APT,
    SOURCE_ARCHIVE,
    SOURCE_AUR,
    SOURCE_DRIVERS,
    SOURCE_FLATPAK,
    SOURCE_SPI,
    SOURCE_YUM,
)
from .sources import flatpak_available, flatpak_installed_ids
from .util import has_command, norm_key, run_capture

STATE_DIR = os.environ.get(
    "SPI_STORE_STATE_DIR",
    os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")), "spi-store"),
)
RESOLVED_FILE = os.path.join(STATE_DIR, "resolved.json")

#: Реестр, который ведёт spm при установке: имя SPI -> имя deb-пакета.
#: Читается наравне с resolved.json, чтобы приложение, установленное из
#: терминала, можно было удалить и из магазина.
REGISTRY_ENV = "SPI_STATE_DIR"
DEFAULT_REGISTRY = "/var/lib/spi/installed.tsv"


def registry_path() -> str:
    base = os.environ.get(REGISTRY_ENV)
    if base:
        return os.path.join(base, "installed.tsv")
    return DEFAULT_REGISTRY

#: Известные соответствия «имя в списке SPI» -> «имя deb-пакета».
#: Используются первыми, до эвристик, чтобы не спутать пакеты.
KNOWN_PACKAGES = {
    "chrome": ("google-chrome-stable", "google-chrome-beta", "google-chrome-unstable"),
    "vs-code": ("code",),
    "cursor-ai": ("cursor",),
    "discord": ("discord", "discord-canary"),
    "teamviewer": ("teamviewer",),
    "dropbox": ("dropbox", "dropbox-nvidia"),
    "docker-desktop": ("docker-desktop", "docker-desktop-installer"),
    "lutris": ("lutris",),
    "portproton": ("portproton",),
    "pegasus-fe": ("pegasus-fe",),
    "grub-customizer": ("grub-customizer",),
    "p7zip": ("p7zip-full", "p7zip"),
    "appimagepool": ("appimagepool",),
    "xemu": ("xemu",),
    "baldi": ("baldi",),
    "andryemu-android4": ("andryemu", "andryemu-android4"),
}

#: Каталоги, в которых ищутся исполняемые файлы приложения.
BINARY_DIRECTORIES = ("/usr/bin", "/usr/local/bin", "/opt")


def words_of(text: str) -> List[str]:
    """Делит имя на слова по небуквенно-цифровым разделителям."""
    result: List[str] = []
    current: List[str] = []
    for char in text or "":
        if char.isalnum():
            current.append(char.lower())
        else:
            if current:
                result.append("".join(current))
                current = []
    if current:
        result.append("".join(current))
    return result


def contains_words(haystack: List[str], needle: List[str]) -> bool:
    """Ищет needle как непрерывную последовательность слов в haystack."""
    if not needle or not haystack:
        return False
    if len(needle) > len(haystack):
        return False
    for start in range(len(haystack) - len(needle) + 1):
        if haystack[start:start + len(needle)] == needle:
            return True
    return False


class InstalledIndex:
    """Снимок установленного состояния системы."""

    def __init__(self) -> None:
        self.dpkg: Dict[str, str] = {}
        self.flatpak: Dict[str, str] = {}
        self.resolved: Dict[str, str] = {}
        self.registry: Dict[str, str] = {}
        self.registry_loaded = False
        self.loaded = False

    # -- загрузка ---------------------------------------------------------

    @classmethod
    def load(cls) -> "InstalledIndex":
        index = cls()
        index.refresh()
        return index

    def refresh(self) -> None:
        self._load_dpkg()
        self._load_flatpak()
        self._load_resolved()
        self._load_registry()
        self.loaded = True

    def _load_dpkg(self) -> None:
        self.dpkg = {}
        if not has_command("dpkg-query"):
            return
        code, output = run_capture(
            ["dpkg-query", "-W", "-f=${Package}\\t${db:Status-Abbrev}\\n"],
            timeout=60,
        )
        if code != 0:
            return
        for line in output.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            name = parts[0].strip()
            status = parts[1].strip()
            if not name:
                continue
            self.dpkg[name] = status

    def _load_flatpak(self) -> None:
        self.flatpak = {}
        if not flatpak_available():
            return
        for identifier in flatpak_installed_ids():
            self.flatpak[identifier] = "ii"

    def _load_resolved(self) -> None:
        self.resolved = {}
        try:
            with open(RESOLVED_FILE, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            for key, value in data.items():
                if isinstance(key, str) and isinstance(value, str):
                    self.resolved[key] = value

    def _load_registry(self) -> None:
        """Читает реестр spm (имя SPI -> deb). Ошибки чтения не критичны."""
        self.registry = {}
        self.registry_loaded = True
        try:
            with open(registry_path(), "r", encoding="utf-8") as handle:
                lines = handle.read().splitlines()
        except OSError:
            return
        for line in lines:
            if "\t" not in line:
                continue
            key, value = line.split("\t", 1)
            key = key.strip()
            value = value.strip()
            if key and value:
                self.registry[key] = value
                self.registry[key.lower()] = value

    def save_resolved(self) -> None:
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            tmp = RESOLVED_FILE + ".new"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(self.resolved, handle, ensure_ascii=False, indent=2, sort_keys=True)
            os.replace(tmp, RESOLVED_FILE)
        except OSError:
            pass

    # -- проверка ---------------------------------------------------------

    def is_installed(self, app: App) -> bool:
        if app.source == SOURCE_APT:
            return self.dpkg.get(app.identifier, "") == "ii"
        if app.source == SOURCE_FLATPAK:
            return app.identifier in self.flatpak
        if app.source == SOURCE_DRIVERS:
            packages = app.packages
            if not packages:
                return False
            return all(self.dpkg.get(name, "") == "ii" for name in packages)
        if app.source == SOURCE_SPI:
            if self.candidates_for(app):
                return True
            return bool(self.heuristic_candidates(app)) or self.binary_present(app)
        if app.source == SOURCE_ARCHIVE:
            # Архив ставится в /opt/<имя>; это и есть признак установки.
            return os.path.isdir(os.path.join("/opt", app.identifier))
        if app.source in (SOURCE_YUM, SOURCE_AUR):
            # Состояние контейнерных пакетов знает каталог (rpm/pacman);
            # не перетираем его отметкой из dpkg.
            return app.installed
        return False

    @staticmethod
    def looks_like_library(name: str) -> bool:
        """Пакет-библиотека или плагин, а не приложение с таким же словом."""
        lowered = name.lower()
        if lowered.startswith("lib"):
            return True
        return any(
            marker in lowered
            for marker in (".so", "plugins", "plugin-", "-plugin", "-dev",
                           "-doc", "-data", "-common", "-dbg", "-fonts", "-locale")
        )

    def heuristic_candidates(self, app: App) -> List[str]:
        """Пакеты, похожие на приложение по имени.

        Используются только для индикатора «установлено». Удалять по ним
        нельзя: при установленном chrome-gnome-shell приложение SPI chrome
        выглядело установленным, и кнопка «Удалить» сносила чужой пакет.
        """
        installed = [
            name
            for name, status in self.dpkg.items()
            if status == "ii" and not self.looks_like_library(name)
        ]
        if not installed:
            return []

        wanted = norm_key(app.name)
        if not wanted:
            return []

        exact = [name for name in installed if norm_key(name) == wanted]
        if exact:
            return sorted(exact)

        # Короткие имена («good», «code») слишком часто совпадают со словом
        # внутри чужого пакета. Точное совпадение выше уже проверено, а для
        # частичного совпадения требуем имя не короче пяти символов.
        if len(wanted) < 5:
            return []

        needle = words_of(app.name)
        matched = [name for name in installed if contains_words(words_of(name), needle)]
        if matched:
            return sorted(matched, key=len)[:3]

        return []

    def candidates_for(self, app: App) -> List[str]:
        """Список установленных deb-пакетов, соответствующих приложению.

        Для SPI — только точные данные: resolved.json (записан при установке)
        или KNOWN_PACKAGES. Эвристика по словам здесь не применяется.
        """
        if app.source == SOURCE_APT:
            return [app.identifier] if self.dpkg.get(app.identifier) == "ii" else []
        if app.source == SOURCE_FLATPAK:
            return [app.identifier] if app.identifier in self.flatpak else []
        if app.source == SOURCE_DRIVERS:
            return [name for name in app.packages if self.dpkg.get(name) == "ii"]

        resolved = self.resolved.get(app.key)
        if resolved and self.dpkg.get(resolved) == "ii":
            return [resolved]

        if not self.registry_loaded:
            self._load_registry()
        for key in (app.name, app.name.lower(), app.identifier):
            recorded = self.registry.get(key)
            if recorded and self.dpkg.get(recorded) == "ii":
                return [recorded]

        known = KNOWN_PACKAGES.get(app.name.lower())
        if known:
            matched = [name for name in known if self.dpkg.get(name) == "ii"]
            if matched:
                return matched

        return []

    def binary_present(self, app: App) -> bool:
        """Проверяет наличие исполняемого файла приложения в системе."""
        names = {app.name.lower(), app.identifier.lower()}
        for name in list(names):
            names.add(name.replace("-", ""))
        for directory in BINARY_DIRECTORIES:
            if not os.path.isdir(directory):
                continue
            try:
                entries = os.listdir(directory)
            except OSError:
                continue
            for entry in entries:
                lowered = entry.lower()
                if lowered in names:
                    return True
        return False

    def record(self, app: App, package_name: str) -> None:
        """Запоминает точное имя установленного пакета."""
        if not package_name:
            return
        self.resolved[app.key] = package_name
        self.dpkg.setdefault(package_name, "ii")
        self.save_resolved()


