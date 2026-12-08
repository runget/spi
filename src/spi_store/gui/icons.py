"""Иконки приложений для графического режима.

Порядок поиска:
  1. иконка установленного приложения (файл .desktop в системе);
  2. тема иконок по нескольким вариантам имени;
  3. favicon с сайта разработчика (из URL пакета) — кэшируется;
  4. сгенерированный плейсхолдер: буква имени на цветном круге.

Последние два варианта готовятся всегда, поэтому интерфейс никогда
не показывает пустое место.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

from ..installed import KNOWN_PACKAGES  # noqa: E402
from ..model import App, SOURCE_APT, SOURCE_DRIVERS, SOURCE_FLATPAK, SOURCE_SPI  # noqa: E402
from ..util import has_command  # noqa: E402

try:
    import requests
except ImportError:  # pragma: no cover - requests обязателен для SPI
    requests = None

DESKTOP_DIRS = (
    "/usr/share/applications",
    "/usr/local/share/applications",
    os.path.expanduser("~/.local/share/applications"),
)

#: Палитра плейсхолдеров — приглушённые тона Material 3.
PLACEHOLDER_COLORS = (
    (0.00, 0.42, 0.36),
    (0.16, 0.31, 0.55),
    (0.43, 0.27, 0.53),
    (0.55, 0.33, 0.20),
    (0.20, 0.45, 0.25),
    (0.55, 0.25, 0.32),
    (0.18, 0.44, 0.52),
    (0.45, 0.38, 0.12),
)

#: Хосты, у которых favicon не отражает приложение (кодовые хостинги,
#: файловые хранилища) — для них лучше аккуратный плейсхолдер.
GENERIC_FAVICON_HOSTS = (
    "github.com",
    "www.github.com",
    "gitlab.com",
    "raw.githubusercontent.com",
    "objects.githubusercontent.com",
    "codeload.github.com",
    "drive.usercontent.google.com",
    "drive.google.com",
    "ftp.de.debian.org",
    "linux.dropbox.com",
)

GENERIC_ICONS = (
    "application-x-executable",
    "package-x-generic",
    "system-software-install",
    "application-x-executable-symbolic",
)

_ICON_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}">
  <circle cx="{half}" cy="{half}" r="{radius}" fill="{color}"/>
  <text x="{half}" y="{baseline}" font-family="sans-serif"
        font-size="{fontsize}" font-weight="bold" fill="#ffffff"
        text-anchor="middle">{letter}</text>
</svg>
"""


def _letter_for(name: str) -> str:
    """Первая значимая буква названия."""
    for char in (name or ""):
        if char.isalnum():
            return char.upper()
    return "?"


def _color_for(name: str) -> Tuple[float, float, float]:
    digest = hashlib.sha256((name or "?").encode("utf-8", "replace")).digest()
    return PLACEHOLDER_COLORS[digest[0] % len(PLACEHOLDER_COLORS)]


class DesktopIndex:
    """Индекс установленных приложений по файлам .desktop."""

    def __init__(self):
        self.entries: Dict[str, Tuple[str, str]] = {}
        self.by_icon: Dict[str, str] = {}
        self._stamp: Optional[float] = None

    def _current_stamp(self) -> float:
        newest = 0.0
        for directory in DESKTOP_DIRS:
            if not os.path.isdir(directory):
                continue
            try:
                newest = max(newest, os.path.getmtime(directory))
            except OSError:
                continue
        return newest

    def refresh(self, force: bool = False) -> "DesktopIndex":
        stamp = self._current_stamp()
        if not force and self._stamp is not None and stamp <= self._stamp:
            return self
        self._stamp = stamp
        self.entries = {}
        self.by_icon = {}
        for directory in DESKTOP_DIRS:
            if not os.path.isdir(directory):
                continue
            try:
                names = sorted(os.listdir(directory))
            except OSError:
                continue
            for filename in names:
                if not filename.endswith(".desktop"):
                    continue
                record = self._parse(os.path.join(directory, filename))
                if not record:
                    continue
                name, icon, exec_line = record
                if icon:
                    self.by_icon.setdefault(icon, name)
                for binary in self._binaries(exec_line):
                    self.entries.setdefault(binary, (name, icon))
        return self

    @staticmethod
    def _parse(path: str) -> Optional[Tuple[str, str, str]]:
        name = ""
        icon = ""
        exec_line = ""
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if line.startswith("[") and not line.startswith("[Desktop Entry"):
                        break
                    if line.startswith("Name="):
                        name = line.split("=", 1)[1].strip()
                    elif line.startswith("Icon="):
                        icon = line.split("=", 1)[1].strip()
                    elif line.startswith("Exec="):
                        exec_line = line.split("=", 1)[1].strip()
        except OSError:
            return None
        if not name:
            return None
        return name, icon, exec_line

    @staticmethod
    def _binaries(exec_line: str) -> List[str]:
        binaries: List[str] = []
        for token in re.split(r"\s+", exec_line or ""):
            token = token.strip('"\'%')
            if not token or token.startswith("-") or token.startswith("%"):
                continue
            binaries.append(os.path.basename(token))
        return binaries

    def lookup(self, candidates: List[str]) -> Optional[str]:
        """Имя иконки по кандидатам (имя пакета, бинарник)."""
        for candidate in candidates:
            if not candidate:
                continue
            record = self.entries.get(candidate)
            if record and record[1]:
                return record[1]
            if candidate in self.by_icon:
                return candidate
        return None


