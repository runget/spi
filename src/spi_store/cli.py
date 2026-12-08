"""Точка входа SPI Store: разбор параметров, загрузка каталога, выбор режима.

Режимы:
  * графический (по умолчанию) — ``spi store``;
  * терминальный — ``spi store tui``;
  * неинтерактивные — ``spi store list|json|search|update``.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from typing import List, Optional

from . import PRODUCT, TAGLINE, version_label
from .actions import StoreActions
from .installed import InstalledIndex
from .model import App, Catalog, SOURCE_APT, SOURCE_DRIVERS, SOURCE_FLATPAK, SOURCE_SPI
from .sources import (
    load_apt_packages,
    load_drivers,
    load_flatpak_apps,
    load_spi_packages,
)
from .util import elide, format_table

DESCRIPTION = """\
%s %s — %s.

Единый каталог приложений из репозитория SPI, APT, Flatpak и наборов
драйверов с установкой и удалением прямо из терминала.
""" % (PRODUCT, version_label(), TAGLINE)

EPILOG = """\
Подкоманды:
  spi store                    графический режим (по умолчанию)
  spi store tui                терминальный режим
  spi store list               каталог таблицей
  spi store json               каталог в JSON
  spi store search <запрос>    поиск по каталогу
  spi store update             обновить список пакетов репозитория
  spi store updates            показать доступные обновления
  spi store upgrade            обновить APT, Flatpak и контейнеры (нужен root)

Примеры:
  spi store
  spi store tui --text
  spi store list --category games
  spi store search chrome
  spi store json --source spi
  spi store updates
