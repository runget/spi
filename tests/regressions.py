#!/usr/bin/env python3
"""Точечные регрессионные проверки для SPI Store.

Запускаются из tests/smoke.sh после сборки и установки пакета:

    python3 tests/regressions.py <имя-проверки>

Каждая проверка завершается кодом 0 при успехе и печатает причину ошибки в
stderr при неудаче. Модуль намеренно не использует сеть и реальные пакетные
менеджеры: проверяются разбор, формирование команд и защитные проверки.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
STORE_PATH = os.environ.get("SPI_STORE_PATH")
if not STORE_PATH:
    installed = pathlib.Path("/usr/share/spi/spi_store")
    STORE_PATH = str(
        installed.parent if installed.is_dir() else ROOT / "src"
    )
sys.path.insert(0, STORE_PATH)


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(1)


def check_repo_url_setting() -> None:
    from spi_store.gui import commands

    with tempfile.TemporaryDirectory() as directory:
        old_repo_dir = os.environ.get("SPI_REPO_DIR")
        old_repo_url = os.environ.get("SPI_REPO_URL")
        try:
            os.environ["SPI_REPO_DIR"] = directory
            os.environ.pop("SPI_REPO_URL", None)
            path = os.path.join(directory, "repo.url")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("# comment\nhttps://example.org/packages.txt\n")
            if commands.repo_url() != "https://example.org/packages.txt":
                fail("repo_url() не прочитал SPI_REPO_DIR/repo.url")

            reset = commands.set_repo_url("")
            if reset is None or reset.argv[:2] != ["rm", "-f"]:
                fail("пустой URL должен сбрасывать настройку через rm -f")
            if reset.argv[-1] != path:
                fail("сброс URL указывает не на repo.url")

            if commands.set_repo_url("javascript:alert(1)") is not None:
                fail("небезопасная схема URL не отклонена")
            if commands.set_repo_url("https://ok.example/") is None:
                fail("корректный https URL отклонён")
        finally:
            if old_repo_dir is None:
                os.environ.pop("SPI_REPO_DIR", None)
            else:
                os.environ["SPI_REPO_DIR"] = old_repo_dir
            if old_repo_url is not None:
                os.environ["SPI_REPO_URL"] = old_repo_url


def check_cleanup_without_shell() -> None:
    from spi_store.gui import commands

    operation = commands.cleanup_cache()
    if "sh" in operation.argv or "-c" in operation.argv:
        fail("очистка кэша всё ещё использует shell: %r" % (operation.argv,))
    if "-delete" not in operation.argv or "*.deb" not in operation.argv:
        fail("команда очистки кэша неполная: %r" % (operation.argv,))


def check_archive_catalogue() -> None:
    from spi_store.gui import catalogue
    from spi_store.gui.catalogue import SOURCE_ARCHIVE

    with tempfile.TemporaryDirectory() as directory:
        app_dir = os.path.join(directory, "helloapp")
        os.makedirs(app_dir)
        with open(os.path.join(app_dir, "init.conf"), "w", encoding="utf-8") as handle:
            handle.write("APP_NAME=Hello App\nDESCRIPTION=Test archive\n")
        apps = catalogue.list_archive_apps(directory)
        if len(apps) != 1:
            fail("list_archive_apps вернул %d записей вместо 1" % len(apps))
        app = apps[0]
        if app.source != SOURCE_ARCHIVE:
            fail("источник архивного приложения: %r" % app.source)
        if not app.installed:
            fail("архивное приложение не помечено установленным")
        if app.name != "Hello App":
            fail("имя архивного приложения не прочитано: %r" % app.name)


def check_catalog_stats_extra_sources() -> None:
    from spi_store.model import App, Catalog

    catalog = Catalog(
        [
            App(name="one", source="yum"),
            App(name="two", source="aur", installed=True),
            App(name="three", source="archive"),
        ]
    )
    stats = catalog.stats()
    if stats.get("yum") != 1 or stats.get("aur") != 1 or stats.get("archive") != 1:
        fail("stats() не учитывает дополнительные источники: %r" % stats)
    if stats.get("total") != 3 or stats.get("installed") != 1:
        fail("stats() неверно считает всего/установленные: %r" % stats)


def check_flatpak_catalogue_parsing() -> None:
    from spi_store import sources

    calls = []
    rows = {
        "--user": (
            "org.example.One\tOne\tFirst\t1.0\n"
            "org.example.Dup\tDup\tDuplicate\t1.0\n"
        ),
        "--system": (
            "org.example.Dup\tDup\tDuplicate\t1.0\n"
            "org.example.Two\tTwo\tSecond\t2.0\n"
        ),
    }

    def fake_run(argv, timeout=0, env=None):
        calls.append(list(argv))
        scope = "--user" if "--user" in argv else "--system"
        return 0, rows[scope]

    old_available = sources.flatpak_available
    old_run = sources.run_capture
    try:
        sources.flatpak_available = lambda: True
        sources.run_capture = fake_run
        parsed = sources.flatpak_remote_rows()
        identifiers = [row[0] for row in parsed]
        if identifiers != ["org.example.One", "org.example.Dup", "org.example.Two"]:
            fail("flatpak_remote_rows разобрал неверно: %r" % (identifiers,))
        if len(calls) != 2 or calls[0][:3] != ["flatpak", "remote-ls", "--user"]:
            fail("области Flatpak опрошены неверно: %r" % (calls,))
        apps = sources.load_flatpak_apps()
        if len(apps) != 3 or apps[0].name != "One":
            fail("load_flatpak_apps собрал неверный каталог")
    finally:
        sources.flatpak_available = old_available
        sources.run_capture = old_run


def check_flatpak_updates_columns() -> None:
    from spi_store import sources

    def fake_run(argv, timeout=0, env=None):
        if "--updates" not in argv:
            return 0, ""
        return 0, "org.example.App\tExample\tUpdated\t3.0\n"

    old_available = sources.flatpak_available
    old_run = sources.run_capture
    try:
        sources.flatpak_available = lambda: True
        sources.run_capture = fake_run
        rows = sources.flatpak_remote_rows(updates=True)
        if rows != [["org.example.App", "Example", "Updated", "3.0"]]:
            fail("обновления Flatpak разобраны неверно: %r" % (rows,))
    finally:
        sources.flatpak_available = old_available
        sources.run_capture = old_run


def check_downloaded_path_parser() -> None:
    from spi_store.actions import StoreActions

    with tempfile.NamedTemporaryFile(suffix=".deb") as handle:
        path = handle.name
        actions = StoreActions(host=object())
        variants = [
            "Файл: %s" % path,
            "Использую кэш: %s (флаг --force — скачать заново)" % path,
            "Установка пакета: %s" % path,
        ]
        for line in variants:
            if actions.path_of_downloaded([line]) != path:
                fail("path_of_downloaded не распознал строку: %r" % line)
        if actions.path_of_downloaded(["Файл: /no/such/file.deb"]) is not None:
            fail("path_of_downloaded вернул несуществующий файл")


def check_flatpak_scope() -> None:
    from spi_store.actions import StoreActions

    expected = "--system" if os.geteuid() == 0 else "--user"
    if StoreActions.flatpak_scope() != expected:
        fail("flatpak_scope вернул %r вместо %r" % (StoreActions.flatpak_scope(), expected))


def check_spi_install_heuristics() -> None:
    """Эвристика не даёт удалять чужой пакет по похожему имени."""
    from spi_store.installed import InstalledIndex
    from spi_store.model import SOURCE_SPI, App

    index = InstalledIndex()
    app = App(name="chrome", source=SOURCE_SPI, identifier="https://example.org/chrome.deb")

    index.dpkg = {"chrome-gnome-shell": "ii"}
    index.resolved = {}
    candidates = index.candidates_for(app)
    if candidates:
        fail("candidates_for(chrome) вернул %r при установленном chrome-gnome-shell" % candidates)
    if not index.is_installed(app):
        fail("эвристика не отметила chrome установленным для индикатора")

    index.dpkg = {"google-chrome-stable": "ii"}
    candidates = index.candidates_for(app)
    if candidates != ["google-chrome-stable"]:
        fail("resolved/KNOWN не сработал: %r" % candidates)


def check_gui_ops_env() -> None:
    """DEBIAN_FRONTEND передаётся внутри команды, а не в env процесса."""
    from spi_store.gui.ops import OperationRunner

    runner = OperationRunner()
    command = runner.wrap(["spi", "install", "--apt", "x"], True)
    if not command or "DEBIAN_FRONTEND=noninteractive" not in command:
        fail("wrap не передаёт DEBIAN_FRONTEND: %r" % command)
    if command.index("DEBIAN_FRONTEND=noninteractive") > command.index("spi"):
        fail("переменная оказалась после команды: %r" % command)
    if runner.wrap(["true"], False) != ["true"]:
        fail("wrap изменил непривилегированную команду")


def check_gui_ops_queue() -> None:
    """События операции идут в её очередь, а не в очередь новой операции."""
    import queue as queue_module

    from spi_store.gui.ops import Operation, OperationRunner

    runner = OperationRunner()
    foreign = queue_module.Queue()
    mine = queue_module.Queue()
    runner._queue = foreign
    operation = Operation("test", ["true"])
    runner._run(operation, ["true"], None, mine)
    kinds = []
    while not mine.empty():
        kinds.append(mine.get_nowait()[0])
    if "done" not in kinds:
        fail("операция не положила done в переданную очередь")
    if not foreign.empty():
        fail("событие ушло в чужую очередь")


def check_catalog_dedup() -> None:
    """Catalog.extend не добавляет приложение с тем же ключом повторно."""
    from spi_store.model import App, Catalog

    catalog = Catalog()
    app = App(name="dup", source="spi", identifier="https://example.org/dup.deb")
    catalog.extend([app, app])
    if len(catalog) != 1:
        fail("дубликат добавлен: %d записей" % len(catalog))
    catalog.extend([app])
    if len(catalog) != 1:
        fail("повторный extend добавил дубликат: %d записей" % len(catalog))
    catalog.extend([App(name="dup", source="apt", identifier="dup")])
    if len(catalog) != 2:
        fail("разные источники с одним именем склеены: %d записей" % len(catalog))


def check_catalogue_load_once() -> None:
    """load_slow не запускает загрузку APT/Flatpak второй раз."""
    import types

    import spi_store.cli as cli

    calls = {"apt": 0, "flatpak": 0}
    original_apt = cli.load_apt_packages
    original_flatpak = cli.load_flatpak_apps

    def fake_apt():
        calls["apt"] += 1
        return []

    def fake_flatpak():
        calls["flatpak"] += 1
        return []

    cli.load_apt_packages = fake_apt
    cli.load_flatpak_apps = fake_flatpak
    try:
        loader = cli.CatalogueLoader(types.SimpleNamespace(no_apt=False, no_flatpak=False))
        loader.load_slow()
        loader.load_slow()
        loader.load_all()
        loader.reload()
    finally:
        cli.load_apt_packages = original_apt
        cli.load_flatpak_apps = original_flatpak
    if calls != {"apt": 2, "flatpak": 2}:
        fail("каталог загружен неверное число раз: %r" % calls)


def check_icons_shutdown() -> None:
    """Пул иконок останавливается и повторный shutdown не падает."""
    from spi_store.gui.icons import IconProvider

    provider = IconProvider(cache_dir=tempfile.mkdtemp(prefix="spi-icons-"))
    provider.shutdown()
    if provider._pool is not None:
        fail("пул иконок не остановлен")
    provider.shutdown()


def check_tui_unicode_key() -> None:
    """read_key возвращает код кириллического символа, а не байт."""
    from spi_store.ui_curses import CursesUI

    class FakeScreen:
        def __init__(self, value):
            self.value = value

        def get_wch(self):
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    import curses

    ui = object.__new__(CursesUI)
    ui.stdscr = FakeScreen("ф")
    if ui.read_key() != ord("ф"):
        fail("read_key не декодировал кириллицу")
    ui.stdscr = FakeScreen(curses.KEY_UP)
    if ui.read_key() != curses.KEY_UP:
        fail("read_key испортил спецклавишу")
    ui.stdscr = FakeScreen(curses.error("нет ввода"))
    if ui.read_key() != -1:
        fail("read_key не вернул -1 при отсутствии ввода")


def check_gui_update_queue() -> None:
    """Очередь обновлений останавливается на ошибке и не теряет задания."""
    from spi_store.gui.window import StoreWindow

    first = object()
    second = object()
    queue = [first, second]
    if StoreWindow._next_update_operation(queue, True) is not first:
        fail("очередь не отдала первую операцию")
    if queue != [second]:
        fail("очередь потеряла оставшиеся операции: %r" % queue)
    if StoreWindow._next_update_operation(queue, False) is not None:
        fail("после ошибки очередь продолжилась")
    if queue:
        fail("после ошибки очередь не очищена")
    if StoreWindow._next_update_operation([], True) is not None:
        fail("пустая очередь вернула операцию")


def check_gui_operation_app() -> None:
    """Приложение привязывается к операции, а не к окну."""
    import inspect

    from spi_store.gui.window import StoreWindow

    parameters = inspect.signature(StoreWindow._start_operation).parameters
    if "app" not in parameters:
        fail("_start_operation не принимает приложение операции")
    if "_operation_app" in StoreWindow.__init__.__code__.co_names:
        fail("окно снова хранит одно приложение на все операции")


def check_flatpak_category() -> None:
    """Категория Flatpak существует в подписях, браузеры не делятся на две."""
    from spi_store.model import CATEGORY_LABELS
    from spi_store.sources import flatpak_category

    for identifier in (
        "org.mozilla.firefox",
        "com.spotify.Client",
        "org.videolan.VLC",
        "com.visualstudio.code",
        "org.telegram.desktop",
        "org.gimp.GIMP",
        "org.gnome.Terminal",
        "org.example.Unknown",
    ):
        category = flatpak_category(identifier, identifier)
        if category not in CATEGORY_LABELS:
            fail("категории %r нет в CATEGORY_LABELS" % category)
    if flatpak_category("org.mozilla.firefox", "Firefox") != "browser":
        fail("браузер попал не в раздел browser")


def check_cache_safety() -> None:
    """Очистка кэша не запускается в системном каталоге."""
    from spi_store.util import cache_dir_is_safe

    for bad in ("/", "/etc", "/usr", "/usr/share", "/var", "/tmp", "/root", ""):
        if cache_dir_is_safe(bad):
            fail("каталог %r признан безопасным для очистки" % bad)
    for good in ("/var/cache/spi/downloads", "/tmp/spi-test/downloads", "/root/.cache/spi/downloads"):
        if not cache_dir_is_safe(good):
            fail("рабочий каталог %r отвергнут" % good)


def check_task_wait_timeout() -> None:
    """Task.wait(timeout) возвращает 124, а не ждёт команду до конца."""
    from spi_store.actions import Task

    task = Task("sleep", ["sleep", "1"]).start()
    code = task.wait(0.2)
    if code != 124:
        fail("wait(0.2) вернул %r вместо 124" % code)
    if task.wait(5) != 0:
        fail("команда не завершилась после таймаута")


def check_registry_lookup() -> None:
    """Реестр spm учитывается магазином: установка из терминала удаляется из GUI."""
    import importlib

    import spi_store.installed as installed_module
    from spi_store.model import SOURCE_SPI, App

    state = tempfile.mkdtemp(prefix="spi-registry-")
    previous = os.environ.get(installed_module.REGISTRY_ENV)
    os.environ[installed_module.REGISTRY_ENV] = state
    try:
        with open(os.path.join(state, "installed.tsv"), "w", encoding="utf-8") as handle:
            handle.write("dropbox\tdropbox-nvidia\n")
        index = installed_module.InstalledIndex()
        index.dpkg = {"dropbox-nvidia": "ii"}
        index.resolved = {}
        app = App(name="dropbox", source=SOURCE_SPI,
                  identifier="https://example.org/dropbox.deb")
        candidates = index.candidates_for(app)
        if candidates != ["dropbox-nvidia"]:
            fail("реестр spm не учтён: %r" % candidates)
        index.dpkg = {}
        if index.candidates_for(app):
            fail("реестр вернул неустановленный пакет")
    finally:
        if previous is None:
            os.environ.pop(installed_module.REGISTRY_ENV, None)
        else:
            os.environ[installed_module.REGISTRY_ENV] = previous


def check_search_blob_cache() -> None:
    """search_blob считается один раз, но содержит все поля."""
    from spi_store.model import App

    app = App(name="Chrome", developer="Google", description="Browser",
              category="browser", identifier="google-chrome-stable")
    first = app.search_blob
    if app.search_blob is not first:
        fail("search_blob пересчитывается при каждом обращении")
    for word in ("chrome", "google", "browser", "google-chrome-stable"):
        if word not in first:
            fail("search_blob не содержит %r: %r" % (word, first))


def check_gui_fallback() -> None:
    """Без GTK или дисплея spi store уходит в терминальный режим, а не падает."""
    import sys as _sys

    from spi_store import cli

    repo = tempfile.mkdtemp(prefix="spi-fallback-")
    with open(os.path.join(repo, "packages.txt"), "w", encoding="utf-8") as handle:
        handle.write("good|Test|Test package|http://example.org/good.deb|test\n")

    keys = ("SPI_REPO_DIR", "SPI_STORE_STATE_DIR", "DISPLAY", "WAYLAND_DISPLAY")
    saved_env = {key: os.environ.get(key) for key in keys}
    saved_funcs = (cli.interactive, cli.run_tui)
    missing = object()
    saved_gui = _sys.modules.get("spi_store.gui.main", missing)
    try:
        os.environ["SPI_REPO_DIR"] = repo
        os.environ["SPI_STORE_STATE_DIR"] = os.path.join(repo, "state")

        calls = []

        def fake_tui(loader, actions, args):
            calls.append("tui")
            return 7

        cli.interactive = lambda: True
        cli.run_tui = fake_tui

        # 1. GTK нет: import gui.main падает, но магазин открывается в TUI.
        _sys.modules["spi_store.gui.main"] = None
        os.environ["DISPLAY"] = ":0"
        os.environ.pop("WAYLAND_DISPLAY", None)
        if cli.main([]) != 7 or not calls:
            fail("без GTK spi store не перешёл в терминальный режим")

        # 2. GTK есть, но дисплея нет — то же самое.
        if saved_gui is missing:
            _sys.modules.pop("spi_store.gui.main", None)
        else:
            _sys.modules["spi_store.gui.main"] = saved_gui
        os.environ.pop("DISPLAY", None)
        os.environ.pop("WAYLAND_DISPLAY", None)
        before = len(calls)
        if cli.main([]) != 7 or len(calls) == before:
            fail("без дисплея spi store не перешёл в терминальный режим")
    finally:
        cli.interactive, cli.run_tui = saved_funcs
        if saved_gui is missing:
            _sys.modules.pop("spi_store.gui.main", None)
        else:
            _sys.modules["spi_store.gui.main"] = saved_gui
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def check_install_local() -> None:
    """Установка локального файла проверяет путь и тип до запуска команды."""
    from spi_store.actions import StoreActions

    actions = StoreActions(host=None)
    task = actions.install_local("/nonexistent/spi-test.deb")
    if task.wait(1) != 1 or "не найден" not in "\n".join(task.output):
        fail("install_local не сообщил об отсутствующем файле")

    work = tempfile.mkdtemp(prefix="spi-local-")
    bad = os.path.join(work, "notes.txt")
    with open(bad, "w", encoding="utf-8") as handle:
        handle.write("x")
    task = actions.install_local(bad)
    if task.wait(1) != 1 or "Поддерживаются" not in "\n".join(task.output):
        fail("install_local принял неподдерживаемый файл")


def check_update_app_commands() -> None:
    """Обновление пакета строит команду под свой источник."""
    from unittest import mock

    from spi_store.actions import StoreActions, Task
    from spi_store.model import App

    actions = StoreActions(host=None)
    with mock.patch.object(Task, "start", lambda self: self):
        flatpak = actions.update_app(
            App(name="Example", source="flatpak-update", identifier="org.example.App")
        )
        if flatpak.argv[:2] != ["flatpak", "update"] or not {"--system", "--user"} & set(flatpak.argv):
            fail("неверная команда обновления Flatpak: %r" % flatpak.argv)
        apt = actions.update_app(
            App(name="htop", source="apt-update", identifier="htop")
        )
        if apt.argv[-2:] != ["--only-upgrade", "htop"]:
            fail("неверная команда обновления APT: %r" % apt.argv)
        bad = actions.update_app(
            App(name="evil", source="apt-update", identifier="--dangerous")
        )
        bad.poll()
        if bad.returncode != 1 or "Некорректное имя" not in "\n".join(bad.output):
            fail("update_app принял некорректное имя пакета")


def check_error_handling() -> None:
    """Ошибочные аргументы дают код возврата и сообщение, но не traceback."""
    binary = os.path.join(STORE_PATH, "spi")
    if not os.path.isfile(binary):
        binary = "/usr/bin/spi"
    scenarios = [
        (["install", "--apt"], 2),
        (["install", "--apt", "-y"], 2),
        (["remove", "--apt"], 2),
        (["install", "--archive", "/nonexistent/spi-test.tar.gz"], 1),
        (["install", "--flatpak", "../evil"], 1),
        (["repo-update", "--url"], 2),
        (["search", "-x"], 1),
    ]
    marker = re.compile(r"Traceback|UnboundLocalError|TypeError|NoneType|AttributeError")

    for args, expected in scenarios:
        result = subprocess.run(
            [binary] + args,
            input="",
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode != expected:
            fail(
                "spi %s: код %d, ожидался %d; вывод: %s"
                % (" ".join(args), result.returncode, expected, output.strip()[:200])
            )
        if marker.search(output):
            fail("spi %s: в выводе есть признак необработанной ошибки: %s"
                 % (" ".join(args), marker.search(output).group(0)))
        if not output.strip():
            fail("spi %s: ошибка без сообщения" % " ".join(args))


CHECKS = {
    "repo-url": check_repo_url_setting,
    "cleanup-no-shell": check_cleanup_without_shell,
    "archive-catalogue": check_archive_catalogue,
    "catalog-stats": check_catalog_stats_extra_sources,
    "flatpak-parsing": check_flatpak_catalogue_parsing,
    "flatpak-updates": check_flatpak_updates_columns,
    "downloaded-path": check_downloaded_path_parser,
    "flatpak-scope": check_flatpak_scope,
    "spi-installed-heuristics": check_spi_install_heuristics,
    "ops-env": check_gui_ops_env,
    "ops-queue": check_gui_ops_queue,
    "catalog-dedup": check_catalog_dedup,
    "catalogue-load-once": check_catalogue_load_once,
    "icons-shutdown": check_icons_shutdown,
    "tui-unicode-key": check_tui_unicode_key,
    "gui-update-queue": check_gui_update_queue,
    "gui-operation-app": check_gui_operation_app,
    "flatpak-category": check_flatpak_category,
    "cache-safety": check_cache_safety,
    "task-wait-timeout": check_task_wait_timeout,
    "registry-lookup": check_registry_lookup,
    "search-blob-cache": check_search_blob_cache,
    "gui-fallback": check_gui_fallback,
    "install-local": check_install_local,
    "update-app-commands": check_update_app_commands,
    "error-handling": check_error_handling,
}


def main(argv) -> int:
    if len(argv) != 2 or argv[1] not in CHECKS:
        print("использование: regressions.py {%s}" % "|".join(sorted(CHECKS)), file=sys.stderr)
        return 2
    CHECKS[argv[1]]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
