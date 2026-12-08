"""Полноэкранный интерфейс `spi store tui` на curses.

Раскладка повторяет структуру графического менеджера приложений:
список категорий слева, каталог приложений справа, панель подробностей
внизу, строка поиска сверху и строка состояния с подсказками внизу экрана.
Изображения не используются: всё оформление текстовое.
"""

from __future__ import annotations

import curses
import locale
import os
import subprocess
import sys
import threading
import time
from collections import deque
from typing import Dict, List, Optional, Sequence, Tuple

from . import PRODUCT, VERSION, version_label
from .actions import StoreActions, Task
from .model import (
    App,
    Catalog,
    CATEGORY_ALL,
    category_label,
    SOURCE_APT,
    SOURCE_ARCHIVE,
    SOURCE_AUR,
    SOURCE_DRIVERS,
    SOURCE_FLATPAK,
    SOURCE_SPI,
    SOURCE_YUM,
)
from .util import elide, human_size, pad

MIN_WIDTH = 64
MIN_HEIGHT = 18

#: Код возврата, означающий «полноэкранный режим недоступен».
FALLBACK = 2

C_HEADER = 1
C_SELECTED = 2
C_SIDEBAR = 3
C_DIM = 4
C_STATUS = 5
C_OK = 6
C_WARN = 7
C_ERR = 8
C_ACCENT = 9
C_BORDER = 10
C_SIDEBAR_SEL = 11

HELP_LINES = [
    ("Up/Down, PgUp/PgDn", "прокрутка каталога"),
    ("Home/End", "первый и последний пакет"),
    ("Tab", "переключить панель: категории / пакеты"),
    ("Enter", "меню действий для выбранного пакета"),
    ("i", "установить выбранный пакет"),
    ("r", "удалить выбранный пакет"),
    ("d", "скачать .deb без установки"),
    ("/", "поиск по каталогу"),
    ("I", "установить локальный .deb/.rpm/архив"),
    ("s", "изменить сортировку"),
    ("f", "показывать только установленные"),
    ("u", "обновить список пакетов репозитория"),
    ("U", "обновить всё: APT, Flatpak, контейнеры"),
    ("C", "контейнеры Fedora и Arch: создать, обновить, удалить"),
    ("N", "установить пакет в контейнер по имени"),
    ("D", "список драйверов"),
    ("T", "диагностика системы"),
    ("M", "загруженные файлы и очистка кэша"),
    ("c", "очистить кэш загрузок"),
    ("R", "перечитать каталог"),
    ("l", "показать журнал операций"),
    ("?", "эта справка"),
    ("q", "выход"),
]

SORT_LABELS = [
    "по имени",
    "по разработчику",
    "по источнику",
    "по размеру",
    "по категории",
]


def wrap_paragraphs(text: str, width: int) -> List[str]:
    """Переносит текст, сохраняя переводы строк."""
    result: List[str] = []
    for paragraph in (text or "").split("\n"):
        result.extend(wrap_paragraphs_block(paragraph, width))
    return result or [""]


