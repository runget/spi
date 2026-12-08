"""Расширенный каталог для графического режима.

К базовому каталогу (SPI, APT, Flatpak, драйверы) добавляются источники,
которые видны только в окне: пакеты в контейнерах Fedora и Arch,
приложения, установленные из tar-архивов, список доступных обновлений
и содержимое кэша загрузок.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from typing import Dict, List, Optional, Sequence

from ..model import (
    App,
    SOURCE_ARCHIVE,
    SOURCE_AUR,
    SOURCE_DRIVERS,
    SOURCE_FLATPAK,
    SOURCE_SPI,
    SOURCE_YUM,
)
from ..sources import flatpak_remote_rows
from ..util import has_command, run_capture
from . import commands

CONTAINERS = (("yum", "spi-yum", "Fedora"), ("aur", "spi-arch", "Arch"))

#: Ограничение на число пакетов, тянутых из контейнера.
CONTAINER_LIMIT = 3000


def container_running(name: str) -> bool:
    """Есть ли контейнер с таким именем."""
    if not has_command("distrobox"):
        return False
    code, output = run_capture(["distrobox", "list"], timeout=20)
    if code != 0:
        return False
    for line in output.splitlines()[1:]:
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) > 1 and cells[1] == name:
            return True
    return False


def _container_command(container: str, argv: Sequence[str]) -> Optional[List[str]]:
    if not has_command("distrobox"):
        return None
    if not container_running(container):
        return None
    return ["distrobox", "enter", container, "--"] + list(argv)


#: Установленные пакеты контейнера: имя -> версия. Кэш на 20 секунд, чтобы
#: перерисовка интерфейса не запускала rpm/pacman на каждое нажатие.
_CONTAINER_CACHE: Dict[str, tuple] = {}
CONTAINER_CACHE_TTL = 20


def container_installed(kind: str) -> Dict[str, str]:
    """Пакеты, установленные в контейнере: имя -> версия."""
    now = time.time()
    cached = _CONTAINER_CACHE.get(kind)
    if cached and now - cached[0] < CONTAINER_CACHE_TTL:
        return cached[1]
    result: Dict[str, str] = {}
    if kind == "yum":
        command = _container_command("spi-yum", ["rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\n"])
    else:
        command = _container_command("spi-arch", ["pacman", "-Q"])
    if command is not None:
        code, output = run_capture(command, timeout=60)
        if code == 0:
            for line in output.splitlines():
                parts = line.split("\t") if "\t" in line else line.split()
                if not parts:
                    continue
                name = parts[0].strip()
                if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$", name):
                    continue
                result[name] = parts[1].strip() if len(parts) > 1 else ""
    _CONTAINER_CACHE[kind] = (now, result)
    return result


def invalidate_container_cache(kind: Optional[str] = None) -> None:
    """Сбрасывает кэш после установки или удаления пакета."""
    if kind is None:
        _CONTAINER_CACHE.clear()
    else:
        _CONTAINER_CACHE.pop(kind, None)


# ---------------------------------------------------------------------------
# Контейнеры
# ---------------------------------------------------------------------------


def list_yum_packages() -> List[App]:
    """Пакеты контейнера Fedora: доступные и установленные."""
    command = _container_command("spi-yum", ["dnf", "-q", "list", "available"])
    if command is None:
        return []
    code, output = run_capture(command, timeout=180)
    if code != 0:
        output = ""
    installed = container_installed("yum")

    apps: List[App] = []
    seen = set()
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("Last metadata") or line.startswith("Installed Packages"):
            continue
        if "." not in line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[0]
        if name.endswith(".x86_64") or name.endswith(".noarch"):
            name = name.rsplit(".", 1)[0]
        elif name.endswith(".i686"):
            name = name.rsplit(".", 1)[0]
        if not name or name in seen:
            continue
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$", name):
            continue
        seen.add(name)
        apps.append(
            App(
                name=name,
                developer="Fedora (контейнер)",
                description="Пакет из контейнера Fedora",
                category="Контейнеры",
                source=SOURCE_YUM,
                identifier=name,
                version=parts[1],
                installed=name in installed,
            )
        )
        if len(apps) >= CONTAINER_LIMIT:
            break
    for name, version in sorted(installed.items()):
        if name in seen:
            continue
        seen.add(name)
        apps.append(
            App(
                name=name,
                developer="Fedora (контейнер)",
                description="Установлен в контейнере Fedora",
                category="Контейнеры",
                source=SOURCE_YUM,
                identifier=name,
                version=version,
                installed=True,
            )
        )
    return apps


def list_aur_packages() -> List[App]:
    """Пакеты, установленные в контейнере Arch."""
    command = _container_command("spi-arch", ["yay", "-Q"])
    if command is None:
        return []
    code, output = run_capture(command, timeout=90)
    if code != 0:
        return []
    apps = []
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[0]
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$", name):
            continue
        apps.append(
            App(
                name=name,
                developer="Arch (контейнер)",
                description="Установлен в контейнере Arch",
                category="Контейнеры",
                source=SOURCE_AUR,
                identifier=name,
                version=parts[1],
                installed=True,
            )
        )
    return apps


def search_aur(query: str) -> List[App]:
    """Поиск пакетов в AUR через контейнер."""
    command = _container_command("spi-arch", ["yay", "-Ss", query])
    installed = container_installed("aur")
    if command is None:
        return []
    code, output = run_capture(command, timeout=90)
    if code != 0:
        return []
    apps = []
    seen = set()
    for line in output.splitlines():
        if "aur/" not in line:
            continue
        parts = line.split()
        if not parts:
            continue
        identifier = parts[0].split("/")[-1]
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$", identifier):
            continue
        if identifier in seen:
            continue
        seen.add(identifier)
        apps.append(
            App(
                name=identifier,
                developer="Arch (контейнер)",
                description=parts[2] if len(parts) > 2 else "Пакет из AUR",
                category="Контейнеры",
                source=SOURCE_AUR,
                identifier=identifier,
                installed=identifier in installed,
            )
        )
        if len(apps) >= 400:
            break
    return apps


def list_container_packages(kind: str) -> List[App]:
    """Пакеты контейнера по виду: yum (Fedora) или aur (Arch)."""
    if kind == "yum":
        return list_yum_packages()
    if kind == "aur":
        return list_aur_packages()
    return []


# ---------------------------------------------------------------------------
# Приложения из архивов
# ---------------------------------------------------------------------------


def list_archive_apps(opt_dir: str = "/opt") -> List[App]:
    """Приложения, установленные из tar-архивов (каталог /opt)."""
    apps: List[App] = []
    if not os.path.isdir(opt_dir):
        return apps
    try:
        names = sorted(os.listdir(opt_dir))
    except OSError:
        return apps
    for name in names:
        conf = os.path.join(opt_dir, name, "init.conf")
        if not os.path.isfile(conf):
            continue
        title = name
        description = ""
        try:
            with open(conf, "r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if line.startswith("APP_NAME="):
                        title = line.split("=", 1)[1].strip() or name
                    elif line.startswith("DESCRIPTION="):
                        description = line.split("=", 1)[1].strip()
        except OSError:
            pass
        apps.append(
            App(
                name=title,
                developer="Установлено из архива",
                description=description or "Приложение из tar-архива в /opt",
                category="Архивы",
                source=SOURCE_ARCHIVE,
                identifier=name,
                url="file://%s" % os.path.join(opt_dir, name),
                installed=True,
            )
        )
    return apps


# ---------------------------------------------------------------------------
# Обновления
# ---------------------------------------------------------------------------


def list_apt_updates() -> List[App]:
    """Пакеты APT, для которых есть обновление."""
    if not has_command("apt"):
        return []
    code, output = run_capture(["apt", "list", "--upgradable"], timeout=90)
    if code != 0:
        return []
    apps = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("Listing") or "/" not in line:
            continue
        parts = line.split("/")
        if len(parts) < 2:
            continue
        name = parts[0]
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9.+:-]*$", name):
            continue
        # «pkg/suite new-version arch [upgradable from: old-version]»
        columns = parts[1].split()
        version = columns[1] if len(columns) > 1 else (columns[0] if columns else "")
        apps.append(
            App(
                name=name,
                developer="APT",
                description="Доступно обновление",
                category="Обновления",
                source="apt-update",
                identifier=name,
                version=version,
            )
        )
    return apps


def list_flatpak_updates() -> List[App]:
    """Flatpak-приложения с доступными обновлениями."""
    if not has_command("flatpak"):
        return []
    apps = []
    for cells in flatpak_remote_rows(updates=True, timeout=60):
        identifier = cells[0]
        apps.append(
            App(
                name=cells[1] or identifier,
                developer="Flatpak",
                description="Доступно обновление",
                category="Обновления",
                source="flatpak-update",
                identifier=identifier,
                version=cells[3],
            )
        )
    return apps


def list_updates() -> List[App]:
    """Все доступные обновления: APT, Flatpak и контейнеры."""
    updates = list_apt_updates() + list_flatpak_updates()
    if container_running("spi-yum"):
        command = _container_command("spi-yum", ["dnf", "-q", "check-update"])
        if command is not None:
            code, output = run_capture(command, timeout=90)
            if code == 100:  # dnf возвращает 100, если есть обновления
                for line in output.splitlines():
                    parts = line.split()
                    if not parts or len(parts) < 3:
                        continue
                    name = parts[0].rsplit(".", 1)[0]
                    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$", name):
                        continue
                    updates.append(
                        App(
                            name=name,
                            developer="Fedora (контейнер)",
                            description="Доступно обновление в контейнере",
                            category="Обновления",
                            source="yum-update",
                            identifier=name,
                        )
                    )
    if container_running("spi-arch"):
        command = _container_command("spi-arch", ["yay", "-Qu"])
        if command is not None:
            code, output = run_capture(command, timeout=90)
            if code == 0:
                for line in output.splitlines():
                    parts = line.split()
                    if not parts:
                        continue
                    name = parts[0]
                    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$", name):
                        continue
                    updates.append(
                        App(
                            name=name,
                            developer="Arch (контейнер)",
                            description="Доступно обновление в контейнере",
                            category="Обновления",
                            source="aur-update",
                            identifier=name,
                        )
                    )
    return updates


def update_operations(apps: Sequence[App]) -> List[commands.Operation]:
    """Команды обновления для выбранных пакетов."""
    operations: List[commands.Operation] = []
    for app in apps:
        if app.source == "apt-update":
            operations.append(
                commands.Operation(
                    "Обновление %s" % app.name,
                    ["apt-get", "install", "-y", "--only-upgrade", app.identifier],
                    privileged=True,
                )
            )
        elif app.source == "flatpak-update":
            operations.append(
                commands.Operation(
                    "Обновление %s" % app.name,
                    ["flatpak", "update", "-y", app.identifier],
                    privileged=False,
                )
            )
        elif app.source == "yum-update":
            operations.append(
                commands.Operation(
                    "Обновление %s (Fedora)" % app.name,
                    [commands.spi_binary(), "install", "--yum", app.identifier],
                    privileged=False,
                )
            )
        elif app.source == "aur-update":
            operations.append(
                commands.Operation(
                    "Обновление %s (Arch)" % app.name,
                    [commands.spi_binary(), "install", "--aur", app.identifier],
                    privileged=False,
                )
            )
    return operations


# ---------------------------------------------------------------------------
# Прочее
# ---------------------------------------------------------------------------


def cache_files() -> List[Dict[str, object]]:
    return commands.downloaded_files()


def backend_status() -> Dict[str, bool]:
    """Какие источники и инструменты доступны прямо сейчас."""
    status = commands.available_backends()
    status["yum"] = container_running("spi-yum")
    status["aur"] = container_running("spi-arch")
    return status
