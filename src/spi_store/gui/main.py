"""Точка входа графического режима SPI Store."""

from __future__ import annotations

import os
import sys
from typing import List, Optional

import gi

gi.require_version("Gtk", "3.0")

from gi.repository import Gio, GLib, Gtk  # noqa: E402

from ..cli import CatalogueLoader, build_parser  # noqa: E402
from . import APP_ID, CHANNEL_LABEL, PRODUCT, SHORT_LABEL, VERSION  # noqa: E402
from .window import StoreWindow  # noqa: E402


class StoreApplication(Gtk.Application):
    """Приложение GTK с одним окном магазина."""

    def __init__(self, options, loader: CatalogueLoader):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.options = options
        self.loader = loader
        self.window: Optional[StoreWindow] = None

    def do_activate(self) -> None:
        if self.window is None:
            self.window = StoreWindow(self, self.loader.catalog, self.loader.index, self.options)
            self.window.setup_actions(self)
            self.window.show_all()
            self.window.detail.apply_visibility()
            self.loader.start_background()
            GLib.timeout_add(500, self._poll_catalogue)
        self.window.present()

    def _poll_catalogue(self) -> bool:
        if self.loader.poll():
            if self.window is not None:
                self.window._rebuild_sidebar()
                self.window._rebuild_grid()
                self.window.set_status("Каталог достроен: %d приложений" % len(self.loader.catalog))
        return not self.loader.done


def main(loader=None, options=None, argv: Optional[List[str]] = None) -> int:
    if options is None:
        parser = build_parser()
        options = parser.parse_args(argv if argv is not None else [])

    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        sys.stderr.write(
            "[!] Графическому режиму нужен дисплей.\n"
            "    В терминале без графики используйте: spi store tui\n"
        )
        return 1

    if loader is None:
        loader = CatalogueLoader(options)
        loader.load_fast()

    # Единая личность приложения: WM_CLASS, имя в переключателе задач и
    # иконка берутся отсюда, а не из имени python3. Иначе рабочие окружения
    # показывают окно как чужое приложение.
    GLib.set_prgname(APP_ID)
    GLib.set_application_name(PRODUCT)
    application = StoreApplication(options, loader)
    return application.run([])


if __name__ == "__main__":
    sys.exit(main())
