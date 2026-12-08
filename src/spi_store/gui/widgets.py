"""Виджеты графического режима: плитка, панель подробностей, строка категории."""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, GdkPixbuf, Gtk, Pango  # noqa: E402

from ..model import App, SOURCE_FLATPAK, SOURCE_SPI  # noqa: E402

def source_title(source: str) -> str:
    """Название источника для интерфейса."""
    labels = {
        "spi": "Репозиторий SPI",
        "apt": "APT",
        "flatpak": "Flatpak",
        "drivers": "Драйверы",
        "yum": "Fedora (контейнер)",
        "aur": "Arch (контейнер)",
        "archive": "Архив",
        "apt-update": "APT",
        "flatpak-update": "Flatpak",
        "yum-update": "Fedora (контейнер)",
        "aur-update": "Arch (контейнер)",
    }
    return labels.get(source, source)


SOURCE_COLORS = {
    "spi": "#006B5B",
    "apt": "#416277",
    "flatpak": "#4A635C",
    "drivers": "#8A5A00",
    "yum": "#7A3E9D",
    "aur": "#2E7D32",
    "archive": "#546E7A",
    "apt-update": "#B26A00",
    "flatpak-update": "#B26A00",
    "yum-update": "#B26A00",
    "aur-update": "#B26A00",
}

TILE_ICON_SIZE = 64


def rgba(spec: str) -> Gdk.RGBA:
    """Цвет из строки ``#RRGGBB`` — совместимо со всеми версиями PyGObject."""
    color = Gdk.RGBA()
    color.parse(spec)
    return color


def short_url(url: str) -> str:
    """Короткая запись адреса без параметров запроса."""
    if not url:
        return ""
    base = url.split("?", 1)[0]
    return base if len(base) <= 96 else base[:93] + "…"


def _text_label(text: str, size: int = 13, weight: str = "normal") -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.set_xalign(0.0)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.set_width_chars(1)
    attributes = Pango.AttrList.new()
    attributes.insert(Pango.attr_weight_new(getattr(Pango.Weight, weight.upper())))
    attributes.insert(Pango.attr_scale_new(float(size) / 11.0))
    label.set_attributes(attributes)
    label.show()
    return label


def _wrap_label(text: str, size: int = 13) -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.set_xalign(0.0)
    label.set_yalign(0.0)
    label.set_line_wrap(True)
    label.set_width_chars(1)
    label.set_selectable(True)
    attributes = Pango.AttrList.new()
    attributes.insert(Pango.attr_scale_new(float(size) / 11.0))
    label.set_attributes(attributes)
    label.show()
    return label


class AppTile(Gtk.Box):
    """Плитка приложения в сетке каталога."""

    def __init__(self, app: App, pixbuf: Optional[GdkPixbuf.Pixbuf] = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.app = app
        self.get_style_context().add_class("app-tile")
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.START)
        self.set_size_request(148, 160)
        self.set_margin_top(4)
        self.set_margin_bottom(4)

        self.image = Gtk.Image()
        self.image.set_pixel_size(TILE_ICON_SIZE)
        self.image.set_valign(Gtk.Align.END)
        if pixbuf is not None:
            self.image.set_from_pixbuf(pixbuf)
        else:
            self.image.set_from_icon_name("application-x-executable", Gtk.IconSize.DIALOG)
        self.pack_start(self.image, False, False, 0)

        self.name = _text_label(app.name, 13, "bold")
        self.name.set_width_chars(1)
        self.pack_start(self.name, False, False, 0)

        developer = app.developer or app.source_label
        self.developer = _text_label(developer, 11)
        self.developer.set_width_chars(1)
        self.developer.override_color(Gtk.StateFlags.NORMAL, rgba("#7A857F"))
        self.pack_start(self.developer, False, False, 0)

        self.badge = Gtk.Label()
        self.badge.set_xalign(0.5)
        badge_attributes = Pango.AttrList.new()
        badge_attributes.insert(Pango.attr_scale_new(10.0 / 11.0))
        badge_attributes.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
        self.badge.set_attributes(badge_attributes)
        self.pack_start(self.badge, False, False, 0)
        self.show_all()
        self.update_badge()

    def update_badge(self) -> None:
        if self.app.installed:
            self.badge.set_text("установлен")
            self.badge.override_color(Gtk.StateFlags.NORMAL, rgba("#006B5B"))
            self.badge.set_visible(True)
            self.badge.show()
        else:
            self.badge.set_visible(False)

    def set_pixbuf(self, pixbuf: GdkPixbuf.Pixbuf) -> None:
        self.image.set_from_pixbuf(pixbuf)


