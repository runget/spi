"""SPI Store — терминальный магазин приложений для SPI.

Часть SPI (GNU GPL v3.0 или новее). Модуль предоставляет единый каталог
приложений из репозитория SPI, APT, Flatpak и наборов драйверов, а также
интерфейсы: полноэкранный TUI на curses и запасной текстовый режим.
"""

VERSION = "v4"
RELEASE = "v4"
PRODUCT = "SPI Store"
TAGLINE = "магазин приложений"

def version_label() -> str:
    """Метка версии без повтора: «v4», а не «v4 (v4)»."""
    if RELEASE and RELEASE != VERSION:
        return "%s (%s)" % (VERSION, RELEASE)
    return VERSION


__all__ = ["VERSION", "RELEASE", "PRODUCT", "TAGLINE", "version_label"]
