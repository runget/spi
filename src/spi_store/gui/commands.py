"""Единая карта операций SPI.

Графический и терминальный режимы строят команды через этот модуль, поэтому
набор возможностей у интерфейсов один: установка и удаление из любого
источника, локальные файлы, архивы, контейнеры, запуск программы, обновление
системы и работа с кэшем.
"""

from __future__ import annotations

import os
import re
import shutil
from typing import Dict, List, Optional, Sequence

from ..model import App, SOURCE_APT, SOURCE_DRIVERS, SOURCE_FLATPAK, SOURCE_SPI
from ..util import cache_dir_is_safe

SPI_DIR = "/usr/share/spi"


def spi_binary() -> str:
    """Путь к основному CLI SPI."""
    found = shutil.which("spi")
    return found or "/usr/bin/spi"


def spi_path(name: str) -> str:
    """Путь к модулю SPI (spm, rdt) рядом с установленным пакетом."""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for candidate in (os.path.join(os.path.dirname(here), name), os.path.join(SPI_DIR, name)):
        if os.path.isfile(candidate):
            return candidate
    return os.path.join(SPI_DIR, name)


def driver_path() -> str:
    return spi_path("rdt")


def manager_path() -> str:
    return spi_path("spm")


def download_dir() -> str:
    env = os.environ.get("SPI_DOWNLOAD_DIR")
    if env:
        return env
    if os.geteuid() == 0:
        return "/var/cache/spi/downloads"
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(cache, "spi", "downloads")


class Operation:
    """Операция: заголовок, команда и признак необходимости прав root."""

    def __init__(
        self,
        title: str,
        argv: Sequence[str],
        privileged: bool = False,
        env: Optional[Dict[str, str]] = None,
        description: str = "",
    ):
        self.title = title
        self.argv = list(argv)
        self.privileged = privileged
        self.env = env or {}
        self.description = description or title

    def __repr__(self) -> str:  # pragma: no cover - служебное
        return "<Operation %s>" % self.title


# ---------------------------------------------------------------------------
# Установка
# ---------------------------------------------------------------------------


def install_app(app: App) -> Operation:
    """Команда установки приложения из его источника."""
    if app.source == SOURCE_FLATPAK:
        return Operation(
            "Установка %s" % app.name,
            [spi_binary(), "install", "--flatpak", app.identifier],
            privileged=False,
            description="Flatpak устанавливается в профиль пользователя",
        )
    if app.source == SOURCE_APT:
        return Operation(
            "Установка %s" % app.name,
            [spi_binary(), "install", "--apt", app.identifier],
            privileged=True,
        )
    if app.source == SOURCE_DRIVERS:
        return Operation(
            "Установка драйверов %s" % app.name,
            [spi_binary(), "install", "--driver", app.identifier],
            privileged=True,
        )
    if app.source == "yum":
        return Operation(
            "Установка %s (Fedora)" % app.name,
            [spi_binary(), "install", "--yum", app.identifier],
            privileged=False,
            description="Установка в контейнер Fedora",
        )
    if app.source == "aur":
        return Operation(
            "Установка %s (AUR)" % app.name,
            [spi_binary(), "install", "--aur", app.identifier],
            privileged=False,
            description="Установка из AUR через контейнер Arch",
        )
    if app.source == SOURCE_SPI:
        return Operation(
            "Установка %s" % app.name,
            [spi_binary(), "install", "--spi", app.identifier],
            privileged=True,
        )
    return Operation("Установка %s" % app.name, [spi_binary(), "install", "--apt", app.identifier], privileged=True)


def install_local_file(path: str) -> Optional[Operation]:
    """Установка локального файла: .deb, .rpm или архив с init.conf."""
    name = os.path.basename(path)
    lower = name.lower()
    if lower.endswith(".deb"):
        return Operation("Установка %s" % name, [spi_binary(), "install", "--deb", path], privileged=True)
    if lower.endswith(".rpm"):
        return Operation("Установка %s" % name, [spi_binary(), "install", "--alien", path], privileged=True)
    if lower.endswith((".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2", ".tbz2")):
        return Operation("Установка %s" % name, [spi_binary(), "install", "--archive", path], privileged=True)
    return None