"""

COMMANDS = ("gui", "tui", "list", "json", "search", "update", "updates", "upgrade")
ALIASES = {
    "text": "tui",
    "terminal": "tui",
    "catalog": "list",
    "gui": "gui",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spi store",
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--text", action="store_true",
                        help="терминальный режим (то же, что spi store tui)")
    parser.add_argument("--list", action="store_true",
                        help="вывести каталог и выйти")
    parser.add_argument("--json", action="store_true",
                        help="вывести каталог в формате JSON")
    parser.add_argument("--category", default="", help="фильтр по категории")
    parser.add_argument("--source", default="all",
                        choices=("all", "spi", "apt", "flatpak", "drivers",
                                 "yum", "aur", "archive"),
                        help="источник пакетов")
    parser.add_argument("--search", default="", help="поисковый запрос")
    parser.add_argument("--installed", action="store_true",
                        help="только установленные приложения")
    parser.add_argument("--sort", default="name",
                        choices=("name", "developer", "source", "size", "category"),
                        help="сортировка каталога")
    parser.add_argument("--update", action="store_true",
                        help="обновить список пакетов репозитория и выйти")
    parser.add_argument("--no-apt", action="store_true", help="не загружать каталог APT")
    parser.add_argument("--no-flatpak", action="store_true", help="не загружать каталог Flatpak")
    parser.add_argument("query", nargs="?", default="",
                        help="поисковый запрос (подкоманда search)")
    parser.add_argument("--version", action="version", version="%s %s" % (PRODUCT, version_label()))
    return parser


class CatalogueLoader:
    """Загружает каталог: быстрые источники сразу, тяжёлые — в фоне."""

    def __init__(self, options=None):
        self.options = options
        self.catalog = Catalog()
        self.index = InstalledIndex()
        self.done = False
        self._thread: Optional[threading.Thread] = None
        self._pending: List[App] = []
        self._lock = threading.Lock()
        self._slow_lock = threading.Lock()
        self._slow_started = False
        self._slow_done = threading.Event()

    # -- загрузка ---------------------------------------------------------

    def load_fast(self) -> None:
        self.catalog.extend(load_spi_packages())
        self.catalog.extend(load_drivers())
        # Приложения из /opt: чтение каталога дешёвое, грузим вместе с быстрыми.
        try:
            from .gui.catalogue import list_archive_apps

            self.catalog.extend(list_archive_apps())
        except Exception:  # noqa: BLE001 — /opt может быть пуст
            pass
        self.index.refresh()
        self.mark_installed()

    def load_slow(self) -> None:
        # Идемпотентно: и фоновый поток, и текстовый fallback могут позвать
        # загрузку; второй вызов не должен тянуть каталог APT/Flatpak снова.
        with self._slow_lock:
            if self._slow_started:
                return
            self._slow_started = True
        try:
            options = self.options
            if options is not None and getattr(options, "no_apt", False):
                apt_apps = []
            else:
                apt_apps = load_apt_packages()
            with self._lock:
                self._pending.extend(apt_apps)
            if options is not None and getattr(options, "no_flatpak", False):
                flatpak_apps = []
            else:
                flatpak_apps = load_flatpak_apps()
            with self._lock:
                self._pending.extend(flatpak_apps)
        finally:
            self.done = True
            self._slow_done.set()

    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.load_slow, name="spi-store-catalogue", daemon=True)
        self._thread.start()

    def load_all(self) -> None:
        thread = self._thread
        if thread is not None and thread.is_alive():
            # Не запускаем вторую загрузку: дожидаемся той, что уже идёт.
            self._slow_done.wait()
        else:
            self.load_slow()
        self.poll()

    # -- обновление состояния --------------------------------------------

    def mark_installed(self) -> None:
        for app in self.catalog.apps:
            app.installed = self.index.is_installed(app)

    def reload(self) -> None:
        """Перечитывает каталог по требованию (клавиша R в TUI)."""
        with self._slow_lock:
            self._slow_started = False
            self.done = False
            self._slow_done.clear()
        self.load_fast()
        self.load_slow()
        self.poll()

    def poll(self) -> bool:
        """Забирает результаты фоновой загрузки. True, если данные изменились."""
        with self._lock:
            pending = self._pending
            self._pending = []
        if not pending:
            return False
        self.catalog.extend(pending)
        self.mark_installed()
        return True


def load_requested_container(catalog: Catalog, source: str) -> None:
    """Догружает пакеты контейнера для `spi store list --source yum|aur`."""
    try:
        from .gui.catalogue import list_container_packages

        catalog.remove_source(source)
        catalog.extend(list_container_packages(source))
    except Exception as exc:  # noqa: BLE001 — контейнер может быть не создан
        sys.stderr.write("[i] Контейнер %s недоступен: %s\n" % (source, exc))


def print_catalog(catalog: Catalog, options) -> int:
    apps = catalog.filter(
        source=options.source,
        category=options.category or "all",
        query=options.search,
        only_installed=options.installed,
    )
    apps = catalog.sort(apps, options.sort)

    if options.json:
        payload = [app.as_dict() for app in apps]
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0

    rows = []
    for index, app in enumerate(apps, 1):
        rows.append([
            str(index),
            elide(app.name, 34),
            elide(app.developer, 26),
            app.source_label,
            app.size_label,
            app.state_label,
        ])
    if not rows:
        # Пустой результат — не ошибка: каталог мог не содержать совпадений.
        sys.stdout.write("Ничего не найдено\n")
        return 0
    header = ["№", "Название", "Разработчик", "Источник", "Размер", "Состояние"]
    for line in format_table(rows, header):
        sys.stdout.write(line + "\n")
    sys.stdout.write("\nПоказано: %d из %d\n" % (len(apps), len(catalog)))
    return 0


def run_update(actions: StoreActions) -> int:
    from .ui_text import TextUI

    ui = TextUI(Catalog(), actions)
    actions.host = ui
    task = actions.update_repo()
    code = task.wait()
    for line in task.output:
        sys.stdout.write(line + "\n")
    if code == 0:
        sys.stdout.write("[OK] Список пакетов обновлён.\n")
    else:
        sys.stderr.write("[!] Не удалось обновить список пакетов (код %d)\n" % code)
    return code


def run_updates() -> int:
    """Печатает доступные обновления APT, Flatpak и контейнеров."""
    from .gui.catalogue import list_updates

    apps = list_updates()
    if not apps:
        sys.stdout.write("Обновлений нет\n")
        return 0
    rows = [
        [str(index), elide(app.name, 40), app.source_label, app.version or "-"]
        for index, app in enumerate(apps, 1)
    ]
    for line in format_table(rows, ["№", "Пакет", "Источник", "Версия"]):
        sys.stdout.write(line + "\n")
    sys.stdout.write(
        "\nВсего обновлений: %d. Обновить всё: sudo spi update\n" % len(apps)
    )
    return 0


def run_upgrade() -> int:
    """Полное обновление системы через `spi update` (нужен root)."""
    if os.geteuid() != 0:
        sys.stderr.write("[!] Для обновления нужны права root: sudo spi update\n")
        return 2
    from .gui.commands import spi_binary

    return subprocess.call([spi_binary(), "update"])


def apply_options(ui, args) -> None:
    """Переносит параметры командной строки в состояние интерфейса."""
    if getattr(args, "source", "all") and args.source != "all":
        ui.source = args.source
    if getattr(args, "category", ""):
        ui.category = args.category
    if getattr(args, "search", ""):
        ui.query = args.search
    if getattr(args, "installed", False):
        ui.only_installed = True
    if hasattr(ui, "sort_mode"):
        ui.sort_mode = getattr(args, "sort", "name")
    if hasattr(ui, "invalidate"):
        ui.invalidate()


def split_command(argv: List[str]) -> tuple:
    """Отделяет подкоманду от параметров. Второе значение — задана ли она явно."""
    if argv and not argv[0].startswith("-"):
        head = argv[0].lower()
        if head in COMMANDS:
            return head, True, argv[1:]
        if head in ALIASES:
            return ALIASES[head], True, argv[1:]
    return "gui", False, argv


def interactive() -> bool:
    """Есть ли терминал, в котором можно показать полноэкранный режим."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, OSError):
        return False


