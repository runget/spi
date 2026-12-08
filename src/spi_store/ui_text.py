"""Запасной текстовый режим SPI Store.

Используется, когда полноэкранный режим недоступен: терминал не поддерживает
curses, запускается без интерактивного TTY или пользователь явно выбрал
``--text``. Функциональность совпадает с полноэкранным режимом: каталог,
поиск, подробности, установка, удаление, загрузка и обслуживание.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import List, Optional, Sequence

from . import PRODUCT, TAGLINE, VERSION, version_label
from .actions import StoreActions, Task
from .model import (
    App,
    Catalog,
    CATEGORY_ALL,
    SOURCE_ARCHIVE,
    SOURCE_AUR,
    SOURCE_SPI,
    SOURCE_YUM,
    category_label,
)
from .util import elide, format_table, human_size

WIDTH = 100


class TextUI:
    """Текстовый интерфейс магазина приложений."""

    def __init__(self, catalog: Catalog, actions: StoreActions, options=None, index=None):
        self.catalog = catalog
        self.actions = actions
        self.options = options
        self.index = index
        self.source = "all"
        self.category = CATEGORY_ALL
        self.query = ""
        self.only_installed = False
        self.message = ""
        self.running = True

    # ------------------------------------------------------------------
    # Управление выводом
    # ------------------------------------------------------------------

    def line(self, text: str = "") -> None:
        try:
            print(text)
        except (OSError, UnicodeEncodeError):
            print(text.encode("ascii", "replace").decode("ascii"))

    def rule(self, char: str = "-") -> None:
        self.line(char * WIDTH)

    def header(self) -> None:
        self.line("%s %s — %s" % (PRODUCT, version_label(), TAGLINE))
        stats = self.catalog.stats()
        self.line("Приложений: %d | SPI: %d | APT: %d | Flatpak: %d | Драйверы: %d | Установлено: %d" % (
            stats.get("total", 0),
            stats.get("spi", 0),
            stats.get("apt", 0),
            stats.get("flatpak", 0),
            stats.get("drivers", 0),
            stats.get("installed", 0),
        ))
        containers = (len(self.catalog.by_source(SOURCE_YUM)), len(self.catalog.by_source(SOURCE_AUR)))
        if any(containers):
            self.line("Контейнеры: Fedora %d | Arch %d" % containers)
        self.rule("=")

    def set_message(self, text: str, kind: str = "info") -> None:
        self.message = text
        self.line(text)

    # ------------------------------------------------------------------
    # Ввод
    # ------------------------------------------------------------------

    def ask(self, prompt: str) -> Optional[str]:
        try:
            answer = input(prompt)
        except (EOFError, KeyboardInterrupt):
            self.line("")
            return None
        return answer.strip()

    def ask_int(self, prompt: str, default: int = 0) -> Optional[int]:
        answer = self.ask(prompt)
        if answer is None:
            return None
        if not answer:
            return default
        try:
            return int(answer)
        except ValueError:
            return default

    def confirm(self, question: str) -> bool:
        answer = self.ask("%s [д/н]: " % question)
        if answer is None:
            return False
        return answer.lower() in ("y", "yes", "д", "да", "1", "true")

    # ------------------------------------------------------------------
    # Данные
    # ------------------------------------------------------------------

    def visible_apps(self) -> List[App]:
        apps = self.catalog.filter(
            source=self.source,
            category=self.category,
            query=self.query,
            only_installed=self.only_installed,
        )
        return self.catalog.sort(apps, "name")

    def source_label(self) -> str:
        labels = {"all": "все источники", "spi": "SPI-репозиторий", "apt": "APT",
                  "flatpak": "Flatpak", "drivers": "драйверы",
                  "yum": "Fedora (контейнер)", "aur": "Arch (контейнер)",
                  "archive": "архивы /opt"}
        return labels.get(self.source, self.source)

    # ------------------------------------------------------------------
    # Основной цикл
    # ------------------------------------------------------------------

    def run(self) -> int:
        while self.running:
            self.header()
            self.main_menu()
        return 0

    def main_menu(self) -> None:
        self.line("")
        self.line("Главное меню:")
        self.line("  1) Каталог приложений")
        self.line("  2) Поиск по каталогу")
        self.line("  3) Установленные приложения")
        self.line("  4) Обновления приложений и системы")
        self.line("  5) Установка: файл или другой дистрибутив")
        self.line("  6) Контейнеры Fedora и Arch")
        self.line("  7) Список пакетов и кэш")
        self.line("  8) Драйверы и диагностика")
        self.line("  9) Настройки")
        self.line(" 10) Справка")
        self.line("  0) Выход")
        choice = self.ask_int("Выберите пункт: ", 0)
        if choice is None:
            self.running = False
            return
        if choice == 1:
            self.catalog_menu()
        elif choice == 2:
            self.search_menu()
        elif choice == 3:
            self.only_installed = True
            self.catalog_menu()
            self.only_installed = False
        elif choice == 4:
            self.updates_menu()
        elif choice == 5:
            self.install_menu()
        elif choice == 6:
            self.containers_menu()
        elif choice == 7:
            self.maintenance_menu()
        elif choice == 8:
            self.diagnostics_menu()
        elif choice == 9:
            self.show_settings()
        elif choice == 10:
            self.show_help()
        elif choice == 0:
            self.running = False

    def updates_menu(self) -> None:
        """Доступные обновления APT, Flatpak и контейнеров."""
        self.line("")
        self.set_message("[..] Проверяю обновления…")
        try:
            from .gui.catalogue import list_updates

            apps = list_updates()
        except Exception as exc:  # noqa: BLE001 — проверка не должна ронять меню
            self.set_message("[!] Не удалось проверить обновления: %s" % exc, "err")
            return
        if not apps:
            self.set_message("[OK] Обновлений нет", "ok")
            return
        rows = [
            [str(index), elide(app.name, 40), app.source_label, app.version or "-"]
            for index, app in enumerate(apps, 1)
        ]
        for line in format_table(rows, ["№", "Пакет", "Источник", "Версия"]):
            self.line(line)
        self.line("")
        answer = self.ask("Номер пакета, a — обновить всё, 0 — назад: ")
        if answer is None or answer.strip() in ("", "0"):
            return
        if answer.strip().lower() in ("a", "all", "в", "все"):
            if self.confirm("Обновить всё: APT, Flatpak и контейнеры?"):
                self.run_task(self.actions.update_system(), "Обновление системы")
            return
        try:
            number = int(answer)
        except ValueError:
            self.set_message("[!] Введите номер пакета, a или 0")
            return
        if not 1 <= number <= len(apps):
            self.set_message("[!] Нет обновления с номером %d" % number)
            return
        app = apps[number - 1]
        if not self.confirm("Обновить %s?" % app.name):
            return
        self.run_task(self.actions.update_app(app), "Обновление %s" % app.name)

    def install_menu(self) -> None:
        """Локальный файл или пакет из другого дистрибутива."""
        while True:
            self.line("")
            self.line("Установка:")
            self.line("  1) Локальный .deb/.rpm/tar-архив")
            self.line("  2) Из Fedora (dnf, контейнер)")
            self.line("  3) Из Arch (AUR, контейнер)")
            self.line("  0) Назад")
            choice = self.ask_int("Выберите пункт: ", 0)
            if choice is None:
                return
            if choice == 1:
                self.install_file()
                return
            if choice in (2, 3):
                kind = "yum" if choice == 2 else "aur"
                label = "Fedora (dnf)" if choice == 2 else "Arch (AUR)"
                package = self.ask("Имя пакета для %s: " % label)
                if package is None or not package.strip():
                    return
                self.run_task(
                    self.actions.install_in_container(kind, package.strip()),
                    "Установка %s в %s" % (package.strip(), label),
                )
                return
            return

    # ------------------------------------------------------------------
    # Контейнеры Fedora и Arch
    # ------------------------------------------------------------------

    def load_container_source(self, kind: str, force: bool = False) -> None:
        """Догружает пакеты контейнера в каталог (dnf/pacman отвечают долго)."""
        label = self.actions.container_label(kind)
        try:
            from .gui.catalogue import (
                container_running,
                invalidate_container_cache,
                list_container_packages,
            )
        except Exception as exc:  # noqa: BLE001
            self.set_message("[!] Контейнеры недоступны: %s" % exc, "err")
            return
        name = "spi-yum" if kind == "yum" else "spi-arch"
        if not container_running(name):
            self.set_message(
                "[i] Контейнер %s не создан — пункт 6 главного меню" % label
            )
            return
        self.set_message("[..] Загружаю пакеты %s…" % label)
        if force:
            invalidate_container_cache(kind)
        apps = list_container_packages(kind)
        self.catalog.remove_source(kind)
        self.catalog.extend(apps)
        self.set_message("[OK] Пакетов %s: %d" % (label, len(apps)))

    def load_archive_source(self) -> None:
        from .gui.catalogue import list_archive_apps

        self.catalog.remove_source(SOURCE_ARCHIVE)
        self.catalog.extend(list_archive_apps())

    def choose_container(self, prompt: str = "Контейнер (1 — Fedora, 2 — Arch, 0 — назад): "):
        answer = self.ask(prompt)
        if answer is None:
            return None
        return {"1": "yum", "2": "aur"}.get(answer.strip())

    def containers_menu(self) -> None:
        while True:
            self.line("")
            self.line("Контейнеры Fedora и Arch:")
            self.line("  1) Состояние контейнеров")
            self.line("  2) Создать Fedora (spi-yum)")
            self.line("  3) Создать Arch (spi-arch)")
            self.line("  4) Обновить пакеты в контейнере")
            self.line("  5) Удалить контейнер")
            self.line("  6) Установить пакет в контейнер")
            self.line("  7) Удалить пакет из контейнера")
            self.line("  8) Показать установленные пакеты")
            self.line("  9) Перечитать каталог контейнера")
            self.line("  0) Назад")
            choice = self.ask_int("Выберите пункт: ", 0)
            if choice is None or choice == 0:
                return
            if choice == 1:
                self.line("")
                self.line(self.actions.container_status())
                continue
            if choice in (2, 3):
                kind = "yum" if choice == 2 else "aur"
                self.run_task(
                    self.actions.container_create(kind),
                    "Создание контейнера %s" % self.actions.container_label(kind),
                )
                continue
            kind = self.choose_container()
            if kind is None:
                continue
            if choice == 4:
                self.run_task(
                    self.actions.container_update(kind),
                    "Обновление контейнера %s" % self.actions.container_label(kind),
                )
            elif choice == 5:
                if self.confirm("Удалить контейнер %s?" % self.actions.container_label(kind)):
                    code = self.run_task(
                        self.actions.container_remove(kind),
                        "Удаление контейнера %s" % self.actions.container_label(kind),
                    )
                    if code == 0:
                        self.catalog.remove_source(kind)
            elif choice == 6:
                package = self.ask("Имя пакета для %s: " % self.actions.container_label(kind))
                if package and package.strip():
                    self.run_task(
                        self.actions.install_in_container(kind, package.strip()),
                        "Установка %s в %s" % (package.strip(), self.actions.container_label(kind)),
                    )
            elif choice == 7:
                package = self.ask("Имя пакета для удаления из %s: " % self.actions.container_label(kind))
                if package and package.strip() and self.confirm("Удалить %s?" % package.strip()):
                    self.run_task(
                        self.actions.remove_container_package(kind, package.strip()),
                        "Удаление %s из %s" % (package.strip(), self.actions.container_label(kind)),
                    )
            elif choice == 8:
                self.line("")
                self.line(self.actions.container_packages(kind))
            elif choice == 9:
                self.load_container_source(kind, force=True)

    def diagnostics_menu(self) -> None:
        while True:
            self.line("")
            self.line("Драйверы и диагностика:")
            self.line("  1) Список доступных драйверов")
            self.line("  2) Диагностика системы (doctor)")
            self.line("  3) Загруженные файлы")
            self.line("  4) Очистить кэш загрузок")
            self.line("  5) Версия")
            self.line("  0) Назад")
            choice = self.ask_int("Выберите пункт: ", 0)
            if choice is None or choice == 0:
                return
            if choice == 1:
                self.line("")
                self.line(self.actions.drivers_text())
            elif choice == 2:
                self.line("")
                self.line(self.actions.doctor_text())
            elif choice == 3:
                self.show_downloads()
            elif choice == 4:
                self.run_task(self.actions.cleanup_cache(), "Очистка кэша")
            elif choice == 5:
                self.line("")
                self.line("SPI %s — %s" % (VERSION, TAGLINE))

    def maintenance_menu(self) -> None:
        """Обновление списка пакетов, кэш и загруженные файлы."""
        while True:
            self.line("")
            self.line("Список пакетов и кэш:")
            self.line("  1) Обновить список пакетов репозитория")
            self.line("  2) Очистить кэш загрузок")
            self.line("  3) Показать загруженные файлы")
            self.line("  0) Назад")
            choice = self.ask_int("Выберите пункт: ", 0)
            if choice is None:
                return
            if choice == 1:
                self.run_task(self.actions.update_repo(), "Обновление списка пакетов")
                return
            if choice == 2:
                self.run_task(self.actions.cleanup_cache(), "Очистка кэша")
                return
            if choice == 3:
                self.show_downloads()
                return
            return

    def show_settings(self) -> None:
        """Адрес списка пакетов SPI."""
        current = self.actions.repo_url()
        self.line("")
        self.line("Настройки SPI Store")
        self.rule()
        self.line("Адрес списка пакетов: %s" % (current or "по умолчанию"))
        answer = self.ask("Новый адрес (Enter — оставить, - — сбросить): ")
        if answer is None or not answer.strip():
            return
        url = "" if answer.strip() == "-" else answer.strip()
        task = self.actions.set_repo_url(url)
        code = self.run_task(task, task.title)
        if code == 0:
            self.set_message("[OK] Адрес списка пакетов обновлён", "ok")

    def install_file(self) -> None:
        """Установка локального .deb, .rpm или архива с init.conf."""
        answer = self.ask("Путь к файлу (.deb, .rpm или tar-архив): ")
        if answer is None or not answer.strip():
            return
        task = self.actions.install_local(answer.strip())
        self.run_task(task, task.title)
        if task.returncode == 0:
            self.refresh_installed()

    def show_downloads(self) -> None:
        """Показывает содержимое кэша загрузок."""
        self.line("")
        files = self.actions.downloaded_files()
        if not files:
            self.set_message("[i] Загруженных пакетов нет")
            return
        rows = [
            [str(index), elide(os.path.basename(path), 70), human_size(size)]
            for index, (path, size) in enumerate(files, 1)
        ]
        for line in format_table(rows, ["№", "Файл", "Размер"]):
            self.line(line)
        self.line("")
        self.set_message("[i] Всего файлов: %d" % len(files))

    def search_menu(self) -> None:
        answer = self.ask("Поисковый запрос (Enter — сброс): ")
        if answer is None:
            return
        self.query = answer.strip()
        found = len(self.visible_apps())
        self.set_message("[?] Найдено по запросу '%s': %d" % (self.query, found))
        self.catalog_menu()

    def catalog_menu(self) -> None:
        while self.running:
            self.line("")
            self.line("Источник: %s | Категория: %s | Поиск: %s" % (
                self.source_label(),
                self.category if self.category != CATEGORY_ALL else "все",
                self.query or "-",
            ))
            self.show_source_menu()
            apps = self.visible_apps()
            if not apps:
                self.line("")
                self.set_message("[!] Ничего не найдено")
                return
            rows = []
            for index, app in enumerate(apps, 1):
                rows.append([
                    str(index),
                    elide(app.name, 32),
                    elide(app.developer, 24),
                    app.source_label,
                    app.size_label,
                    app.state_label,
                ])
            for line in format_table(rows, ["№", "Название", "Разработчик", "Источник", "Размер", "Состояние"]):
                self.line(line)
            answer = self.ask("Номер пакета (0 — назад, s — сменить источник, q — выход): ")
            if answer is None:
                self.running = False
                return
            if answer.lower() == "q":
                self.running = False
                return
            if answer.lower() == "s":
                self.choose_source()
                continue
            if not answer:
                return
            try:
                number = int(answer)
            except ValueError:
                self.set_message("[!] Введите номер пакета")
                continue
            if number == 0:
                return
            if not 1 <= number <= len(apps):
                self.set_message("[!] Нет пакета с номером %d" % number)
                continue
            self.app_menu(apps[number - 1])

    def show_source_menu(self) -> None:
        counts = self.catalog.stats()
        self.line("  Источники: 1) все (%d)  2) SPI (%d)  3) APT (%d)  4) Flatpak (%d)  5) драйверы (%d)" % (
            counts.get("total", 0), counts.get("spi", 0), counts.get("apt", 0),
            counts.get("flatpak", 0), counts.get("drivers", 0),
        ))
        self.line("             6) Fedora (%d)  7) Arch (%d)  8) архивы (%d)" % (
            len(self.catalog.by_source(SOURCE_YUM)),
            len(self.catalog.by_source(SOURCE_AUR)),
            len(self.catalog.by_source(SOURCE_ARCHIVE)),
        ))
        categories = self.catalog.categories(self.source, self.only_installed)
        if categories:
            self.line("  Категории: " + ", ".join(category_label(item) for item in categories[:24]))

    def choose_source(self) -> None:
        answer = self.ask("Источник (1-5): ")
        if answer is None:
            return
        mapping = {"1": "all", "2": "spi", "3": "apt", "4": "flatpak", "5": "drivers",
                   "6": "yum", "7": "aur", "8": "archive"}
        source = mapping.get(answer)
        if source is None:
            return
        if source in (SOURCE_YUM, SOURCE_AUR):
            self.load_container_source(source)
        elif source == SOURCE_ARCHIVE:
            self.load_archive_source()
        self.source = source
        self.category = CATEGORY_ALL

    def app_menu(self, app: App) -> None:
        self.show_details(app)
        while True:
            self.line("")
            self.line("Действия:")
            options = []
            if app.installed:
                options.append("1) Удалить")
            else:
                options.append("1) Установить")
            if app.source == SOURCE_SPI:
                options.append("2) Скачать .deb без установки")
            options.append("3) Подробности")
            options.append("0) Назад")
            for option in options:
                self.line("  %s" % option)
            choice = self.ask_int("Выберите действие: ", 0)
            if choice is None:
                return
            if choice == 1:
                if app.installed:
                    self.remove_app(app)
                else:
                    self.install_app(app)
                return
            if choice == 2 and app.source == SOURCE_SPI:
                self.download_app(app)
                return
            if choice == 3:
                self.show_details(app, full=True)
                continue
            return

    # ------------------------------------------------------------------
    # Подробности и операции
    # ------------------------------------------------------------------

    def show_details(self, app: App, full: bool = False) -> None:
        self.line("")
        self.rule()
        self.line("Имя:           %s" % app.name)
        self.line("Разработчик:   %s" % (app.developer or "-"))
        self.line("Источник:      %s" % app.source_label)
        self.line("Категория:     %s" % app.category_label)
        self.line("Состояние:     %s" % app.state_label)
        if app.version:
            self.line("Версия:        %s" % app.version)
        if app.size:
            self.line("Размер:        %s" % app.size_label)
        if app.description:
            self.line("Описание:      %s" % app.description)
        if full and app.extra:
            self.line("")
            self.line(app.extra)
        if app.url:
            self.line("URL:           %s" % app.url)
        if app.packages:
            self.line("Пакеты:        %s" % ", ".join(app.packages))
        self.rule()

    def install_app(self, app: App) -> None:
        if not self.confirm("Установить %s?" % app.name):
            self.set_message("[i] Установка отменена")
            return
        task = self.actions.install(app)
        code = self.run_task(task, "Установка %s" % app.name)
        self.actions.after_task(task, app)
        if code == 0:
            self.set_message("[OK] %s установлен" % app.name, "ok")
        self.refresh_installed()

    def remove_app(self, app: App) -> None:
        packages = None
        if self.index is not None:
            packages = self.index.candidates_for(app)
        if app.source == SOURCE_SPI and not packages:
            self.set_message(
                "[!] Не удалось определить deb-пакет для %s — удалите вручную" % app.name,
                "err",
            )
            return
        if not self.confirm("Удалить %s?" % app.name):
            self.set_message("[i] Удаление отменено")
            return
        task = self.actions.remove(app, packages)
        code = self.run_task(task, "Удаление %s" % app.name)
        self.actions.after_task(task, app)
        if code == 0:
            self.set_message("[OK] %s удалён" % app.name, "ok")
        self.refresh_installed()

    def download_app(self, app: App) -> None:
        task = self.actions.download(app)
        code = self.run_task(task, "Загрузка %s" % app.name)
        if code == 0:
            self.set_message("[OK] Пакет %s загружен" % app.name, "ok")

    def run_task(self, task: Task, title: str) -> int:
        self.line("")
        self.set_message("[..] %s" % title)
        code = task.wait()
        for line in task.output:
            self.line(line)
        if code == 0:
            self.set_message("[OK] %s — успешно" % title, "ok")
        else:
            self.set_message("[!] %s — ошибка (код %d)" % (title, code), "err")
        return code

    def refresh_installed(self) -> None:
        if self.index is None:
            return
        self.index.refresh()
        for app in self.catalog.apps:
            app.installed = self.index.is_installed(app)

    def show_help(self) -> None:
        self.line("")
        self.line("SPI Store — справка")
        self.rule()
        self.line("SPI Store показывает единый каталог приложений из репозитория SPI,")
        self.line("APT, Flatpak и наборов драйверов и позволяет устанавливать и удалять их.")
        self.line("")
        self.line("Полноэкранный режим (клавиши):")
        for key, description in (
            ("Up/Down", "прокрутка каталога"),
            ("Tab", "переключение между категориями и пакетами"),
            ("Enter", "меню действий"),
            ("i / r / d", "установить / удалить / скачать"),
            ("/", "поиск"),
            ("s / f", "сортировка / фильтр установленных"),
            ("u / U / c", "обновить список / обновить всё / очистить кэш"),
            ("R / l", "перечитать каталог / журнал"),
            ("? / q", "справка / выход"),
        ):
            self.line("  %-12s %s" % (key, description))
        self.line("")
        self.line("Текстовый режим: каталог, обновления, установка из файла и из")
        self.line("Fedora/Arch, создание и удаление контейнеров, драйверы, диагностика,")
        self.line("настройка адреса списка пакетов и обслуживание кэша — через меню.")
        self.rule()

    # ------------------------------------------------------------------
    # Хост-интерфейс для StoreActions
    # ------------------------------------------------------------------

    def confirm_root(self) -> bool:
        return self.confirm("Требуются права root. Продолжить?")

    def interactive_run(self, argv: Sequence[str], message: str) -> int:
        self.line("")
        self.line(message)
        try:
            return subprocess.call(list(argv))
        except OSError as exc:
            self.set_message("[!] %s" % exc, "err")
            return 1