class IconProvider:
    """Достаёт иконки приложений и готовит плейсхолдеры."""

    def __init__(self, cache_dir: Optional[str] = None, size: int = 64):
        self.cache_dir = cache_dir or os.path.join(
            os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")),
            "spi-store",
            "icons",
        )
        self.size = size
        self.desktop = DesktopIndex()
        self._theme: Optional[Gtk.IconTheme] = None
        self._pending = set()
        self._lock = threading.Lock()
        self._cache: Dict[Tuple[str, int], object] = {}
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="spi-icon")

    # -- тема иконок ------------------------------------------------------

    @property
    def theme(self) -> Optional[Gtk.IconTheme]:
        if self._theme is None:
            try:
                self._theme = Gtk.IconTheme.get_default()
            except Exception:
                self._theme = None
        return self._theme

    # -- кандидаты имён ---------------------------------------------------

    @staticmethod
    def candidates(app: App) -> List[str]:
        names: List[str] = []
        for source in (app.identifier, app.name):
            if source and source not in names:
                names.append(source)
        for known in KNOWN_PACKAGES.get((app.name or "").lower(), ()):
            if known not in names:
                names.append(known)
        extra = {
            "chrome": ("google-chrome",),
            "vs-code": ("visual-studio-code", "code"),
            "cursor-ai": ("cursor", "visual-studio-code"),
            "discord": ("discord",),
            "lutris": ("lutris",),
            "pegasus-fe": ("pegasus",),
            "portproton": ("portproton", "wine"),
            "docker-desktop": ("docker",),
            "dropbox": ("dropbox",),
            "teamviewer": ("teamviewer",),
            "grub-customizer": ("grub-customizer", "system-software-install"),
            "p7zip": ("p7zip", "file-roller"),
            "appimagepool": ("appimagepool",),
            "xemu": ("xemu",),
            "baldi": ("baldi",),
            "andryemu-android4": ("android",),
        }.get((app.name or "").lower(), ())
        for known in extra:
            if known not in names:
                names.append(known)
        return names

    # -- синхронный поиск -------------------------------------------------

    def pixbuf_for(self, app: App, size: Optional[int] = None) -> Optional[GdkPixbuf.Pixbuf]:
        """Иконка из темы или .desktop — без сети."""
        size = size or self.size
        theme = self.theme
        if theme is not None:
            self.desktop.refresh()
            icon_name = self.desktop.lookup(self.candidates(app))
            if icon_name:
                try:
                    pixbuf = theme.load_icon(icon_name, size, Gtk.IconLookupFlags.FORCE_SIZE)
                    if pixbuf:
                        return pixbuf
                except Exception:
                    pass
            for candidate in self.candidates(app):
                try:
                    if not theme.has_icon(candidate):
                        continue
                    pixbuf = theme.load_icon(candidate, size, Gtk.IconLookupFlags.FORCE_SIZE)
                    if pixbuf:
                        return pixbuf
                except Exception:
                    continue
        return self.placeholder(app, size)

    def placeholder(self, app: App, size: Optional[int] = None) -> Optional[GdkPixbuf.Pixbuf]:
        """Сгенерированная иконка: буква названия на цветном круге."""
        size = size or self.size
        letter = _letter_for(app.name)
        red, green, blue = _color_for(app.name)
        stamp = "%s|%02x%02x%02x" % (letter, int(red * 255), int(green * 255), int(blue * 255))
        cache_key = (stamp, size)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached
        svg = _ICON_SVG.format(
            size=size,
            half=size // 2,
            radius=int(size * 0.46),
            color="#%02x%02x%02x" % (int(red * 255), int(green * 255), int(blue * 255)),
            fontsize=int(size * 0.5),
            baseline=int(size * 0.66),
            letter=letter.replace("&", "&amp;").replace("<", "&lt;"),
        )
        key = hashlib.sha1(stamp.encode("utf-8")).hexdigest()[:16]
        svg_path = os.path.join(self.cache_dir, "ph-%s-%d.svg" % (key, size))
        png_path = os.path.join(self.cache_dir, "ph-%s-%d.png" % (key, size))
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            if os.path.isfile(png_path):
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_size(png_path, size, size)
                if len(self._cache) < 512:
                    self._cache[cache_key] = pixbuf
                return pixbuf
            with open(svg_path, "w", encoding="utf-8") as handle:
                handle.write(svg)
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_size(svg_path, size, size)
            try:
                pixbuf.savev(png_path, "png", [], [])
            except Exception:
                pass
            if len(self._cache) < 512:
                self._cache[cache_key] = pixbuf
            return pixbuf
        except Exception:
            return self.generic(size)

    def generic(self, size: Optional[int] = None) -> Optional[GdkPixbuf.Pixbuf]:
        """Типовая иконка темы — последний запасной вариант."""
        size = size or self.size
        theme = self.theme
        if theme is None:
            return None
        for name in GENERIC_ICONS:
            try:
                if theme.has_icon(name):
                    return theme.load_icon(name, size, Gtk.IconLookupFlags.FORCE_SIZE)
            except Exception:
                continue
        return None

    # -- favicon из сети --------------------------------------------------

    @staticmethod
    def _domain_for(app: App) -> Optional[str]:
        url = app.url or ""
        if not url:
            return None
        match = re.match(r"^[a-z]+://([^/:?#]+)", url, re.IGNORECASE)
        if not match:
            return None
        domain = match.group(1).lower()
        if domain.startswith("www."):
            domain = domain[4:]
        if "." not in domain:
            return None
        if domain in GENERIC_FAVICON_HOSTS:
            return None
        return domain

    def _favicon_path(self, domain: str) -> str:
        digest = hashlib.sha1(domain.encode("utf-8")).hexdigest()[:16]
        return os.path.join(self.cache_dir, "fav-%s.ico" % digest)

    def shutdown(self) -> None:
        """Останавливает пул иконок; повторный вызов безопасен."""
        pool = self._pool
        if pool is None:
            return
        self._pool = None
        pool.shutdown(wait=False, cancel_futures=True)

    def load_remote(self, app: App, size: Optional[int], callback) -> None:
        """Фоновая загрузка favicon; callback(app, pixbuf) вызывается в главном потоке."""
        domain = self._domain_for(app)
        if not domain:
            return
        key = (domain, size or self.size)
        with self._lock:
            if key in self._pending:
                return
            self._pending.add(key)

        def worker() -> None:
            pixbuf = None
            path = self._favicon_path(domain)
            try:
                if not os.path.isfile(path):
                    if not self._download_favicon(domain, path):
                        raise OSError("нет favicon")
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_size(path, size or self.size, size or self.size)
            except Exception:
                pixbuf = None
            with self._lock:
                self._pending.discard(key)
            if pixbuf is not None:
                GLib.idle_add(callback, app, pixbuf)

        pool = self._pool
        if pool is None:
            return
        try:
            pool.submit(worker)
        except RuntimeError:
            pass

    @staticmethod
    def _download_favicon(domain: str, target: str) -> bool:
        if requests is None:
            return False
        # Крупные иконки — первыми: мелкие favicon.ico размываются при увеличении.
        urls = [
            "https://%s/apple-touch-icon.png" % domain,
            "https://%s/favicon.png" % domain,
            "https://%s/favicon.ico" % domain,
        ]
        headers = {"User-Agent": "SPI/v4"}
        for url in urls:
            try:
                response = requests.get(url, timeout=6, headers=headers)
                if response.status_code != 200 or not response.content:
                    continue
                if len(response.content) > 512 * 1024:
                    continue
                content_type = response.headers.get("content-type", "").lower()
                if "html" in content_type or "text/" in content_type:
                    continue
                if b"<html" in response.content[:200].lower():
                    continue
                if len(response.content) < 256:
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as handle:
                    handle.write(response.content)
                return True
            except Exception:
                continue
        return False
