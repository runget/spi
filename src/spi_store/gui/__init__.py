"""GUI-режим SPI Store: графический магазин приложений (GTK 3).

Модуль импортируется только в GUI-режиме: терминальный интерфейс
не должен зависеть от GTK.
"""

from __future__ import annotations

import os
import sys

from .. import PRODUCT, RELEASE, TAGLINE, VERSION

#: Полная метка релиза.
CHANNEL_LABEL = "PRE-RELEASE-V4"

#: Короткая метка для интерфейса.
SHORT_LABEL = "V4.3.0"

APP_ID = "org.runget.spi.Store"

__all__ = [
    "PRODUCT",
    "RELEASE",
    "TAGLINE",
    "VERSION",
    "CHANNEL_LABEL",
    "SHORT_LABEL",
    "APP_ID",
]