def wrap_paragraphs_block(text: str, width: int) -> List[str]:
    if width <= 0:
        return [""]
    words = (text or "").split()
    if not words:
        return [""]
    lines: List[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current = current + " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


class SidebarEntry:
    __slots__ = ("label", "kind", "value")

    def __init__(self, label: str, kind: str, value: str = ""):
        self.label = label
        self.kind = kind
        self.value = value


class CursesUI:
    """Интерфейс магазина приложений в терминале."""

    #: Код возврата, означающий «полноэкранный режим недоступен».
    FALLBACK = FALLBACK

    def __init__(self, catalog: Catalog, actions: StoreActions, options=None, index=None):
        self.catalog = catalog
        self.actions = actions
        self.options = options
        self.index = index
        self.stdscr = None
        self.running = True

        self.source = "all"
        self.category = CATEGORY_ALL
        self.only_installed = False
        self.query = ""
        self.sort_mode = "name"
        self.focus = "list"

        self.selected = 0
        self.list_top = 0
        self.side_top = 0
        self.side_index = 0
        self.sidebar: List[SidebarEntry] = []

        self.message = ""
        self.message_kind = "info"
        self.log_lines: deque = deque(maxlen=500)
        self.show_log = False
        self.task: Optional[Task] = None
        self.task_app: Optional[App] = None
        self.task_lines: List[str] = []
        self.dialog = None
        self.dialog_result: Optional[Dict[str, object]] = None
        self.search_input = ""
        self.search_cursor = 0
        #: "filter" — поиск по каталогу, "file" — путь к локальному пакету.
        self.search_mode = "filter"
        self.spinner_index = 0
        self.last_spin = 0.0
        self.width = 80
        self.height = 24
        self.exit_code = 0
        self._visible: Optional[List[App]] = None
        self.loader = None
        #: Список обновлений грузится в фоне, чтобы окно не замирало.
        self.update_apps: Optional[List[App]] = None
        self.updates_loading = False
        self.updates_ready = False
        #: Пакеты контейнеров: dnf/pacman отвечают долго, грузим в фоне.
        self.container_loaded: Dict[str, bool] = {"yum": False, "aur": False}
        self.container_loading: set = set()
        self.container_pending: Dict[str, List[App]] = {}
        self.container_ready: List[str] = []
        self.container_kind = "yum"
        self.archive_loaded = False
        #: Кэш состояния контейнеров, чтобы не звать distrobox на каждый кадр.
        self.container_state: Dict[str, bool] = {}
        self.container_state_time = 0.0
        #: Действия диалогов «Контейнеры» и «Обслуживание».
        self.pending_actions: List[Tuple[str, Optional[str]]] = []
        #: Контейнер, который меняет текущая задача (для перечитывания списка).
        self.container_task_kind: Optional[str] = None

    # ------------------------------------------------------------------
    # Запуск
    # ------------------------------------------------------------------

    def run(self) -> int:
        try:
            locale.setlocale(locale.LC_ALL, "")
        except locale.Error:
            pass
        try:
            return curses.wrapper(self._main)
        except curses.error as exc:
            sys.stderr.write("[!] Не удалось запустить полноэкранный режим: %s\n" % exc)
            return FALLBACK

    def read_key(self) -> int:
        """Читает клавишу, включая многобайтовые (кириллица).

        getch() отдаёт только байт и режет UTF-8; get_wch() возвращает
        символ строкой, его код и передаём дальше.
        """
        try:
            key = self.stdscr.get_wch()
        except curses.error:
            return -1
        if isinstance(key, str):
            if len(key) == 1:
                return ord(key)
            return -1
        return int(key)

    def _main(self, stdscr) -> int:
        self.stdscr = stdscr
        self._setup()
        self.load_archive_apps()
        self.rebuild_sidebar()
        self.refresh_view(reset=True)
        while self.running:
            self.draw()
            try:
                key = self.read_key()
            except curses.error:
                key = -1
            if key != -1:
                self.handle_key(key)
            self.pump_task()
            self.poll_loader()
        return self.exit_code

    def poll_loader(self) -> None:
        """Подхватывает каталог и список обновлений, догруженные в фоне."""
        if self.updates_ready:
            self.updates_ready = False
            self.invalidate()
            self.rebuild_sidebar()
            if self.source == "updates":
                count = len(self.update_apps or [])
                if count:
                    self.set_message("[i] Доступно обновлений: %d" % count)
                else:
                    self.set_message("[OK] Обновлений нет", "ok")
            else:
                self.set_message("[i] Проверка обновлений завершена")
        if self.container_ready:
            finished = self.container_ready
            self.container_ready = []
            for kind in finished:
                apps = self.container_pending.pop(kind, [])
                self.catalog.remove_source(kind)
                self.catalog.extend(apps)
                self.container_loaded[kind] = True
                self.container_loading.discard(kind)
                if self.source == kind:
                    self.set_message("[OK] Пакеты %s: %d" % (
                        self.actions.container_label(kind), len(apps)))
            self.invalidate()
            self.rebuild_sidebar()
        loader = self.loader
        if loader is None:
            return
        if loader.poll():
            self.refresh_view()
            self.rebuild_sidebar()
            self.set_message("[i] Каталог достроен: %d приложений" % len(self.catalog))

    def _setup(self) -> None:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        stdscr = self.stdscr
        stdscr.keypad(True)
        stdscr.timeout(250)
        try:
            curses.start_color()
            curses.use_default_colors()
        except curses.error:
            pass
        self._init_colors()
        self.height, self.width = stdscr.getmaxyx()

    def _init_colors(self) -> None:
        pairs = {
            C_HEADER: (curses.COLOR_WHITE, curses.COLOR_BLUE),
            C_SELECTED: (curses.COLOR_WHITE, -1),
            C_SIDEBAR: (curses.COLOR_YELLOW, -1),
            C_DIM: (curses.COLOR_CYAN, -1),
            C_STATUS: (curses.COLOR_WHITE, -1),
            C_OK: (curses.COLOR_GREEN, -1),
            C_WARN: (curses.COLOR_YELLOW, -1),
            C_ERR: (curses.COLOR_RED, -1),
            C_ACCENT: (curses.COLOR_CYAN, -1),
            C_BORDER: (curses.COLOR_BLUE, -1),
            C_SIDEBAR_SEL: (curses.COLOR_BLACK, curses.COLOR_CYAN),
        }
        for index, (foreground, background) in pairs.items():
            try:
                curses.init_pair(index, foreground, background)
            except curses.error:
                continue

    # ------------------------------------------------------------------
    # Данные
    # ------------------------------------------------------------------

    def invalidate(self) -> None:
        self._visible = None

    def visible_apps(self) -> List[App]:
        if self.source == "updates":
            if self._visible is None:
                self._visible = self.catalog.sort(self.update_apps or [], self.sort_mode)
            return self._visible
        if self._visible is None:
            apps = self.catalog.filter(
                source=self.source,
                category=self.category,
                query=self.query,
                only_installed=self.only_installed,
            )
            self._visible = self.catalog.sort(apps, self.sort_mode)
        return self._visible

    def rebuild_sidebar(self) -> None:
        updates_label = "Обновления"
        if self.updates_loading:
            updates_label += " (…) "
        elif self.update_apps is not None:
            updates_label += " (%d)" % len(self.update_apps)
        entries = [
            SidebarEntry("Все приложения", "all"),
            SidebarEntry("Установленные", "installed"),
            SidebarEntry(updates_label.strip(), "updates"),
            SidebarEntry("SPI-репозиторий", "source", SOURCE_SPI),
            SidebarEntry("APT", "source", SOURCE_APT),
            SidebarEntry("Flatpak", "source", SOURCE_FLATPAK),
            SidebarEntry("Драйверы", "source", SOURCE_DRIVERS),
            SidebarEntry(self.container_entry_label("Fedora", SOURCE_YUM, "spi-yum"), "source", SOURCE_YUM),
            SidebarEntry(self.container_entry_label("Arch", SOURCE_AUR, "spi-arch"), "source", SOURCE_AUR),
            SidebarEntry(self.archive_entry_label(), "source", SOURCE_ARCHIVE),
        ]
        categories = self.catalog.categories(self.source, self.only_installed)
        if categories:
            entries.append(SidebarEntry("--- Категории ---", "separator"))
            counts = self.catalog.category_counts(self.source)
            for category in categories:
                entries.append(SidebarEntry("%s (%d)" % (category_label(category), counts.get(category, 0)), "category", category))
        self.sidebar = entries
        if self.side_index >= len(self.sidebar):
            self.side_index = 0

    # ------------------------------------------------------------------
    # Контейнеры и архивы
    # ------------------------------------------------------------------

    def container_available(self, kind: str) -> bool:
        now = time.time()
        if now - self.container_state_time > 15:
            try:
                from .gui.catalogue import container_running

                self.container_state = {
                    "yum": container_running("spi-yum"),
                    "aur": container_running("spi-arch"),
                }
            except Exception:  # noqa: BLE001 — distrobox может отсутствовать
                self.container_state = {"yum": False, "aur": False}
            self.container_state_time = now
        return bool(self.container_state.get(kind))

    def container_entry_label(self, label: str, kind: str, name: str) -> str:
        if not self.container_available(kind):
            return "%s — нет" % label
        if kind in self.container_loading:
            return "%s (…)" % label
        if self.container_loaded.get(kind):
            return "%s (%d)" % (label, len(self.catalog.by_source(kind)))
        return label

    def archive_entry_label(self) -> str:
        count = len(self.catalog.by_source(SOURCE_ARCHIVE))
        return "Архивы (/opt) (%d)" % count if count else "Архивы (/opt)"

    def load_archive_apps(self) -> None:
        if self.archive_loaded:
            return
        self.archive_loaded = True
        try:
            from .gui.catalogue import list_archive_apps

            self.catalog.extend(list_archive_apps())
        except Exception:  # noqa: BLE001 — /opt может быть пуст
            pass

    def ensure_container_apps(self, kind: str, force: bool = False) -> None:
        """Грузит пакеты контейнера в фоне: dnf и pacman отвечают долго."""
        if not self.container_available(kind):
            self.set_message(
                "[i] Контейнер %s не создан — C: управление контейнерами"
                % self.actions.container_label(kind)
            )
            return
        if kind in self.container_loading:
            return
        if self.container_loaded.get(kind) and not force:
            return
        self.container_loading.add(kind)
        self.rebuild_sidebar()
        self.set_message("[..] Загрузка пакетов %s…" % self.actions.container_label(kind))
        threading.Thread(target=self._load_container, args=(kind,), daemon=True).start()

    def _load_container(self, kind: str) -> None:
        try:
            from .gui.catalogue import list_container_packages

            apps = list_container_packages(kind)
        except Exception:  # noqa: BLE001 — каталог не должен ронять магазин
            apps = []
        self.container_pending[kind] = apps
        self.container_ready.append(kind)

    def refresh_containers(self, kind: Optional[str] = None) -> None:
        """Сбрасывает кэш после создания, удаления или изменения контейнера."""
        try:
            from .gui.catalogue import invalidate_container_cache

            invalidate_container_cache(kind)
        except Exception:  # noqa: BLE001
            pass
        self.container_state_time = 0.0
        kinds = [kind] if kind else ["yum", "aur"]
        for item in kinds:
            self.container_loaded[item] = False
            if self.source == item:
                self.ensure_container_apps(item, force=True)
        self.rebuild_sidebar()

    def refresh_view(self, reset: bool = False) -> None:
        self.invalidate()
        apps = self.visible_apps()
        if reset:
            self.selected = 0
            self.list_top = 0
        elif apps:
            self.selected = min(self.selected, len(apps) - 1)
        else:
            self.selected = 0

    def current_app(self) -> Optional[App]:
        apps = self.visible_apps()
        if not apps:
            return None
        if 0 <= self.selected < len(apps):
            return apps[self.selected]
        return None

    # ------------------------------------------------------------------
    # Отрисовка
    # ------------------------------------------------------------------

    def draw(self) -> None:
        stdscr = self.stdscr
        stdscr.erase()
        self.height, self.width = stdscr.getmaxyx()

        if self.width < MIN_WIDTH or self.height < MIN_HEIGHT:
            message = "Терминал мал: нужно %dx%d, сейчас %dx%d" % (
                MIN_WIDTH, MIN_HEIGHT, self.width, self.height)
            self.addstr_safe(0, 0, message[: max(0, self.width - 1)], self.attr(C_WARN))
            stdscr.refresh()
            return

        self.draw_header()
        self.draw_search()
        self.draw_body()
        self.draw_status()
        self.draw_message()

        if self.dialog:
            self.draw_dialog()
        stdscr.refresh()

    def draw_header(self) -> None:
        stats = self.catalog.stats()
        long_title = " %s %s " % (PRODUCT, version_label())
        short_title = " %s %s " % (PRODUCT, VERSION)
        values = (
            stats.get(SOURCE_SPI, 0),
            stats.get(SOURCE_APT, 0),
            stats.get(SOURCE_FLATPAK, 0),
            stats.get(SOURCE_DRIVERS, 0),
            stats.get("installed", 0),
        )
        full = " SPI %d | APT %d | Flatpak %d | Драйверы %d | Установлено %d " % values
        medium = " SPI %d | APT %d | Flatpak %d | Драйверы %d " % values[:4]
        compact = " SPI %d | APT %d " % values[:2]

        title = long_title
        counters = ""
        for candidate_title, candidate_counters in (
            (long_title, full),
            (short_title, full),
            (long_title, medium),
            (short_title, medium),
            (long_title, compact),
            (short_title, compact),
        ):
            if len(candidate_title) + len(candidate_counters) + 1 <= self.width:
                title = candidate_title
                counters = candidate_counters
                break
        else:
            title = short_title

        self.addstr_safe(0, 0, " " * self.width, self.attr(C_HEADER))
        if counters:
            self.addstr_safe(0, self.width - len(counters) - 1, counters, self.attr(C_HEADER))
        self.addstr_safe(0, 0, title, self.attr(C_HEADER, curses.A_BOLD))

    def draw_search(self) -> None:
        if self.search_mode == "file":
            label = " Файл: "
        elif self.search_mode == "container":
            label = " Пакет %s: " % ("Fedora" if self.container_kind == "yum" else "Arch")
        else:
            label = " Поиск: "
        focus = "категории" if self.focus == "sidebar" else "пакеты"
        marker = "[фокус: %s]" % focus
        if len(marker) < self.width:
            self.addstr_safe(1, self.width - len(marker) - 1, marker, self.attr(C_ACCENT, curses.A_BOLD))
        if self.focus == "search":
            self.addstr_safe(1, 0, label, self.attr(C_ACCENT, curses.A_BOLD))
            self.addstr_safe(1, len(label), self.search_input, self.attr(C_SELECTED))
            cursor = len(label) + min(self.search_cursor, max(0, self.width - len(label) - 2))
            try:
                self.stdscr.move(1, cursor)
                curses.curs_set(1)
            except curses.error:
                pass
            return
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.addstr_safe(1, 0, label, self.attr(C_DIM))
        if self.query:
            self.addstr_safe(1, len(label), self.query, self.attr(C_ACCENT))
            self.addstr_safe(1, len(label) + len(self.query), "  (поиск активен)", self.attr(C_DIM))
        elif self.search_mode == "file":
            self.addstr_safe(1, len(label), "путь к .deb/.rpm/архиву и Enter", self.attr(C_DIM))
        elif self.search_mode == "container":
            self.addstr_safe(1, len(label), "имя пакета и Enter (Esc — отмена)", self.attr(C_DIM))
        else:
            self.addstr_safe(1, len(label), "введите запрос и нажмите /", self.attr(C_DIM))

    def layout(self) -> Dict[str, int]:
        width = self.width
        height = self.height
        sidebar_width = 22 if width >= 84 else 18
        body_top = 2
        body_bottom = height - 3
        available = body_bottom - body_top + 1
        detail_height = 8 if available >= 20 else 5
        if self.show_log or (self.task and self.task.running):
            detail_height = max(6, detail_height)
        list_bottom = body_bottom - detail_height
        return {
            "sidebar_width": sidebar_width,
            "body_top": body_top,
            "body_bottom": body_bottom,
            "list_top": body_top,
            "list_bottom": list_bottom,
            "detail_top": list_bottom + 1,
            "detail_bottom": body_bottom,
        }

    def draw_body(self) -> None:
        place = self.layout()
        self.draw_sidebar(place)
        self.draw_list(place)
        self.draw_detail(place)

    def draw_sidebar(self, place: Dict[str, int]) -> None:
        top = place["body_top"]
        bottom = place["body_bottom"]
        width = place["sidebar_width"]
        height = bottom - top + 1

        self.addstr_safe(top, 0, "+" + "-" * (width - 2) + "+", self.attr(C_BORDER))
        for row in range(top + 1, bottom):
            self.addstr_safe(row, 0, "|", self.attr(C_BORDER))
        self.addstr_safe(bottom, 0, "+" + "-" * (width - 2) + "+", self.attr(C_BORDER))

        rows = height - 2
        if rows <= 0:
            return
        if self.side_top > max(0, len(self.sidebar) - rows):
            self.side_top = max(0, len(self.sidebar) - rows)
        if self.side_index < self.side_top:
            self.side_index = self.side_top
        if self.side_index >= self.side_top + rows:
            self.side_index = self.side_top + rows - 1

        for offset in range(rows):
            index = self.side_top + offset
            if index >= len(self.sidebar):
                break
            entry = self.sidebar[index]
            text = " %s " % elide(entry.label, width - 4)
            if entry.kind == "separator":
                attribute = self.attr(C_DIM)
            elif index == self.side_index:
                if self.focus == "sidebar":
                    attribute = self.attr(C_SIDEBAR_SEL, curses.A_BOLD)
                else:
                    attribute = self.attr(C_SIDEBAR, curses.A_BOLD)
            else:
                attribute = self.attr(C_SIDEBAR)
            self.addstr_safe(top + 1 + offset, 1, pad(text, width - 2), attribute)

    def draw_list(self, place: Dict[str, int]) -> None:
        top = place["list_top"]
        bottom = place["list_bottom"]
        left = place["sidebar_width"]
        width = self.width - left - 1
        rows = bottom - top + 1
        if rows < 4:
            return

        self.addstr_safe(top, left, "+" + "-" * (width - 2) + "+", self.attr(C_BORDER))
        for row in range(top + 1, bottom):
            self.addstr_safe(row, left, "|", self.attr(C_BORDER))
        self.addstr_safe(bottom, left, "+" + "-" * (width - 2) + "+", self.attr(C_BORDER))

        apps = self.visible_apps()
        self.addstr_safe(top + 1, left + 1, pad(self.list_header(width), width - 2),
                         self.attr(C_DIM, curses.A_BOLD))
        self.addstr_safe(top + 2, left + 1, "-" * (width - 2), self.attr(C_BORDER))

        list_rows = rows - 4
        if list_rows <= 0:
            return
        if self.selected < self.list_top:
            self.list_top = self.selected
        if self.selected >= self.list_top + list_rows:
            self.list_top = self.selected - list_rows + 1
        if self.list_top < 0:
            self.list_top = 0

        if not apps:
            self.addstr_safe(top + 3, left + 2, "Ничего не найдено", self.attr(C_DIM))
            return

        for offset in range(list_rows):
            index = self.list_top + offset
            if index >= len(apps):
                break
            app = apps[index]
            text = self.list_row(app, index + 1, width - 2)
            if index == self.selected:
                attribute = self.attr(C_SELECTED, curses.A_BOLD)
            elif app.installed:
                attribute = self.attr(C_OK)
            else:
                attribute = self.attr(0)
            self.addstr_safe(top + 3 + offset, left + 1, pad(text, width - 2), attribute)

    @staticmethod
    def columns(width: int) -> Dict[str, int]:
        number = 4
        source = 9
        size = 9
        state = 12
        developer = 18
        gaps = 5
        name = max(10, width - number - developer - source - size - state - gaps)
        return {"number": number, "name": name, "developer": developer,
                "source": source, "size": size, "state": state}

    def list_header(self, width: int) -> str:
        cols = self.columns(width)
        parts = [
            pad("№", cols["number"]),
            pad("Название", cols["name"]),
            pad("Разработчик", cols["developer"]),
            pad("Источник", cols["source"]),
            pad("Размер", cols["size"]),
            pad("Состояние", cols["state"]),
        ]
        return " ".join(parts)[:width]

    def list_row(self, app: App, number: int, width: int) -> str:
        cols = self.columns(width)
        parts = [
            pad(str(number), cols["number"]),
            pad(elide(app.name, cols["name"] - 1), cols["name"]),
            pad(elide(app.developer, cols["developer"] - 1), cols["developer"]),
            pad(elide(app.source_label, cols["source"] - 1), cols["source"]),
            pad(app.size_label, cols["size"]),
            pad(app.state_label, cols["state"]),
        ]
        return " ".join(parts)[:width]

    def draw_detail(self, place: Dict[str, int]) -> None:
        top = place["detail_top"]
        bottom = place["detail_bottom"]
        left = place["sidebar_width"]
        width = self.width - left - 1
        if bottom - top + 1 < 3:
            return

        self.addstr_safe(top, left, "+" + "-" * (width - 2) + "+", self.attr(C_BORDER))
        for row in range(top + 1, bottom):
            self.addstr_safe(row, left, "|", self.attr(C_BORDER))
        self.addstr_safe(bottom, left, "+" + "-" * (width - 2) + "+", self.attr(C_BORDER))

        inner = width - 4
        if self.show_log or (self.task and self.task.running):
            self.draw_log(top, bottom, left, inner)
            return

        app = self.current_app()
        if app is None:
            self.addstr_safe(top + 1, left + 2, "Выберите приложение", self.attr(C_DIM))
            return

        lines: List[Tuple[str, int]] = [("Имя: %s" % app.name, curses.A_BOLD)]
        meta = "Источник: %s   Категория: %s" % (app.source_label, app.category_label)
        if app.version:
            meta += "   Версия: %s" % app.version
        if app.size:
            meta += "   Размер: %s" % app.size_label
        meta += "   Состояние: %s" % app.state_label
        lines.append((meta, 0))
        if app.developer:
            lines.append(("Разработчик: %s" % app.developer, 0))
        if app.description:
            wrapped = wrap_paragraphs_block(app.description, inner)
            for position, part in enumerate(wrapped[:3]):
                prefix = "Описание: " if position == 0 else "          "
                lines.append((prefix + part, 0))
        if app.url:
            lines.append(("URL: %s" % elide(app.url, inner), 0))
        if app.packages:
            lines.append(("Пакеты: %s" % elide(", ".join(app.packages), inner), 0))

        available = bottom - top - 1
        for offset, (text, attribute) in enumerate(lines[:available]):
            color = 0 if attribute else C_DIM
            self.addstr_safe(top + 1 + offset, left + 2, elide(text, inner), self.attr(color, attribute))

    def draw_log(self, top: int, bottom: int, left: int, inner: int) -> None:
        title = "Журнал операций"
        if self.task and self.task.running:
            title = "Журнал операций: %s" % self.task.title
        self.addstr_safe(top + 1, left + 2, elide(title, inner), self.attr(C_ACCENT, curses.A_BOLD))
        available = bottom - top - 2
        if available <= 0:
            return
        lines = list(self.log_lines)[-available:]
        for offset, line in enumerate(lines):
            self.addstr_safe(top + 2 + offset, left + 2, elide(line, inner), self.attr(C_DIM))

    def draw_status(self) -> None:
        row = self.height - 2
        hints = "Enter меню | i уст. | r удал. | C контейнеры | D драйверы | T диагностика | / поиск | ? справка | q выход"
        self.addstr_safe(row, 0, " " * self.width, self.attr(C_STATUS))
        self.addstr_safe(row, 0, pad(hints, self.width), self.attr(C_STATUS))
        if self.task and self.task.running:
            text = " %s %s" % (self.spinner(), self.task.title)
            if self.width - len(text) > 10:
                self.addstr_safe(row, self.width - len(text) - 1, text, self.attr(C_STATUS, curses.A_BOLD))

    def draw_message(self) -> None:
        row = self.height - 1
        text = self.message
        if not text:
            return
        color = {"ok": C_OK, "warn": C_WARN, "err": C_ERR}.get(self.message_kind, C_ACCENT)
        self.addstr_safe(row, 0, pad(elide(text, self.width), self.width), self.attr(color))

    def spinner(self) -> str:
        now = time.time()
        if now - self.last_spin > 0.12:
            self.spinner_index = (self.spinner_index + 1) % 4
            self.last_spin = now
        return "|/-\\"[self.spinner_index]

    # ------------------------------------------------------------------
    # Диалоги
    # ------------------------------------------------------------------

    def open_dialog(self, kind: str, title: str, options: Sequence[str] = (), text: str = "",
                    tag: str = "") -> None:
        self.dialog = {
            "kind": kind,
            "title": title,
            "options": list(options),
            "index": 0,
            "text": text,
            "scroll": 0,
            "tag": tag,
        }

    def close_dialog(self) -> None:
        self.dialog = None

    def draw_dialog(self) -> None:
        dialog = self.dialog
        if not dialog:
            return
        options = dialog["options"]
        title = dialog["title"]
        text = dialog["text"]
        kind = dialog["kind"]

        width = min(self.width - 4, max(46, len(title) + 10))
        inner = width - 6
        text_lines = wrap_paragraphs(text, inner) if text else []

        if kind == "info":
            max_body = max(4, self.height - 8)
            visible = text_lines[dialog["scroll"]: dialog["scroll"] + max_body]
            height = len(visible) + 4
        else:
            height = 2 + len(options) + (len(text_lines) + 1 if text_lines else 0) + 1

        top = max(0, (self.height - height) // 2)
        left = max(0, (self.width - width) // 2)

        for row in range(top, top + height):
            self.addstr_safe(row, left, " " * width, self.attr(0))
        self.addstr_safe(top, left, "+" + "-" * (width - 2) + "+", self.attr(C_ACCENT, curses.A_BOLD))
        for row in range(top + 1, top + height - 1):
            self.addstr_safe(row, left, "|", self.attr(C_ACCENT))
            self.addstr_safe(row, left + width - 1, "|", self.attr(C_ACCENT))
        self.addstr_safe(top + height - 1, left, "+" + "-" * (width - 2) + "+", self.attr(C_ACCENT, curses.A_BOLD))
        self.addstr_safe(top, left + 2, " %s " % elide(title, width - 6), self.attr(C_ACCENT, curses.A_BOLD))

        row = top + 1
        if kind == "info":
            for line in visible:
                self.addstr_safe(row, left + 3, elide(line, inner), self.attr(0))
                row += 1
            if len(text_lines) > len(visible):
                hint = "строки %d-%d из %d (Up/Down)" % (
                    dialog["scroll"] + 1, dialog["scroll"] + len(visible), len(text_lines))
                self.addstr_safe(row, left + 3, elide(hint, inner), self.attr(C_DIM))
            else:
                self.addstr_safe(row, left + 3, "Esc — закрыть", self.attr(C_DIM))
            return

        if text_lines:
            for line in text_lines:
                self.addstr_safe(row, left + 3, elide(line, inner), self.attr(0))
                row += 1
            row += 1

        for index, option in enumerate(options):
            marker = "> " if index == dialog["index"] else "  "
            attribute = self.attr(C_SELECTED, curses.A_BOLD) if index == dialog["index"] else self.attr(0)
            self.addstr_safe(row, left + 3, elide(marker + option, inner), attribute)
            row += 1

    # ------------------------------------------------------------------
    # Обработка клавиш
    # ------------------------------------------------------------------

    def handle_key(self, key: int) -> None:
        if self.dialog:
            self.handle_dialog_key(key)
            return
        if self.focus == "search":
            self.handle_search_key(key)
            return
        self.handle_normal_key(key)

    def handle_dialog_key(self, key: int) -> None:
        dialog = self.dialog
        kind = dialog["kind"]
        options = dialog["options"]

        if kind == "info":
            total = len(wrap_paragraphs(dialog["text"], min(self.width - 4, max(46, len(dialog["title"]) + 10)) - 6))
            if key in (curses.KEY_DOWN, ord("j")):
                dialog["scroll"] = min(max(0, total - 1), dialog["scroll"] + 1)
                return
            if key in (curses.KEY_UP, ord("k")):
                dialog["scroll"] = max(0, dialog["scroll"] - 1)
                return
            if key in (27, 10, 13, curses.KEY_ENTER):
                self.close_dialog()
            return

        if key in (curses.KEY_UP, ord("k")) and options:
            dialog["index"] = (dialog["index"] - 1) % len(options)
            return
        if key in (curses.KEY_DOWN, ord("j")) and options:
            dialog["index"] = (dialog["index"] + 1) % len(options)
            return
        if key in (10, 13, curses.KEY_ENTER):
            chosen = dialog["index"] if options else -1
            title = dialog["title"]
            kind = dialog["kind"]
            tag = dialog.get("tag", "")
            self.close_dialog()
            self.dialog_result = {"kind": kind, "index": chosen, "title": title, "tag": tag}
            self.handle_choice(kind, chosen, title, tag)
            return
        if key == 27:
            self.close_dialog()
            return

    def handle_choice(self, kind: str, index: int, title: str, tag: str = "") -> None:
        if tag == "actions":
            self.run_action(index)
            return
        if tag in ("containers", "container-actions"):
            self.run_container_choice(index)
            return
        if tag == "maintenance":
            self.run_maintenance_choice(index)
            return
        if tag == "container-install":
            self.start_container_input(index)
            return
        if tag == "sort":
            modes = list(self.catalog.SORTS)
            if 0 <= index < len(modes):
                self.sort_mode = modes[index]
                self.refresh_view(reset=True)
                self.set_message("[OK] Сортировка: %s" % SORT_LABELS[index])
            return

    def handle_search_key(self, key: int) -> None:
        if key in (10, 13, curses.KEY_ENTER):
            value = self.search_input
            mode = self.search_mode
            self.focus = "list"
            self.search_mode = "filter"
            self.search_input = ""
            self.search_cursor = 0
            if mode == "file":
                if value.strip():
                    self.install_file(value.strip())
                return
            if mode == "container":
                if value.strip():
                    task = self.actions.install_in_container(self.container_kind, value.strip())
                    if self.start_task(task, task.title):
                        self.container_task_kind = self.container_kind
                return
            self.apply_search(value)
            return
        if key == 27:
            self.focus = "list"
            self.search_mode = "filter"
            self.search_input = self.query
            self.search_cursor = len(self.search_input)
            return
        if key in (curses.KEY_BACKSPACE, 127, 8):
            if self.search_cursor > 0:
                self.search_input = self.search_input[: self.search_cursor - 1] + self.search_input[self.search_cursor:]
                self.search_cursor -= 1
            return
        if key == curses.KEY_DC:
            self.search_input = self.search_input[: self.search_cursor] + self.search_input[self.search_cursor + 1:]
            return
        if key == curses.KEY_LEFT:
            self.search_cursor = max(0, self.search_cursor - 1)
            return
        if key == curses.KEY_RIGHT:
            self.search_cursor = min(len(self.search_input), self.search_cursor + 1)
            return
        # Спецклавиши curses (KEY_MIN..KEY_MAX) не текст; всё остальное,
        # включая кириллицу (коды > 511), — печатный символ.
        if key >= 32 and key != 127 and not (curses.KEY_MIN <= key <= curses.KEY_MAX):
            self.search_input = self.search_input[: self.search_cursor] + chr(key) + self.search_input[self.search_cursor:]
            self.search_cursor += 1

    def handle_normal_key(self, key: int) -> None:
        count = len(self.visible_apps())
        sidebar = self.focus == "sidebar"

        if key in (curses.KEY_UP, ord("k")):
            if sidebar:
                self.move_sidebar(-1)
            else:
                self.move_selection(-1)
            return
        if key in (curses.KEY_DOWN, ord("j")):
            if sidebar:
                self.move_sidebar(1)
            else:
                self.move_selection(1)
            return
        if key == curses.KEY_PPAGE:
            if sidebar:
                self.move_sidebar(-10)
            else:
                self.move_selection(-10)
            return
        if key == curses.KEY_NPAGE:
            if sidebar:
                self.move_sidebar(10)
            else:
                self.move_selection(10)
            return
        if key == curses.KEY_HOME:
            if sidebar:
                self.side_index = 0
            else:
                self.selected = 0
                self.list_top = 0
            return
        if key == curses.KEY_END:
            if sidebar:
                self.side_index = max(0, len(self.sidebar) - 1)
            else:
                self.selected = max(0, count - 1)
            return
        if key == 9:
            self.focus = "sidebar" if self.focus == "list" else "list"
            return
        if key == curses.KEY_LEFT and self.focus == "list":
            self.focus = "sidebar"
            return
        if key == curses.KEY_RIGHT and self.focus == "sidebar":
            self.focus = "list"
            return
        if key in (10, 13, curses.KEY_ENTER):
            self.activate()
            return
        if key == ord("i"):
            self.start_install()
            return
        if key == ord("r"):
            self.start_remove()
            return
        if key == ord("d"):
            self.start_download()
            return
        if key == ord("/"):
            self.focus = "search"
            self.search_mode = "filter"
            self.search_input = self.query
            self.search_cursor = len(self.search_input)
            return
        if key == ord("I"):
            self.focus = "search"
            self.search_mode = "file"
            self.search_input = ""
            self.search_cursor = 0
            return
        if key == ord("s"):
            self.open_dialog("choose", "Сортировка", SORT_LABELS, tag="sort")
            return
        if key == ord("f"):
            self.only_installed = not self.only_installed
            self.rebuild_sidebar()
            self.refresh_view(reset=True)
            if self.only_installed:
                self.set_message("[i] Показан список установленных приложений")
            else:
                self.set_message("[i] Показан полный каталог")
            return
        if key == ord("u"):
            self.start_task(self.actions.update_repo(), "Обновление списка пакетов")
            return
        if key == ord("U"):
            self.start_update()
            return
        if key == ord("c"):
            self.start_task(self.actions.cleanup_cache(), "Очистка кэша")
            return
        if key == ord("C"):
            self.open_containers()
            return
        if key == ord("N"):
            self.open_install_container()
            return
        if key == ord("D"):
            self.open_dialog("info", "Драйверы", [], self.actions.drivers_text())
            return
        if key == ord("T"):
            self.open_dialog("info", "Диагностика", [], self.actions.doctor_text())
            return
        if key == ord("M"):
            self.open_maintenance()
            return
        if key == ord("R"):
            self.set_message("[..] Чтение каталога…")
            self.update_apps = None
            if self.loader is not None:
                self.loader.reload()
            elif self.index is not None:
                self.index.refresh()
                for app in self.catalog.apps:
                    app.installed = self.index.is_installed(app)
            self.refresh_view(reset=True)
            self.rebuild_sidebar()
            self.set_message("[OK] Каталог перечитан: %d приложений" % len(self.catalog))
            return
        if key == ord("l"):
            self.show_log = not self.show_log
            return
        if key == ord("?"):
            self.open_dialog("info", "Справка", [], self.help_text())
            return
        if key == ord("q"):
            self.running = False

    def move_sidebar(self, delta: int) -> None:
        """Перемещает курсор по списку категорий."""
        if not self.sidebar:
            return
        self.side_index = max(0, min(len(self.sidebar) - 1, self.side_index + delta))

    def move_selection(self, delta: int) -> None:
        apps = self.visible_apps()
        if not apps:
            return
        self.selected = max(0, min(len(apps) - 1, self.selected + delta))

    def activate(self) -> None:
        if self.focus == "sidebar":
            self.apply_sidebar_choice(self.side_index)
            return
        app = self.current_app()
        if app is None:
            return
        options = []
        if app.source.endswith("-update"):
            options = ["Обновить", "Показать подробности", "Отмена"]
            self.open_dialog("choose", "Обновление", options, tag="actions")
            return
        if app.installed:
            options.append("Удалить")
        else:
            options.append("Установить")
        if app.source == SOURCE_SPI:
            options.append("Скачать .deb без установки")
        options.append("Показать подробности")
        options.append("Отмена")
        self.open_dialog("choose", "Действия", options, tag="actions")

    def apply_sidebar_choice(self, index: int) -> None:
        if not 0 <= index < len(self.sidebar):
            return
        entry = self.sidebar[index]
        if entry.kind == "separator":
            return
        if entry.kind == "all":
            self.source = "all"
            self.category = CATEGORY_ALL
            self.only_installed = False
        elif entry.kind == "installed":
            self.only_installed = True
            self.category = CATEGORY_ALL
        elif entry.kind == "updates":
            self.source = "updates"
            self.category = CATEGORY_ALL
            self.only_installed = False
            self.ensure_updates()
        elif entry.kind == "source":
            self.source = entry.value
            self.category = CATEGORY_ALL
            self.only_installed = False
            if entry.value in (SOURCE_YUM, SOURCE_AUR):
                self.ensure_container_apps(entry.value)
        elif entry.kind == "category":
            self.category = entry.value
        self.focus = "list"
        self.rebuild_sidebar()
        self.refresh_view(reset=True)

    def apply_search(self, value: str) -> None:
        self.query = value.strip()
        self.refresh_view(reset=True)
        if self.query:
            self.set_message("[?] Найдено по запросу '%s': %d" % (self.query, len(self.visible_apps())))
        else:
            self.set_message("[i] Поиск сброшен")

    # ------------------------------------------------------------------
    # Диалоги контейнеров и обслуживания
    # ------------------------------------------------------------------

    def open_containers(self) -> None:
        """Список контейнеров Fedora и Arch."""
        options = []
        self.pending_actions = []
        for kind, name, label in (("yum", "spi-yum", "Fedora"), ("aur", "spi-arch", "Arch")):
            state = "работает" if self.container_available(kind) else "не создан"
            options.append("%s (%s): %s" % (label, name, state))
            self.pending_actions.append(("select", kind))
        options.append("Закрыть")
        self.pending_actions.append(("close", None))
        self.open_dialog(
            "choose",
            "Контейнеры",
            options,
            "Контейнеры distrobox дают пакеты Fedora (dnf) и Arch (AUR).",
            tag="containers",
        )

    def open_container_menu(self, kind: str) -> None:
        """Действия с одним контейнером."""
        label = self.actions.container_label(kind)
        name = "spi-yum" if kind == "yum" else "spi-arch"
        if self.container_available(kind):
            options = [
                "Обновить пакеты",
                "Показать установленные пакеты",
                "Перечитать каталог",
                "Удалить контейнер",
                "Назад",
            ]
            self.pending_actions = [
                ("update", kind),
                ("list", kind),
                ("reload", kind),
                ("remove", kind),
                ("back", None),
            ]
            text = "Контейнер %s (%s) работает." % (label, name)
        else:
            options = ["Создать контейнер", "Назад"]
            self.pending_actions = [("create", kind), ("back", None)]
            text = "Контейнер %s (%s) ещё не создан." % (label, name)
        self.open_dialog("choose", "Контейнер %s" % label, options, text, tag="container-actions")

    def run_container_choice(self, index: int) -> None:
        if not 0 <= index < len(self.pending_actions):
            return
        action, kind = self.pending_actions[index]
        if action == "select" and kind:
            self.open_container_menu(kind)
        elif action == "back":
            self.open_containers()
        elif action == "create" and kind:
            self.start_container_task(self.actions.container_create(kind), kind)
        elif action == "remove" and kind:
            self.start_container_task(self.actions.container_remove(kind), kind)
        elif action == "update" and kind:
            self.start_container_task(self.actions.container_update(kind), kind)
        elif action == "list" and kind:
            self.open_dialog(
                "info",
                "Пакеты %s" % self.actions.container_label(kind),
                [],
                self.actions.container_packages(kind),
            )
        elif action == "reload" and kind:
            self.refresh_containers(kind)
            self.set_message("[..] Чтение пакетов %s…" % self.actions.container_label(kind))

    def start_container_task(self, task: Task, kind: str) -> None:
        self.container_task_kind = kind
        if not self.start_task(task, task.title):
            self.container_task_kind = None

    def open_install_container(self) -> None:
        self.pending_actions = [("yum", None), ("aur", None), ("close", None)]
        self.open_dialog(
            "choose",
            "Установить в контейнер",
            ["Fedora (dnf)", "Arch (AUR)", "Отмена"],
            "Имя пакета вводится в строке сверху.",
            tag="container-install",
        )

    def start_container_input(self, index: int) -> None:
        if index not in (0, 1):
            return
        self.container_kind = "yum" if index == 0 else "aur"
        if not self.container_available(self.container_kind):
            self.set_message(
                "[i] Контейнер %s не создан — C: управление контейнерами"
                % self.actions.container_label(self.container_kind)
            )
            return
        self.focus = "search"
        self.search_mode = "container"
        self.search_input = ""
        self.search_cursor = 0

    def open_maintenance(self) -> None:
        from .actions import download_dir

        self.pending_actions = [("files", None), ("cleanup", None), ("close", None)]
        self.open_dialog(
            "choose",
            "Обслуживание",
            ["Загруженные файлы", "Очистить кэш загрузок", "Закрыть"],
            "Кэш: %s" % download_dir(),
            tag="maintenance",
        )

    def run_maintenance_choice(self, index: int) -> None:
        if not 0 <= index < len(self.pending_actions):
            return
        action, _ = self.pending_actions[index]
        if action == "files":
            files = self.actions.downloaded_files()
            if not files:
                text = "Загруженных пакетов нет"
            else:
                text = "\n".join(
                    "%s  %s" % (human_size(size), os.path.basename(path))
                    for path, size in files
                )
            self.open_dialog("info", "Загруженные файлы", [], text)
        elif action == "cleanup":
            self.start_task(self.actions.cleanup_cache(), "Очистка кэша")

    # ------------------------------------------------------------------
    # Операции
    # ------------------------------------------------------------------

    def run_action(self, index: int) -> None:
        app = self.current_app()
        if app is None:
            return
        if app.source.endswith("-update"):
            if index == 0:
                self.start_update(app)
            elif index == 1:
                self.show_details(app)
            return
        if index == 0:
            if app.installed:
                self.start_remove()
            else:
                self.start_install()
            return
        if index == 1 and app.source == SOURCE_SPI:
            self.start_download()
            return
        if index in (1, 2):
            self.show_details(app)

    def help_text(self) -> str:
        """Текст справки по клавишам."""
        lines = ["Управление:", ""]
        for key, description in HELP_LINES:
            lines.append("  %-18s %s" % (key, description))
        lines.append("")
        lines.append("Магазин SPI показывает приложения из репозитория SPI, APT,")
        lines.append("Flatpak, наборов драйверов, контейнеров Fedora и Arch и /opt.")
        lines.append("C — создать, обновить или удалить контейнер; N — установить")
        lines.append("пакет в контейнер по имени; D — драйверы; T — диагностика.")
        return "\n".join(lines)

    def show_details(self, app: App) -> None:
        lines = [
            "Имя: %s" % app.name,
            "Разработчик: %s" % (app.developer or "-"),
            "Источник: %s" % app.source_label,
            "Категория: %s" % app.category,
            "Состояние: %s" % app.state_label,
        ]
        if app.version:
            lines.append("Версия: %s" % app.version)
        if app.size:
            lines.append("Размер: %s" % app.size_label)
        if app.description:
            lines.append("")
            lines.append(app.description)
        if app.extra:
            lines.append("")
            lines.append(app.extra)
        if app.url:
            lines.append("")
            lines.append("URL: %s" % app.url)
        if app.packages:
            lines.append("")
            lines.append("Пакеты: %s" % ", ".join(app.packages))
        self.open_dialog("info", "Подробности", [], "\n".join(lines))

    def start_install(self) -> None:
        app = self.current_app()
        if app is None:
            return
        if app.installed:
            self.set_message("[i] %s уже установлен" % app.name)
            return
        if self.start_task(self.actions.install(app), "Установка %s" % app.name):
            self.task_app = app

    def start_remove(self) -> None:
        app = self.current_app()
        if app is None:
            return
        if not app.installed:
            self.set_message("[i] %s не установлен" % app.name)
            return
        packages = None
        if self.index is not None:
            packages = self.index.candidates_for(app)
        if app.source == SOURCE_SPI and not packages:
            self.set_message(
                "[!] Не удалось определить deb-пакет для %s — удалите вручную" % app.name,
                "err",
            )
            return
        if self.start_task(self.actions.remove(app, packages), "Удаление %s" % app.name):
            self.task_app = app

    def ensure_updates(self, force: bool = False) -> None:
        """Запускает фоновую проверку обновлений один раз."""
        if self.updates_loading:
            return
        if self.update_apps is not None and not force:
            return
        self.updates_loading = True
        self.updates_ready = False
        self.rebuild_sidebar()
        threading.Thread(target=self._load_updates, name="spi-updates", daemon=True).start()

    def _load_updates(self) -> None:
        try:
            from .gui.catalogue import list_updates

            apps = list_updates()
        except Exception:  # noqa: BLE001 — проверка не должна ронять магазин
            apps = []
        self.update_apps = apps
        self.updates_loading = False
        self.updates_ready = True

    def start_update(self, app: Optional[App] = None) -> None:
        """Обновляет один пакет или всё сразу (U)."""
        if app is None:
            self.start_task(self.actions.update_system(), "Обновление системы")
        else:
            self.start_task(self.actions.update_app(app), "Обновление %s" % app.name)

    def install_file(self, path: str) -> None:
        """Установка локального .deb/.rpm/архива без выхода из TUI."""
        task = self.actions.install_local(path)
        if self.start_task(task, task.title):
            self.task_app = None

    def start_download(self) -> None:
        app = self.current_app()
        if app is None:
            return
        if app.source != SOURCE_SPI:
            self.set_message("[i] Загрузка доступна только для пакетов SPI")
            return
        if self.start_task(self.actions.download(app), "Загрузка %s" % app.name):
            self.task_app = app

    def start_task(self, task: Task, title: str) -> bool:
        if self.task and self.task.running:
            self.set_message("[!] Дождитесь окончания текущей операции", "warn")
            return False
        self.task = task
        self.task_lines = []
        self.log_lines.append("[..] %s" % title)
        return True

    def pump_task(self) -> None:
        if not self.task:
            return
        lines = self.task.poll()
        if lines:
            self.task_lines.extend(lines)
            for line in lines:
                self.log_lines.append(line)
            self.draw()
        if self.task.finished:
            code = self.task.returncode if self.task.returncode is not None else 1
            if code == 0:
                self.set_message("[OK] Операция завершена успешно", "ok")
            else:
                self.set_message("[!] Операция завершилась с ошибкой (код %d)" % code, "err")
            self.after_task(code, self.task, self.task_app)
            self.task = None
            self.task_app = None

    def after_task(self, code: int, task: Optional[Task] = None, app: Optional[App] = None) -> None:
        """Обновляет состояние установленных пакетов после операции."""
        if code == 0 and app is not None:
            self.actions.after_task(task, app)
        if self.index is not None:
            self.index.refresh()
            for app in self.catalog.apps:
                app.installed = self.index.is_installed(app)
        if self.source == "updates":
            self.update_apps = None
            self.ensure_updates()
        kind = getattr(self, "container_task_kind", None)
        self.container_task_kind = None
        if code == 0 and kind:
            self.refresh_containers(kind)
        if code == 0:
            # Установка/удаление архива меняет список /opt.
            self.catalog.remove_source(SOURCE_ARCHIVE)
            self.archive_loaded = False
            self.load_archive_apps()
        self.refresh_view()
        self.rebuild_sidebar()

    # ------------------------------------------------------------------
    # Хост-интерфейс для StoreActions
    # ------------------------------------------------------------------

    def set_message(self, text: str, kind: str = "info") -> None:
        self.message = text
        self.message_kind = kind

    def confirm_root(self) -> bool:
        """Модальное подтверждение повышения прав."""
        self.open_dialog("confirm", "Требуются права root",
                         ["Да, продолжить", "Отмена"],
                         "Действие изменит систему и требует прав администратора.")
        self.dialog_result = None
        while self.dialog is not None:
            self.draw()
            self.pump_task()
            try:
                key = self.read_key()
            except curses.error:
                key = -1
            if key == -1:
                continue
            self.handle_dialog_key(key)
        result = self.dialog_result or {}
        return result.get("index") == 0

    def interactive_run(self, argv: Sequence[str], message: str) -> int:
        self.stdscr.erase()
        curses.endwin()
        try:
            sys.stdout.write("\n%s\n" % message)
            sys.stdout.flush()
            code = subprocess.call(list(argv))
        finally:
            try:
                self.stdscr.clear()
                curses.doupdate()
            except curses.error:
                pass
        return code

    def addstr_safe(self, row: int, column: int, text: str, attribute: int = 0) -> None:
        if not text:
            return
        try:
            available = self.width - column - 1
            if available <= 0:
                return
            self.stdscr.addnstr(row, column, text, available, attribute)
        except curses.error:
            pass

    def attr(self, pair: int, extra: int = 0) -> int:
        try:
            return curses.color_pair(pair) | extra
        except curses.error:
            return extra