class CategoryRow(Gtk.ListBoxRow):
    """Строка списка источников или категорий."""

    def __init__(self, label: str, icon_name: str, count: int = -1, key: str = ""):
        super().__init__()
        self.key = key
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box.set_margin_start(10)
        box.set_margin_end(10)
        box.set_margin_top(6)
        box.set_margin_bottom(6)

        image = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU)
        box.pack_start(image, False, False, 0)

        self.label = Gtk.Label(label=label)
        self.label.set_xalign(0.0)
        self.label.set_hexpand(True)
        self.label.set_ellipsize(Pango.EllipsizeMode.END)
        self.label.set_width_chars(1)
        box.pack_start(self.label, True, True, 0)

        self.count = Gtk.Label()
        self.count.override_color(Gtk.StateFlags.NORMAL, rgba("#7A857F"))
        box.pack_end(self.count, False, False, 0)

        self.add(box)
        self.get_style_context().add_class("spi-row")
        self.show_all()

    def set_count(self, value: int) -> None:
        self.count.set_text("" if value < 0 else str(value))


class DetailPane(Gtk.Box):
    """Панель с подробностями выбранного приложения."""

    def __init__(
        self,
        on_install: Optional[Callable[[App], None]] = None,
        on_remove: Optional[Callable[[App], None]] = None,
        on_download: Optional[Callable[[App], None]] = None,
        on_open_url: Optional[Callable[[App], None]] = None,
        on_run: Optional[Callable[[App], None]] = None,
        on_update: Optional[Callable[[App], None]] = None,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.on_install = on_install
        self.on_remove = on_remove
        self.on_download = on_download
        self.on_open_url = on_open_url
        self.on_run = on_run
        self.on_update = on_update
        self.app: Optional[App] = None
        self.set_border_width(18)
        self.set_size_request(260, -1)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        self.icon = Gtk.Image()
        self.icon.set_pixel_size(84)
        self.icon.set_valign(Gtk.Align.START)
        header.pack_start(self.icon, False, False, 0)

        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.title = _text_label("", 19, "bold")
        self.title.set_line_wrap(True)
        self.title.set_width_chars(1)
        titles.pack_start(self.title, False, False, 0)
        self.developer = _text_label("", 13)
        titles.pack_start(self.developer, False, False, 0)
        self.state = _text_label("", 12, "bold")
        titles.pack_start(self.state, False, False, 0)
        header.pack_start(titles, True, True, 0)
        self.pack_start(header, False, False, 0)

        self.meta = Gtk.Grid()
        self.meta.set_column_spacing(16)
        self.meta.set_row_spacing(5)
        self.meta.set_column_homogeneous(False)
        self.meta.set_halign(Gtk.Align.START)
        self.pack_start(self.meta, False, False, 0)
        self._meta_row = 0

        self.description = _wrap_label("", 13)
        self.pack_start(self.description, False, False, 0)

        self.url_label = _text_label("", 11)
        self.url_label.override_color(Gtk.StateFlags.NORMAL, rgba("#416277"))
        self.pack_start(self.url_label, False, False, 0)

        self.buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.button_install = Gtk.Button(label="Установить")
        self.button_install.get_style_context().add_class("suggested-action")
        self.button_install.connect("clicked", self._clicked(self.on_install))
        self.button_remove = Gtk.Button(label="Удалить")
        self.button_remove.get_style_context().add_class("destructive-action")
        self.button_remove.connect("clicked", self._clicked(self.on_remove))
        self.button_download = Gtk.Button(label="Скачать .deb")
        self.button_download.connect("clicked", self._clicked(self.on_download))
        self.button_open = Gtk.Button(label="Открыть сайт")
        self.button_open.connect("clicked", self._clicked(self.on_open_url))
        self.button_run = Gtk.Button(label="Запустить")
        self.button_run.connect("clicked", self._clicked(self.on_run))
        self.button_update = Gtk.Button(label="Обновить")
        self.button_update.get_style_context().add_class("suggested-action")
        self.button_update.connect("clicked", self._clicked(self.on_update))
        for button in (
            self.button_install,
            self.button_remove,
            self.button_download,
            self.button_open,
            self.button_run,
            self.button_update,
        ):
            self.buttons.pack_start(button, False, False, 0)
        self.buttons.show_all()
        self.pack_start(self.buttons, False, False, 0)

        self.hint = _text_label("", 12)
        self.hint.override_color(Gtk.StateFlags.NORMAL, rgba("#7A857F"))
        self.hint.set_line_wrap(True)
        self.pack_start(self.hint, False, False, 0)

        self.show_app(None)

    def wrap_in_scroller(self) -> None:
        """Переносит содержимое в прокручиваемую область, кнопки остаются внизу."""
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.remove(self.buttons)
        for widget in list(self.get_children()):
            self.remove(widget)
            content.pack_start(widget, False, False, 0)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(content)
        self.pack_start(scroller, True, True, 0)
        self.pack_start(self.buttons, False, False, 0)
        content.show_all()

    @staticmethod
    def _clicked(handler):
        def wrapper(_button):
            if handler:
                handler()

        return wrapper

    # -- содержимое --------------------------------------------------------

    def clear_meta(self) -> None:
        for child in self.meta.get_children():
            self.meta.remove(child)
        self._meta_row = 0

    def add_meta(self, key: str, value: str) -> None:
        """Строка вида «параметр: значение»."""
        row = self._meta_row
        self._meta_row += 1
        name = _text_label(key, 12)
        name.override_color(Gtk.StateFlags.NORMAL, rgba("#7A857F"))
        self.meta.attach(name, 0, row, 1, 1)
        content = _text_label(value, 13)
        content.set_width_chars(1)
        self.meta.attach(content, 1, row, 1, 1)

    def show_app(self, app: Optional[App], pixbuf: Optional[GdkPixbuf.Pixbuf] = None) -> None:
        self.app = app
        if app is None:
            self.icon.set_from_icon_name("system-software-install", Gtk.IconSize.DIALOG)
            self.title.set_text("Приложение не выбрано")
            self.developer.set_text("")
            self.state.set_text("")
            self.description.set_text(
                "Выберите приложение в каталоге, чтобы увидеть описание и доступные действия."
            )
            self.url_label.set_text("")
            self.clear_meta()
            self.hint.set_text("")
            self.apply_visibility()
            return

        if pixbuf is not None:
            self.icon.set_from_pixbuf(pixbuf)
        else:
            self.icon.set_from_icon_name("system-software-install", Gtk.IconSize.DIALOG)

        self.title.set_text(app.name)
        self.developer.set_text(app.developer or "—")
        if app.installed:
            self.state.set_text("Установлено")
            self.state.override_color(Gtk.StateFlags.NORMAL, rgba("#006B5B"))
        else:
            self.state.set_text("Доступно")
            self.state.override_color(Gtk.StateFlags.NORMAL, rgba("#7A857F"))

        self.clear_meta()
        self.add_meta("Источник", source_title(app.source))
        if app.category:
            self.add_meta("Категория", app.category_label)
        if app.version:
            self.add_meta("Версия", app.version)
        if app.size:
            self.add_meta("Размер", app.size_label)
        if app.packages:
            self.add_meta("Пакетов", str(len(app.packages)))

        description = app.description or "Описание отсутствует."
        if app.extra and len(app.extra) > len(description):
            description = app.extra
        self.description.set_text(description)
        self.url_label.set_text(short_url(app.url))
        self.apply_visibility()

    def apply_visibility(self) -> None:
        """Показывает только уместные кнопки (show_all снимает скрытие)."""
        app = self.app
        present = bool(app)
        is_update = bool(app) and app.source.endswith("-update")
        is_archive = bool(app) and app.source == "archive"

        self.button_update.set_visible(is_update)
        self.button_update.set_sensitive(is_update)
        self.button_install.set_visible(present and not app.installed and not is_update)
        self.button_install.set_sensitive(present and not app.installed and not is_update)
        self.button_remove.set_visible(present and app.installed and not is_update)
        self.button_remove.set_sensitive(present and app.installed and not is_update)
        self.button_download.set_visible(present and app.source == SOURCE_SPI and not is_update)
        self.button_download.set_sensitive(present and app.source == SOURCE_SPI and not is_update)
        self.button_open.set_visible(present and bool(app.url) and not app.url.startswith("file://"))
        self.button_open.set_sensitive(present and bool(app.url) and not app.url.startswith("file://"))
        self.button_run.set_visible(present and app.installed and app.source in (SOURCE_FLATPAK, "apt"))
        self.button_run.set_sensitive(present and app.installed and app.source in (SOURCE_FLATPAK, "apt"))
        self.url_label.set_visible(present and bool(app.url))

        if not present:
            self.hint.set_text("")
        elif is_archive:
            self.hint.set_text("Приложение установлено из tar-архива и лежит в /opt.")
        elif app.source == SOURCE_FLATPAK:
            self.hint.set_text("Flatpak ставится в профиль пользователя — права root не нужны.")
        elif is_update:
            self.hint.set_text("Обновление применяется через apt-get или flatpak.")
        else:
            self.hint.set_text("")

    def set_pixbuf(self, pixbuf: GdkPixbuf.Pixbuf) -> None:
        self.icon.set_from_pixbuf(pixbuf)


class UpdateRow(Gtk.Box):
    """Строка списка обновлений."""

    def __init__(self, app: App):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.app = app
        self.set_border_width(8)

        image = Gtk.Image.new_from_icon_name("software-update-available", Gtk.IconSize.MENU)
        self.pack_start(image, False, False, 0)

        name = _text_label(app.name, 13, "bold")
        name.set_hexpand(True)
        self.pack_start(name, True, True, 0)

        version = _text_label(app.version or "", 12)
        version.override_color(Gtk.StateFlags.NORMAL, rgba("#7A857F"))
        self.pack_end(version, False, False, 0)
        self.show_all()


def install_styles() -> None:
    """Небольшие стили поверх темы GTK."""
    css = b"""
    .app-tile { padding: 6px 4px; border-radius: 10px; }
    .app-tile:hover { background-color: alpha(#006B5B, 0.08); }
    flowbox > flowboxchild:selected { background-image: none; background-color: alpha(#006B5B, 0.13); }
    flowbox > flowboxchild:selected label { color: #171D1B; }
    flowbox > flowboxchild:selected .app-tile { background-color: transparent; }
    .spi-row:selected { background-image: none; background-color: alpha(#006B5B, 0.14); color: #171D1B; }
    .spi-row:selected label { color: #171D1B; }
    .spi-row:selected image { color: #171D1B; }
    .sidebar-title { font-weight: 500; padding: 10px 12px 4px 12px; color: #7A857F; }
    .journal { font-family: "Roboto Mono", monospace; font-size: 12px; }
    """
    provider = Gtk.CssProvider()
    provider.load_from_data(css)
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_USER
        )
