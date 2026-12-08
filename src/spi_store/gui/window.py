"""Главное окно SPI (`spi store`): каталог, источники, подробности.

Раскладка: список источников и категорий слева, сетка приложений по центру,
панель подробностей справа, журнал операций — отдельной страницей.
"""

from __future__ import annotations

import os
import subprocess
import threading
from typing import Dict, List, Optional

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from ..model import (  # noqa: E402
    App,
    Catalog,
    CATEGORY_ALL,
    SOURCE_APT,
    SOURCE_DRIVERS,
    SOURCE_FLATPAK,
    SOURCE_LABELS,
    SOURCE_SPI,
)
from . import APP_ID, catalogue as extra_catalogue  # noqa: E402
from . import commands  # noqa: E402
from .icons import IconProvider  # noqa: E402
from .ops import Operation, OperationRunner  # noqa: E402
from .widgets import AppTile, CategoryRow, DetailPane, UpdateRow, install_styles, rgba  # noqa: E402

GRID_LIMIT = 240
REMOTE_ICON_LIMIT = 120

SOURCE_ROWS = (
    ("all", "Все источники", "applications-system"),
    (SOURCE_SPI, "Репозиторий SPI", "package-x-generic"),
    (SOURCE_APT, "APT", "system-software-install"),
    (SOURCE_FLATPAK, "Flatpak", "application-x-addon"),
    (SOURCE_DRIVERS, "Драйверы", "system-software-install"),
    ("yum", "Контейнеры Fedora", "application-x-executable"),
    ("aur", "Контейнеры Arch", "application-x-executable"),
    ("archive", "Из архивов", "folder"),
)

SOURCE_LABELS_EXTRA = {
    "yum": "Fedora",
    "aur": "Arch",
    "archive": "Архивы",
    "apt-update": "APT",
    "flatpak-update": "Flatpak",
    "yum-update": "Fedora",
    "aur-update": "Arch",
}


def source_title(source: str) -> str:
    return SOURCE_LABELS_EXTRA.get(source, SOURCE_LABELS.get(source, source))


