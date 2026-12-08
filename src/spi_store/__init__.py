"""Магазин SPI — режим `spi store`: окно GTK 3, TUI и текстовое меню.

Часть SPI (GNU GPL v3.0 или новее). Модуль предоставляет единый каталог
приложений из репозитория SPI, APT, Flatpak, драйверов, контейнеров Fedora
и Arch и архивов /opt, а также интерфейсы: окно GTK 3, полноэкранный TUI
на curses и запасной текстовый режим.
"""

VERSION = "v4"
RELEASE = "v4"
PRODUCT = "SPI"
TAGLINE = "установщик пакетов"

def version_label() -> str:
    """Метка версии без повтора: «v4», а не «v4 (v4)»."""
    if RELEASE and RELEASE != VERSION:
        return "%s (%s)" % (VERSION, RELEASE)
    return VERSION


__all__ = ["VERSION", "RELEASE", "PRODUCT", "TAGLINE", "version_label"]