def run_tui(loader, actions, args) -> int:
    """Полноэкранный режим, с откатом на текстовое меню."""
    from .ui_text import TextUI

    try:
        from .ui_curses import CursesUI
    except ImportError:
        CursesUI = None

    if CursesUI is None or args.text or not interactive():
        loader.load_all()
        ui = TextUI(loader.catalog, actions, args, loader.index)
        actions.host = ui
        apply_options(ui, args)
        return ui.run()

    ui = CursesUI(loader.catalog, actions, args, loader.index)
    actions.host = ui
    ui.loader = loader
    apply_options(ui, args)
    loader.start_background()
    code = ui.run()
    if code == CursesUI.FALLBACK:
        sys.stderr.write("[i] полноэкранный режим недоступен, используется текстовый режим\n")
        loader.load_all()
        ui = TextUI(loader.catalog, actions, args, loader.index)
        actions.host = ui
        apply_options(ui, args)
        return ui.run()
    return code


def main(argv: Optional[List[str]] = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    command, explicit, rest = split_command(raw)

    parser = build_parser()
    args = parser.parse_args(rest)

    if not explicit:
        # Старые флаги остаются рабочими: --text, --list, --json, --search, --update
        if args.text:
            command = "tui"
        elif args.json:
            command = "json"
        elif args.list:
            command = "list"
        elif args.update:
            command = "update"
        elif args.search:
            command = "list"

    if command == "search":
        args.search = args.query or args.search
        if not args.search:
            sys.stderr.write("[!] Укажите поисковый запрос: spi store search <запрос>\n")
            return 2
    elif command == "json":
        args.json = True
    elif command == "list":
        args.list = True

    loader = CatalogueLoader(args)
    loader.load_fast()
    actions = StoreActions(host=None, index=loader.index)
    actions.host = None

    if command == "update":
        loader.load_all()
        return run_update(actions)

    if command == "updates":
        return run_updates()

    if command == "upgrade":
        return run_upgrade()

    if command in ("list", "json", "search"):
        loader.load_all()
        # Пакеты контейнера не входят в общий каталог: dnf и pacman отвечают
        # долго. Загружаем их только когда источник запрошен явно.
        if getattr(args, "source", "all") in ("yum", "aur"):
            load_requested_container(loader.catalog, args.source)
        return print_catalog(loader.catalog, args)

    if command == "tui":
        return run_tui(loader, actions, args)

    # Графический режим
    try:
        from .gui.main import main as gui_main
    except Exception as exc:  # noqa: BLE001 — сломанный GTK не должен мешать TUI
        # GTK в Recommends: без него (или со сломанными typelib) магазин
        # должен работать, а не падать с трассировкой.
        if interactive():
            sys.stderr.write("[i] Графический режим недоступен (%s), открываю терминальный.\n" % exc)
            return run_tui(loader, actions, args)
        sys.stderr.write(
            "[!] Графический режим недоступен: %s\n"
            "    Установите python3-gi и gir1.2-gtk-3.0 либо используйте: spi store tui\n" % exc
        )
        return 1

    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        if interactive():
            sys.stderr.write("[i] Дисплей не найден, открываю терминальный режим.\n")
            return run_tui(loader, actions, args)
        sys.stderr.write(
            "[!] Графическому режиму нужен дисплей.\n"
            "    В терминале без графики используйте: spi store tui\n"
        )
        return 1

    return gui_main(loader, args)


if __name__ == "__main__":
    sys.exit(main())