class StoreWindow(Gtk.ApplicationWindow):
    """Окно магазина приложений."""

    def __init__(self, application, catalog: Catalog, index, options=None):
        super().__init__(application=application, title="SPI")
        # Wayland берёт app_id из application_id, X11 — из WM_CLASS. Оба
        # должны совпадать с org.runget.spi, иначе панель задач ищет
        # ярлык по имени процесса и может показать чужое приложение.
        self.set_wmclass(APP_ID, "SPI")
        self.set_icon_name(APP_ID)
        icon_file = "/usr/share/icons/hicolor/scalable/apps/%s.svg" % APP_ID
        if os.path.exists(icon_file):
            try:
                self.set_icon_from_file(icon_file)
            except GLib.Error:  # noqa: BLE001 — иконка не критична
                pass
        self.catalog = catalog
        self.index = index
        self.options = options

        self.source = "all"
        self.category = CATEGORY_ALL
        self.query = ""
        self.view = "apps"
        self.current_app: Optional[App] = None
        self.updates: List[App] = []
        self._tiles: Dict[str, AppTile] = {}
        self._pending_icons: Dict[str, object] = {}
        self._icon_flush_source = 0
        self._search_timeout = 0
        self._search_entry: Optional[Gtk.SearchEntry] = None
        self._loading = False
        self._update_queue: List[commands.Operation] = []
        self._progress_dialog = None
        self._progress_bar = None
        self._progress_view = None
        self._destroyed = False

        self.icons = IconProvider()
        self.runner = OperationRunner(on_line=self._on_operation_line, on_done=self._on_operation_done)
        self._operation_poll = GLib.timeout_add(150, self._poll_operations)
        self.catalog.extend(extra_catalogue.list_archive_apps())

        self.set_default_size(1240, 800)
        self.set_size_request(940, 600)
        self.connect("delete-event", self._on_delete)
        self.connect("size-allocate", self._on_size_allocate)
        install_styles()

        self._build_ui()
        self._rebuild_sidebar()
        self._rebuild_grid()

    # ------------------------------------------------------------------
    # Построение интерфейса
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        self.header = Gtk.HeaderBar()
        self.header.set_show_close_button(True)
        self.header.set_title("SPI")
        self.header.set_subtitle("Установщик пакетов")
        self.set_titlebar(self.header)

        button_reload = Gtk.Button()
        button_reload.set_image(Gtk.Image.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON))
        button_reload.set_tooltip_text("Перечитать каталог (F5)")
        button_reload.connect("clicked", self._on_reload_clicked)
        self.header.pack_start(button_reload)

        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text("Поиск по названию, разработчику, описанию…")
        self._search_entry.set_hexpand(True)
        self._search_entry.connect("search-changed", self._on_search_changed)
        self.header.pack_start(self._search_entry)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)

        self.menu_button = Gtk.MenuButton()
        self.menu_button.set_image(Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON))
        self.menu_button.set_tooltip_text("Главное меню")
        self._build_menu()
        self.header.pack_end(self.menu_button)

        self.body_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.body_paned.set_position(230)
        self.body_paned.pack1(self._build_sidebar(), False, False)

        self.right_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.right_paned.set_position(760)
        self.right_paned.pack1(self._build_center(), True, True)
        self.right_paned.pack2(self._build_detail(), False, False)
        self.body_paned.pack2(self.right_paned, True, True)
        root.pack_start(self.body_paned, True, True, 0)

        root.pack_start(self._build_status(), False, False, 0)

        self._add_accelerators()

    def _build_menu(self) -> None:
        menu = Gio.Menu()
        section = Gio.Menu()
        section.append("Обновить систему", "app.update-system")
        section.append("Обновить список пакетов", "app.update-repo")
        section.append("Очистить кэш загрузок", "app.cleanup")
        menu.append_section(None, section)

        section = Gio.Menu()
        section.append("Установить из файла…", "app.install-file")
        section.append("Установить из другого дистрибутива…", "app.install-other")
        section.append("Запустить программу…", "app.run-program")
        section.append("Показать загруженные файлы", "app.show-downloads")
        menu.append_section(None, section)

        section = Gio.Menu()
        section.append("Настройки…", "app.preferences")
        section.append("О программе", "app.about")
        menu.append_section(None, section)

        self.menu_button.set_menu_model(menu)

    def _add_accelerators(self) -> None:
        application = self.get_application()
        if application is None:
            return
        for key, action in (
            ("F5", "reload"),
            ("<Control>f", "focus-search"),
            ("<Control>u", "update-system"),
            ("<Control>q", "quit"),
        ):
            application.set_accels_for_action("win." + action, [key])

    def _build_sidebar(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        title = Gtk.Label(label="РАЗДЕЛЫ")
        title.get_style_context().add_class("sidebar-title")
        title.set_xalign(0.0)
        box.pack_start(title, False, False, 0)

        self.section_list = Gtk.ListBox()
        self.section_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.section_list.connect("row-selected", self._on_section_selected)
        for key, label, icon_name in (
            ("apps", "Приложения", "applications-system"),
            ("installed", "Установленные", "emblem-ok-symbolic"),
            ("updates", "Обновления", "software-update-available"),
            ("journal", "Журнал", "text-x-generic"),
        ):
            row = CategoryRow(label, icon_name, key=key)
            self.section_list.add(row)
        box.pack_start(self.section_list, False, False, 0)

        title = Gtk.Label(label="ИСТОЧНИКИ")
        title.get_style_context().add_class("sidebar-title")
        title.set_xalign(0.0)
        box.pack_start(title, False, False, 0)

        self.source_list = Gtk.ListBox()
        self.source_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.source_list.connect("row-selected", self._on_source_selected)
        for key, label, icon_name in SOURCE_ROWS:
            self.source_list.add(CategoryRow(label, icon_name, key=key))
        box.pack_start(self.source_list, False, False, 0)

        title = Gtk.Label(label="КАТЕГОРИИ")
        title.get_style_context().add_class("sidebar-title")
        title.set_xalign(0.0)
        box.pack_start(title, False, False, 0)

        self.category_list = Gtk.ListBox()
        self.category_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.category_list.connect("row-selected", self._on_category_selected)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(self.category_list)
        box.pack_start(scroller, True, True, 0)
        return box

    def _make_grid(self) -> Gtk.FlowBox:
        grid = Gtk.FlowBox()
        grid.set_selection_mode(Gtk.SelectionMode.SINGLE)
        grid.set_homogeneous(True)
        grid.set_column_spacing(4)
        grid.set_row_spacing(4)
        grid.set_min_children_per_line(2)
        grid.set_max_children_per_line(14)
        grid.connect("selected-children-changed", self._on_tile_selected)
        return grid

    def _build_center(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        self.grid = self._make_grid()
        grid_scroll = Gtk.ScrolledWindow()
        grid_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        grid_scroll.add(self.grid)
        self.stack.add_titled(grid_scroll, "apps", "Приложения")

        self.grid_installed = self._make_grid()
        installed_scroll = Gtk.ScrolledWindow()
        installed_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        installed_scroll.add(self.grid_installed)
        self.stack.add_titled(installed_scroll, "installed", "Установленные")

        updates_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.updates_list = Gtk.ListBox()
        self.updates_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.updates_list.connect("row-selected", self._on_update_selected)
        updates_scroll = Gtk.ScrolledWindow()
        updates_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        updates_scroll.add(self.updates_list)
        updates_box.pack_start(updates_scroll, True, True, 0)

        self.updates_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.updates_bar.set_border_width(10)
        self.button_update_all = Gtk.Button(label="Обновить всё")
        self.button_update_all.get_style_context().add_class("suggested-action")
        self.button_update_all.connect("clicked", self._on_update_all)
        self.updates_bar.pack_end(self.button_update_all, False, False, 0)
        self.updates_label = Gtk.Label(label="")
        self.updates_label.set_xalign(0.0)
        self.updates_bar.pack_start(self.updates_label, True, True, 0)
        updates_box.pack_start(self.updates_bar, False, False, 0)
        self.stack.add_titled(updates_box, "updates", "Обновления")

        self.journal = Gtk.TextView()
        self.journal.set_editable(False)
        self.journal.set_monospace(True)
        self.journal.get_style_context().add_class("journal")
        journal_scroll = Gtk.ScrolledWindow()
        journal_scroll.add(self.journal)
        self.stack.add_titled(journal_scroll, "journal", "Журнал")

        self.empty_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.empty_box.set_valign(Gtk.Align.CENTER)
        self.empty_box.set_halign(Gtk.Align.CENTER)
        empty_icon = Gtk.Image.new_from_icon_name("system-software-install", Gtk.IconSize.DIALOG)
        empty_icon.set_pixel_size(72)
        self.empty_box.pack_start(empty_icon, False, False, 0)
        self.empty_title = Gtk.Label(label="Здесь пока пусто")
        self.empty_title.get_style_context().add_class("dim-label")
        self.empty_box.pack_start(self.empty_title, False, False, 0)
        self.empty_action = Gtk.Button(label="Создать контейнер")
        self.empty_action.set_halign(Gtk.Align.CENTER)
        self.empty_action.set_visible(False)
        self.empty_action.connect("clicked", self._on_create_container)
        self.empty_box.pack_start(self.empty_action, False, False, 0)
        self.stack.add_titled(self.empty_box, "empty", "")

        box.pack_start(self.stack, True, True, 0)

        self.banner = Gtk.Label(label="")
        self.banner.set_xalign(0.0)
        self.banner.set_hexpand(True)
        self.banner.set_margin_start(12)
        self.banner.set_margin_end(12)
        self.banner.set_margin_top(4)
        self.banner.override_color(Gtk.StateFlags.NORMAL, rgba("#7A857F"))
        self.banner_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.banner_box.set_margin_bottom(6)
        self.banner_box.pack_start(self.banner, True, True, 0)
        self.banner_action = Gtk.Button(label="Создать контейнер")
        self.banner_action.set_visible(False)
        self.banner_action.connect("clicked", self._on_create_container)
        self.banner_box.pack_end(self.banner_action, False, False, 0)
        box.pack_start(self.banner_box, False, False, 0)
        return box

    def _build_detail(self) -> Gtk.Widget:
        self.detail = DetailPane(
            on_install=self._on_install,
            on_remove=self._on_remove,
            on_download=self._on_download,
            on_open_url=self._on_open_url,
            on_run=self._on_run,
            on_update=self._on_update,
        )
        self.detail.wrap_in_scroller()
        return self.detail

    def _build_status(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.set_border_width(6)

        self.status = Gtk.Label(label="Готово")
        self.status.set_xalign(0.0)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        bar.pack_start(self.status, True, True, 0)

        self.progress = Gtk.ProgressBar()
        self.progress.set_show_text(True)
        self.progress.set_text("")
        self.progress.set_valign(Gtk.Align.CENTER)
        self.progress.set_size_request(220, -1)
        bar.pack_end(self.progress, False, False, 0)
        return bar

    # ------------------------------------------------------------------
    # Данные
    # ------------------------------------------------------------------

    def visible_apps(self) -> List[App]:
        apps = self.catalog.filter(
            source=self.source,
            category=self.category,
            query=self.query,
            only_installed=(self.view == "installed"),
        )
        return self.catalog.sort(apps, "name")

    def _replace_source_apps(self, source: str, apps: List[App]) -> None:
        """Заменяет записи одного источника, не дублируя их при повторной загрузке."""
        self.catalog.apps = [app for app in self.catalog.apps if app.source != source]
        self.catalog.extend(apps)

    def _reload_archives(self) -> None:
        self._replace_source_apps("archive", extra_catalogue.list_archive_apps())

    def _rebuild_sidebar(self) -> None:
        counts = self.catalog.stats()
        for row in self.source_list.get_children():
            key = getattr(row, "key", "")
            if key == "all":
                row.set_count(counts.get("total", 0))
            else:
                row.set_count(counts.get(key, 0))

        for child in self.category_list.get_children():
            self.category_list.remove(child)
        categories = self.catalog.categories(self.source, self.view == "installed")
        counts_by_category = self.catalog.category_counts(self.source)
        row = CategoryRow("Все категории", "folder", key=CATEGORY_ALL)
        self.category_list.add(row)
        for category in categories:
            row = CategoryRow(
                category_label(category),
                "folder",
                counts_by_category.get(category, 0),
                key=category,
            )
            self.category_list.add(row)
        self.category_list.show_all()

    def _rebuild_grid(self) -> None:
        grid = self.grid_installed if self.view == "installed" else self.grid
        for child in grid.get_children():
            grid.remove(child)
        self._tiles = {}

        apps = self.visible_apps()
        total = len(apps)
        shown = apps[:GRID_LIMIT]

        for position, app in enumerate(shown):
            pixbuf = self.icons.pixbuf_for(app, 64)
            tile = AppTile(app, pixbuf)
            child = Gtk.FlowBoxChild()
            child.add(tile)
            child.app = app
            grid.add(child)
            self._tiles[app.key] = tile
            if position < REMOTE_ICON_LIMIT:
                self.icons.load_remote(app, 64, self._on_remote_icon)
        grid.show_all()

        self.banner_action.set_visible(False)
        self.empty_action.set_visible(False)
        self.banner.set_text("")

        if not shown:
            self.empty_title.set_text(self._empty_message())
            self.empty_action.set_visible(self.source in ("yum", "aur"))
            self.empty_action.set_label(
                "Создать контейнер %s" % ("Fedora" if self.source == "yum" else "Arch")
            )
            self.stack.set_visible_child_name("empty")
        else:
            self.stack.set_visible_child_name(self.view)
            if total > len(shown):
                self.banner.set_text(
                    "Показаны первые %d из %d — уточните запрос или выберите категорию"
                    % (len(shown), total)
                )

        if self.current_app is not None:
            self._select_app(self.current_app.key)
        else:
            children = grid.get_children()
            if children:
                grid.select_child(children[0])

    def _empty_message(self) -> str:
        """Подпись пустого состояния — по источнику и запросу."""
        if self.source in ("yum", "aur"):
            label = "Fedora" if self.source == "yum" else "Arch"
            return "Контейнер %s не создан — доступных пакетов нет." % label
        if self.query:
            return "По запросу «%s» ничего не найдено." % self.query
        if self.view == "installed":
            return "Установленные приложения не найдены."
        if self.view == "updates":
            return "Доступных обновлений нет."
        if self.source == "archive":
            return "Приложений, установленных из архивов, нет."
        return "В этом источнике пока нет приложений."

    def _rebuild_updates(self) -> None:
        for child in self.updates_list.get_children():
            self.updates_list.remove(child)
        for app in self.updates:
            self.updates_list.add(UpdateRow(app))
        self.updates_list.show_all()
        if self.updates:
            self.updates_label.set_text("Доступных обновлений: %d" % len(self.updates))
        else:
            self.updates_label.set_text("Обновлений нет")
        self.button_update_all.set_sensitive(bool(self.updates))

    # ------------------------------------------------------------------
    # Обработчики списков
    # ------------------------------------------------------------------

    def _on_section_selected(self, _listbox, row) -> None:
        if row is None:
            return
        key = getattr(row, "key", "apps")
        self.view = key
        self.stack.set_visible_child_name(key)
        if key == "updates":
            self._load_updates()
        else:
            self._rebuild_grid()

    def _on_source_selected(self, _listbox, row) -> None:
        if row is None:
            return
        key = getattr(row, "key", "all")
        if key == "all":
            self.source = "all"
        elif key in ("yum", "aur"):
            self.source = key
            self._load_container_source(key)
        else:
            self.source = key
            if key == "archive":
                self._reload_archives()
        self.category = CATEGORY_ALL
        self.view = "apps"
        self.stack.set_visible_child_name("apps")
        self._rebuild_sidebar()
        self._rebuild_grid()

    def _on_category_selected(self, _listbox, row) -> None:
        if row is None:
            return
        self.category = getattr(row, "key", CATEGORY_ALL)
        self._rebuild_grid()

    def _on_tile_selected(self, flowbox) -> None:
        children = flowbox.get_selected_children()
        if not children:
            return
        app = getattr(children[0], "app", None)
        if app is None:
            return
        self.current_app = app
        pixbuf = self.icons.pixbuf_for(app, 128)
        self.detail.show_app(app, pixbuf)
        self.icons.load_remote(app, 128, self._on_remote_icon)

    def _on_update_selected(self, _listbox, row) -> None:
        if row is None:
            return
        app = getattr(row, "app", None)
        if app is None:
            return
        self.current_app = app
        self.detail.show_app(app)

    def _select_app(self, key: str) -> None:
        for grid in (self.grid, self.grid_installed):
            for child in grid.get_children():
                app = getattr(child, "app", None)
                if app is not None and app.key == key:
                    grid.select_child(child)
                    return

    def _on_remote_icon(self, app: App, pixbuf) -> None:
        if self._destroyed:
            return
        self._pending_icons[app.key] = pixbuf
        if not self._icon_flush_source:
            self._icon_flush_source = GLib.timeout_add(250, self._flush_icons)

    def _flush_icons(self) -> bool:
        self._icon_flush_source = 0
        if self._destroyed:
            return False
        pending = self._pending_icons
        self._pending_icons = {}
        for key, pixbuf in pending.items():
            tile = self._tiles.get(key)
            if tile is not None:
                tile.set_pixbuf(pixbuf)
            if self.current_app is not None and self.current_app.key == key:
                self.detail.set_pixbuf(pixbuf)
        return False

    # ------------------------------------------------------------------
    # Фоновые загрузки
    # ------------------------------------------------------------------

    def _load_updates(self) -> None:
        self.set_status("Проверка обновлений…")
        self.progress.pulse()

        def worker() -> None:
            updates = extra_catalogue.list_updates()
            GLib.idle_add(self._updates_loaded, updates)

        threading.Thread(target=worker, name="spi-store-updates", daemon=True).start()

    def _updates_loaded(self, updates: List[App]) -> bool:
        if self._destroyed:
            return False
        self.updates = updates
        self._rebuild_updates()
        self.progress.set_fraction(0.0)
        self.progress.set_text("")
        self.set_status("Обновлений: %d" % len(updates))
        return False

    def _load_container_source(self, source: str) -> None:
        """Подгружает пакеты контейнера по требованию."""
        self.set_status("Чтение каталога контейнера…")
        self.progress.pulse()

        def worker() -> None:
            if source == "yum":
                apps = extra_catalogue.list_yum_packages()
            else:
                apps = extra_catalogue.list_aur_packages()
            GLib.idle_add(self._container_loaded, apps, source)

        threading.Thread(target=worker, name="spi-store-container", daemon=True).start()

    def _container_loaded(self, apps: List[App], source: str) -> bool:
        if self._destroyed:
            return False
        self._replace_source_apps(source, apps)
        self._rebuild_sidebar()
        self._rebuild_grid()
        self.progress.set_fraction(0.0)
        self.progress.set_text("")
        self.set_status("Пакетов в контейнере: %d" % len(apps))
        return False

    def _on_reload_clicked(self, _button) -> None:
        self.set_status("Обновление каталога…")
        self.progress.pulse()

        def worker() -> None:
            if self.index is not None:
                self.index.refresh()
                for app in self.catalog.apps:
                    app.installed = self.index.is_installed(app)
            GLib.idle_add(self._reload_finished)

        threading.Thread(target=worker, name="spi-store-reload", daemon=True).start()

    def _reload_finished(self) -> bool:
        if self._destroyed:
            return False
        self._reload_archives()
        self._rebuild_sidebar()
        self._rebuild_grid()
        self.progress.set_fraction(0.0)
        self.progress.set_text("")
        self.set_status("Каталог обновлён: %d приложений" % len(self.catalog))
        return False

    # ------------------------------------------------------------------
    # Действия над приложением
    # ------------------------------------------------------------------

    def _on_install(self) -> None:
        app = self.current_app
        if app is None or app.installed:
            return
        operation = commands.install_app(app)
        self._start_operation(operation, app)

    def _on_remove(self) -> None:
        app = self.current_app
        if app is None:
            return
        packages = None
        if self.index is not None:
            packages = self.index.candidates_for(app)
        if app.source == SOURCE_SPI and not packages:
            self.show_error(
                "Не удалось определить установленный deb-пакет для %s.\n"
                "Удалите его вручную: apt remove <имя-пакета>" % app.name
            )
            return
        if app.source == "archive":
            operation = commands.remove_archive_app(app.identifier)
        else:
            operation = commands.remove_app(app, packages)
        if operation is None:
            self.show_error(
                "Не удалось определить установленный пакет для %s.\n"
                "Удалите его вручную: apt remove %s" % (app.name, app.identifier)
            )
            return
        self._start_operation(operation)

    def _on_download(self) -> None:
        app = self.current_app
        if app is None:
            return
        operation = commands.download_app(app)
        if operation is None:
            self.set_status("[i] Загрузка доступна только для пакетов репозитория SPI")
            return
        self._start_operation(operation)

    def _on_open_url(self) -> None:
        app = self.current_app
        if app is None or not app.url:
            return
        if has_xdg_open():
            subprocess.Popen(
                ["xdg-open", app.url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        else:
            self.show_error("Открыть ссылку нечем: xdg-open не найден.\n%s" % app.url)

    def _on_run(self) -> None:
        app = self.current_app
        if app is None:
            return
        self._start_operation(commands.run_program(app.identifier))

    def _on_update(self) -> None:
        app = self.current_app
        if app is None:
            return
        operations = extra_catalogue.update_operations([app])
        if not operations:
            self.set_status("[!] Для этого пакета нет команды обновления")
            return
        self._start_operation(operations[0])

    def _on_update_all(self, _button) -> None:
        operations = extra_catalogue.update_operations(self.updates)
        if not operations:
            return
        # Очередь ставим только если первая операция действительно стартовала:
        # иначе она запустится после чужой операции, которую пользователь
        # не подтверждал.
        if not self._start_operation(operations[0]):
            self._update_queue = []
            return
        self._update_queue = operations[1:]

    # ------------------------------------------------------------------
    # Главное меню
    # ------------------------------------------------------------------

    def _on_update_system(self, *_args) -> None:
        self._start_operation(commands.update_system())

    def _on_update_repo(self, *_args) -> None:
        self._start_operation(commands.update_repo())

    def _on_cleanup(self, *_args) -> None:
        self._start_operation(commands.cleanup_cache())

    def _on_install_file(self, *_args) -> None:
        dialog = Gtk.FileChooserDialog(
            title="Установить из файла",
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Установить", Gtk.ResponseType.OK)
        filters = Gtk.FileFilter()
        filters.set_name("Пакеты и архивы")
        filters.add_pattern("*.deb")
        filters.add_pattern("*.rpm")
        filters.add_pattern("*.tar")
        filters.add_pattern("*.tar.gz")
        filters.add_pattern("*.tar.xz")
        filters.add_pattern("*.tar.bz2")
        dialog.add_filter(filters)
        response = dialog.run()
        filename = dialog.get_filename() if response == Gtk.ResponseType.OK else None
        dialog.destroy()
        if not filename:
            return
        operation = commands.install_local_file(filename)
        if operation is None:
            self.show_error("Поддерживаются только .deb, .rpm и tar-архивы.")
            return
        self._start_operation(operation)

    def _on_install_other(self, *_args) -> None:
        """Установка пакета из другого дистрибутива — контейнер Fedora или Arch."""
        dialog = Gtk.Dialog(title="Установка из другого дистрибутива", parent=self, modal=True)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Установить", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)

        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(8)
        content.add(Gtk.Label(label="Пакет ставится в контейнер и не трогает вашу систему."))

        combo = Gtk.ComboBoxText()
        combo.append("yum", "Fedora (dnf)")
        combo.append("aur", "Arch (AUR)")
        combo.set_active(0)
        content.add(combo)

        entry = Gtk.Entry()
        entry.set_placeholder_text("Имя пакета, например htop")
        entry.set_activates_default(True)
        content.add(entry)

        dialog.show_all()
        response = dialog.run()
        kind = combo.get_active_id() or "yum"
        package = entry.get_text().strip()
        dialog.destroy()
        if response != Gtk.ResponseType.OK or not package:
            return
        self._start_operation(commands.container_install(kind, package))

    def _on_create_container(self, _button) -> None:
        operation = commands.container_create(self.source)
        if operation is None:
            return
        self._start_operation(operation)

    def _on_preferences(self, *_args) -> None:
        """Настройки: адрес списка пакетов SPI."""
        dialog = Gtk.Dialog(title="Настройки SPI", parent=self, modal=True)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Сохранить", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)

        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(8)
        content.add(Gtk.Label(label="Адрес списка пакетов репозитория SPI"))
        entry = Gtk.Entry()
        entry.set_placeholder_text("https://example.org/spi/packages.txt")
        entry.set_text(commands.repo_url())
        entry.set_activates_default(True)
        content.add(entry)
        content.add(
            Gtk.Label(
                label="Пустое значение вернёт адрес по умолчанию.",
                xalign=0.0,
            )
        )
        dialog.show_all()
        response = dialog.run()
        url = entry.get_text().strip()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return
        if url and not url.startswith(("http://", "https://")):
            self.show_error("Адрес должен начинаться с http:// или https://")
            return
        operation = commands.set_repo_url(url)
        if operation is None:
            self.set_status("[i] Адрес списка пакетов не задан")
            return
        self._start_operation(operation)

    def _on_run_program(self, *_args) -> None:
        dialog = Gtk.Dialog(
            title="Запустить программу",
            parent=self,
            modal=True,
        )
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Запустить", Gtk.ResponseType.OK)
        entry = Gtk.Entry()
        entry.set_placeholder_text("Имя программы, например spotify")
        entry.set_activates_default(True)
        dialog.set_default_response(Gtk.ResponseType.OK)
        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(8)
        content.add(Gtk.Label(label="Программа запускается в фоне, вывод попадёт в журнал."))
        content.add(entry)
        args_entry = Gtk.Entry()
        args_entry.set_placeholder_text("Аргументы (необязательно)")
        content.add(args_entry)
        dialog.show_all()
        response = dialog.run()
        name = entry.get_text().strip()
        arguments = args_entry.get_text().strip()
        dialog.destroy()
        if response != Gtk.ResponseType.OK or not name:
            return
        extra = arguments.split() if arguments else []
        self._start_operation(commands.run_program(name, extra))

    def _on_show_downloads(self, *_args) -> None:
        files = commands.downloaded_files()
        dialog = Gtk.Dialog(title="Загруженные файлы", parent=self, modal=False)
        dialog.set_default_size(560, 400)
        content = dialog.get_content_area()
        content.set_border_width(12)
        if not files:
            content.add(Gtk.Label(label="Кэш загрузок пуст."))
        else:
            store = Gtk.ListStore(str, str)
            for item in files:
                store.append([str(item["name"]), str(item["size"])])
            view = Gtk.TreeView(model=store)
            view.append_column(Gtk.TreeViewColumn("Файл", Gtk.CellRendererText(), text=0))
            view.append_column(Gtk.TreeViewColumn("Байт", Gtk.CellRendererText(), text=1))
            scroller = Gtk.ScrolledWindow()
            scroller.add(view)
            content.add(scroller)
        if files:
            button = Gtk.Button(label="Очистить кэш")
            button.connect("clicked", self._on_cleanup)
            content.pack_start(button, False, False, 0)
        dialog.add_button("Закрыть", Gtk.ResponseType.CLOSE)
        dialog.connect("response", lambda d, r: d.destroy())
        dialog.show_all()

    def _on_about(self, *_args) -> None:
        from . import CHANNEL_LABEL, PRODUCT, SHORT_LABEL, VERSION

        dialog = Gtk.AboutDialog(transient_for=self, modal=True)
        dialog.set_program_name(PRODUCT)
        dialog.set_version(VERSION)
        dialog.set_comments(
            "Установщик пакетов SPI: репозиторий SPI, APT, Flatpak, драйверы, "
            "контейнеры Fedora и Arch, архивы /opt.\n\n"
            "Окно: spi store · терминал: spi store tui · "
            "контейнеры: spi container\n\n%s" % CHANNEL_LABEL
        )
        dialog.set_logo_icon_name("org.runget.spi")
        dialog.set_website("https://github.com/runget/spi")
        dialog.set_website_label("github.com/runget/spi")
        dialog.set_copyright("SPI, GNU GPL v3.0 или новее")
        dialog.set_license_type(Gtk.License.GPL_3_0)
        dialog.run()
        dialog.destroy()

    # ------------------------------------------------------------------
    # Операции
    # ------------------------------------------------------------------

    def _start_operation(self, operation: commands.Operation, app: Optional[App] = None) -> bool:
        if self.runner.current is not None and not self.runner.current.finished:
            self.set_status("[!] Дождитесь окончания текущей операции", "warn")
            return False
        task = self.runner.start(
            operation.title,
            operation.argv,
            privileged=operation.privileged,
            env=operation.env,
        )
        if task is None:
            self.set_status("[!] Не удалось запустить операцию", "err")
            return False
        if task.error:
            self.show_error(task.error)
            return False
        # Приложение — свойство конкретной операции, а не окна: две подряд
        # запущенные операции не должны перепутать владельца.
        task.app = app
        self._show_progress(task)
        self.progress.set_fraction(0.0)
        self.progress.set_text(operation.title)
        self.set_status("%s…" % operation.title)
        self.append_journal("$ %s" % " ".join(operation.argv))
        return True

    def _show_progress(self, operation: Operation) -> None:
        if getattr(self, "_progress_dialog", None) is not None:
            return
        dialog = Gtk.Dialog(title=operation.title, transient_for=self, modal=False)
        dialog.set_default_size(760, 440)
        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(8)

        bar = Gtk.ProgressBar()
        bar.set_show_text(True)
        bar.set_text(operation.title)
        content.pack_start(bar, False, False, 0)

        view = Gtk.TextView()
        view.set_editable(False)
        view.set_monospace(True)
        scroller = Gtk.ScrolledWindow()
        scroller.add(view)
        content.pack_start(scroller, True, True, 0)

        dialog.add_button("Отменить", Gtk.ResponseType.CANCEL)
        dialog.add_button("Закрыть", Gtk.ResponseType.CLOSE)
        dialog.connect("response", self._on_progress_response)
        dialog.show_all()
        self._progress_dialog = dialog
        self._progress_bar = bar
        self._progress_view = view

    def _on_progress_response(self, dialog, response) -> None:
        if response == Gtk.ResponseType.CANCEL:
            self.runner.cancel()
            self.append_journal("[!] Операция отменена пользователем")
        dialog.destroy()
        self._progress_dialog = None
        self._progress_bar = None
        self._progress_view = None

    def _poll_operations(self) -> bool:
        if self._destroyed:
            return False
        self.runner.poll()
        return True

    def _on_operation_line(self, operation, line) -> None:
        if self._destroyed:
            return
        if self._progress_view is not None:
            buffer = self._progress_view.get_buffer()
            buffer.insert(buffer.get_end_iter(), line + "\n")
        self.append_journal(line)

    def _on_operation_done(self, operation) -> None:
        if self._destroyed:
            return
        if operation.error:
            self.set_status("[!] %s" % operation.error, "err")
        elif operation.ok():
            self.set_status("[OK] %s — успешно" % operation.title, "ok")
        else:
            self.set_status("[!] %s — ошибка (код %s)" % (operation.title, operation.returncode), "err")
        if self._progress_bar is not None:
            self._progress_bar.set_fraction(1.0 if operation.ok() else 0.0)
            self._progress_bar.set_text("готово" if operation.ok() else "ошибка")
        app = getattr(operation, "app", None)
        lines = list(operation.lines)
        self.set_status("[..] Обновление состояния…")

        def worker() -> None:
            # dpkg-query/flatpak/dpkg-deb не должны блокировать главный поток.
            try:
                if operation.ok() and app is not None:
                    self._record_resolved_deb(app, lines)
                if self.index is not None:
                    self.index.refresh()
            finally:
                GLib.idle_add(self._operation_refreshed, operation)

        threading.Thread(target=worker, name="spi-store-refresh", daemon=True).start()

    @staticmethod
    def _next_update_operation(queue: List[commands.Operation], ok: bool):
        """Следующая операция очереди обновлений или None.

        После неудачи очередь очищается: продолжать обновление остальных
        пакетов без ведома пользователя нельзя.
        """
        if not ok:
            queue.clear()
            return None
        if not queue:
            return None
        return queue.pop(0)

    def _operation_refreshed(self, operation) -> bool:
        if self._destroyed:
            return False
        if self.index is not None:
            for item in self.catalog.apps:
                item.installed = self.index.is_installed(item)
        self._reload_archives()
        self._rebuild_sidebar()
        self._rebuild_grid()
        if self.view == "updates":
            self._load_updates()
        following = self._next_update_operation(self._update_queue, operation.ok())
        if following is not None:
            self._start_operation(following)
        return False

    # ------------------------------------------------------------------
    # Служебное
    # ------------------------------------------------------------------

    def _record_resolved_deb(self, app, lines: List[str]) -> None:
        """Запоминает точное имя deb-пакета после установки из SPI."""
        if app is None or app.source != SOURCE_SPI or self.index is None:
            return
        path = None
        for line in lines:
            for prefix in ("Установка пакета:", "Кэш:", "Файл:"):
                if line.startswith(prefix):
                    candidate = line.split(":", 1)[1].strip()
                    if " (" in candidate:
                        candidate = candidate.split(" (", 1)[0].strip()
                    if os.path.isfile(candidate):
                        path = candidate
                    break
            if path:
                break
        if not path:
            return
        try:
            result = subprocess.run(
                ["dpkg-deb", "-f", path, "Package"],
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            return
        name = result.stdout.strip().splitlines()[0].strip() if result.stdout.strip() else ""
        if name:
            self.index.record(app, name)

    def append_journal(self, text: str) -> None:
        buffer = self.journal.get_buffer()
        buffer.insert(buffer.get_end_iter(), text + "\n")

    def set_status(self, text: str, kind: str = "info") -> None:
        self.status.set_text(text)
        color = {"ok": "#006B5B", "err": "#BA1A1A", "warn": "#8A5000"}.get(kind, "#3F4945")
        self.status.override_color(Gtk.StateFlags.NORMAL, rgba(color))

    def show_error(self, text: str) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text="Ошибка",
        )
        dialog.format_secondary_text(text)
        dialog.run()
        dialog.destroy()

    def _on_search_changed(self, _entry) -> None:
        if self._search_timeout:
            GLib.source_remove(self._search_timeout)
        self._search_timeout = GLib.timeout_add(250, self._apply_search)

    def _apply_search(self) -> bool:
        self._search_timeout = 0
        if self._destroyed:
            return False
        self.query = self._search_entry.get_text().strip() if self._search_entry else ""
        self._rebuild_grid()
        return False

    def _on_size_allocate(self, *_args) -> None:
        """Панели занимают пропорциональную долю окна — без отрицательных ширин."""
        if not hasattr(self, "body_paned"):
            return
        width = self.get_allocated_width()
        if width <= 0:
            return
        if not getattr(self, "_paned_ready", False):
            self.body_paned.set_position(max(200, int(width * 0.17)))
            right_width = self.right_paned.get_allocated_width()
            self.right_paned.set_position(max(320, right_width - 360))
            self._paned_ready = True

    def _on_delete(self, *_args) -> bool:
        if self._destroyed:
            return False
        self._destroyed = True
        self.runner.cancel()
        for attribute in ("_operation_poll", "_search_timeout", "_icon_flush_source"):
            source = getattr(self, attribute, 0)
            if source:
                GLib.source_remove(source)
                setattr(self, attribute, 0)
        self.icons.shutdown()
        return False

    # ------------------------------------------------------------------
    # Действия меню и горячие клавиши
    # ------------------------------------------------------------------

    def setup_actions(self, application) -> None:
        """Регистрирует действия приложения и окна."""
        actions = {
            "update-system": self._on_update_system,
            "update-repo": self._on_update_repo,
            "cleanup": self._on_cleanup,
            "install-file": self._on_install_file,
            "install-other": self._on_install_other,
            "run-program": self._on_run_program,
            "show-downloads": self._on_show_downloads,
            "preferences": self._on_preferences,
            "about": self._on_about,
        }
        for name, handler in actions.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            application.add_action(action)

        window_actions = {
            "reload": self._on_reload_clicked,
            "focus-search": self._on_focus_search,
            "update-system": self._on_update_system,
            "quit": self._on_quit,
        }
        for name, handler in window_actions.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)

    def _on_focus_search(self, *_args) -> None:
        if self._search_entry is not None:
            self._search_entry.grab_focus()
            self._search_entry.select_region(0, -1)

    def _on_quit(self, *_args) -> None:
        application = self.get_application()
        if application is not None:
            application.quit()
        else:
            self.destroy()


def category_label(category: str) -> str:
    from ..model import category_label as label

    return label(category)


def has_xdg_open() -> bool:
    return os.path.exists("/usr/bin/xdg-open") or os.path.exists("/bin/xdg-open")