def install_driver(kind: str) -> Operation:
    return Operation(
        "Установка драйверов %s" % kind,
        [spi_binary(), "install", "--driver", kind],
        privileged=True,
    )


def download_app(app: App) -> Optional[Operation]:
    """Скачать пакет без установки — только для репозитория SPI."""
    if app.source != SOURCE_SPI:
        return None
    return Operation(
        "Загрузка %s" % app.name,
        ["python3", manager_path(), "download", app.identifier],
        privileged=False,
    )


# ---------------------------------------------------------------------------
# Удаление
# ---------------------------------------------------------------------------


def remove_app(app: App, packages: Optional[Sequence[str]] = None) -> Optional[Operation]:
    """Команда удаления приложения."""
    if app.source == SOURCE_FLATPAK:
        return Operation(
            "Удаление %s" % app.name,
            [spi_binary(), "remove", "--flatpak", app.identifier],
            privileged=False,
        )
    if app.source in ("yum", "aur"):
        flag = "--yum" if app.source == "yum" else "--aur"
        return Operation(
            "Удаление %s" % app.name,
            [spi_binary(), "remove", flag, app.identifier],
            privileged=False,
        )
    if app.source == SOURCE_DRIVERS:
        targets = list(packages or app.packages)
        if not targets:
            return None
        return Operation(
            "Удаление драйверов %s" % app.name,
            [spi_binary(), "remove", "--apt"] + targets,
            privileged=True,
        )
    targets = list(packages or [])
    if not targets and app.identifier:
        targets = [app.identifier]
    if not targets:
        return None
    return Operation(
        "Удаление %s" % app.name,
        [spi_binary(), "remove", "--apt"] + targets,
        privileged=True,
    )


def remove_archive_app(name: str) -> Operation:
    """Удаление приложения, установленного из tar-архива."""
    return Operation(
        "Удаление %s" % name,
        [spi_binary(), "remove", "--archive", name],
        privileged=True,
    )


# ---------------------------------------------------------------------------
# Обслуживание
# ---------------------------------------------------------------------------


def update_repo(url: Optional[str] = None) -> Operation:
    argv = [spi_binary(), "repo-update"]
    if url:
        argv.append(url)
    return Operation("Обновление списка пакетов", argv, privileged=True)


def update_system() -> Operation:
    """Обновление APT, Flatpak и контейнеров — полный `spi update`."""
    return Operation(
        "Обновление системы",
        [spi_binary(), "update"],
        privileged=True,
        description="apt-get upgrade, flatpak update и обновление контейнеров",
    )


def cleanup_cache() -> Operation:
    directory = download_dir()
    if not cache_dir_is_safe(directory):
        return Operation(
            "Очистка кэша отменена",
            ["true"],
            description="Небезопасный каталог кэша: %s" % directory,
        )
    return Operation(
        "Очистка кэша загрузок",
        [
            "find",
            directory,
            "-maxdepth",
            "1",
            "-type",
            "f",
            "(",
            "-name",
            "*.deb",
            "-o",
            "-name",
            "*.part",
            ")",
            "-print",
            "-delete",
        ],
        privileged=True,
    )


def run_program(name: str, arguments: Optional[Sequence[str]] = None) -> Operation:
    """Запуск программы (в том числе из контейнера)."""
    argv = [spi_binary(), "run", name] + list(arguments or [])
    return Operation(
        "Запуск %s" % name,
        argv,
        privileged=False,
        description="Программа запускается в фоне, журнал покажет её вывод",
    )


# ---------------------------------------------------------------------------
# Контейнеры с другими дистрибутивами
# ---------------------------------------------------------------------------

CONTAINER_IMAGES = {
    "yum": ("spi-yum", "quay.io/fedora/fedora:latest", "Fedora"),
    "aur": ("spi-arch", "docker.io/library/archlinux:latest", "Arch"),
}


def container_install(kind: str, package: str) -> Operation:
    """Установка пакета в контейнер с другим дистрибутивом.

    Контейнер создаётся лениво самим CLI SPI при первом обращении.
    """
    flag = "--yum" if kind == "yum" else "--aur"
    label = "Fedora" if kind == "yum" else "Arch"
    return Operation(
        "Установка %s в контейнер %s" % (package, label),
        [spi_binary(), "install", flag, package],
        privileged=False,
        description="Контейнер %s создаётся при первом обращении" % CONTAINER_IMAGES[kind][0],
    )


def container_remove(kind: str, package: str) -> Operation:
    """Удаление пакета из контейнера с другим дистрибутивом."""
    flag = "--yum" if kind == "yum" else "--aur"
    label = "Fedora" if kind == "yum" else "Arch"
    return Operation(
        "Удаление %s из контейнера %s" % (package, label),
        [spi_binary(), "remove", flag, package],
        privileged=False,
    )


def container_create(kind: str) -> Optional[Operation]:
    """Создание контейнера с другим дистрибутивом."""
    if kind not in CONTAINER_IMAGES:
        return None
    name, image, label = CONTAINER_IMAGES[kind]
    if kind == "yum":
        script = (
            "distrobox create --name %s --image %s --yes" % (name, image)
        )
    else:
        script = (
            "distrobox create --name %s --image %s --yes && "
            "distrobox enter %s -- sudo pacman -Sy --noconfirm --needed base-devel git && "
            "distrobox enter %s -- bash -lc 'command -v yay >/dev/null 2>&1 || "
            "{ rm -rf /tmp/yay-build; git clone --depth=1 https://aur.archlinux.org/yay.git "
            "/tmp/yay-build && cd /tmp/yay-build && makepkg -si --noconfirm; }'" % (name, image, name, name)
        )
    return Operation(
        "Создание контейнера %s" % label,
        ["sh", "-c", script],
        privileged=False,
        description="Загружается образ %s" % image,
    )


def container_search(kind: str, query: str) -> Optional[Operation]:
    """Поиск пакета в контейнере (как это делает spi search)."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+@/-]*", query or ""):
        return None
    if kind == "yum":
        script = "distrobox enter spi-yum -- dnf -q search %s" % query
    else:
        script = "distrobox enter spi-arch -- yay -Ss %s" % query
    return Operation(
        "Поиск в контейнере: %s" % query,
        ["sh", "-c", script],
        privileged=False,
    )


def downloaded_files() -> List[Dict[str, object]]:
    """Список скачанных файлов в кэше."""
    directory = download_dir()
    result: List[Dict[str, object]] = []
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return result
    for name in names:
        if not name.endswith((".deb", ".part")):
            continue
        path = os.path.join(directory, name)
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        result.append({"name": name, "path": path, "size": size})
    return result


def repo_dir() -> str:
    return os.environ.get("SPI_REPO_DIR", "/etc/spi/repo")


def repo_url_file() -> str:
    return os.path.join(repo_dir(), "repo.url")


def repo_url() -> str:
    """URL списка пакетов SPI, заданный пользователем."""
    env = os.environ.get("SPI_REPO_URL")
    if env:
        return env
    try:
        with open(repo_url_file(), "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        pass
    return ""


def set_repo_url(url: str) -> Optional[Operation]:
    """Сохраняет URL списка пакетов SPI; пустой URL сбрасывает настройку."""
    if not url:
        return Operation(
            "Сброс адреса списка пакетов",
            ["rm", "-f", repo_url_file()],
            privileged=True,
            description="Будет использован адрес по умолчанию",
        )
    if not re.match(r"^https?://", url):
        return None
    return Operation(
        "Сохранение адреса списка пакетов",
        [spi_binary(), "repo-update", url],
        privileged=True,
        description=url,
    )


def available_backends() -> Dict[str, bool]:
    """Какие вспомогательные инструменты есть в системе."""
    return {
        "flatpak": shutil.which("flatpak") is not None,
        "distrobox": shutil.which("distrobox") is not None,
        "podman": shutil.which("podman") is not None,
        "docker": shutil.which("docker") is not None,
        "pkexec": shutil.which("pkexec") is not None,
        "alien": shutil.which("alien") is not None,
    }
