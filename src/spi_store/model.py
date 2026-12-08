"""Модель данных каталога приложений SPI Store."""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence

from .util import human_size, norm_key, unique

SOURCE_SPI = "spi"
SOURCE_APT = "apt"
SOURCE_FLATPAK = "flatpak"
SOURCE_DRIVERS = "drivers"
SOURCE_YUM = "yum"
SOURCE_AUR = "aur"
SOURCE_ARCHIVE = "archive"

ALL_SOURCES = (SOURCE_SPI, SOURCE_APT, SOURCE_FLATPAK, SOURCE_DRIVERS)
#: Источники, которые есть только при запущенных контейнерах или в /opt.
CONTAINER_SOURCES = (SOURCE_YUM, SOURCE_AUR)

SOURCE_LABELS = {
    SOURCE_SPI: "SPI",
    SOURCE_APT: "APT",
    SOURCE_FLATPAK: "Flatpak",
    SOURCE_DRIVERS: "Драйверы",
    SOURCE_YUM: "Fedora",
    SOURCE_AUR: "Arch",
    SOURCE_ARCHIVE: "Архив",
    # Виртуальные источники раздела «Обновления».
    "apt-update": "APT",
    "flatpak-update": "Flatpak",
    "yum-update": "Fedora",
    "aur-update": "Arch",
}

CATEGORY_ALL = "all"
CATEGORY_INSTALLED = "installed"

#: Канонические категории и их названия для интерфейса.
CATEGORY_LABELS = {
    "browser": "Браузеры",
    "development": "Разработка",
    "communication": "Общение",
    "network": "Сеть",
    "games": "Игры",
    "utilities": "Утилиты",
    "system": "Система",
    "emulation": "Эмуляция",
    "office": "Офис",
    "graphics": "Графика",
    "video": "Видео",
    "sound": "Звук",
    "education": "Образование",
    "science": "Наука",
    "drivers": "Драйверы",
    "internet": "Интернет",
    "chat": "Общение",
    "utils": "Утилиты",
    "other": "Прочее",
    # Разделы APT
    "admin": "Система",
    "devel": "Разработка",
    "net": "Сеть",
    "web": "Интернет",
    "mail": "Почта",
    "database": "Базы данных",
    "python": "Разработка",
    "perl": "Разработка",
    "rust": "Разработка",
    "golang": "Разработка",
    "java": "Разработка",
    "kernel": "Система",
    "x11": "Графика",
    "xorg": "Графика",
    "fonts": "Шрифты",
    "debug": "Система",
    "doc": "Документация",
    "electronics": "Электроника",
    "shlibs": "Система",
    "misc": "Прочее",
}


def category_label(category: str) -> str:
    """Название категории для интерфейса."""
    key = (category or "other").strip().lower()
    return CATEGORY_LABELS.get(key, category or "Прочее")

#: Категории, которые всегда доступны в боковой панели.
BASE_CATEGORIES = (
    ("Все приложения", CATEGORY_ALL),
    ("Установленные", CATEGORY_INSTALLED),
)


class App:
    """Одно приложение каталога.

    Объединяет записи из разных источников: репозиторий SPI, APT, Flatpak и
    наборы драйверов. Поле ``identifier`` хранит ключ источника: имя пакета
    APT, идентификатор Flatpak, тип драйвера или URL пакета SPI.
    """

    __slots__ = (
        "name",
        "developer",
        "description",
        "category",
        "source",
        "identifier",
        "version",
        "size",
        "url",
        "installed",
        "removable",
        "extra",
        "packages",
        "_search_blob",
    )

    def __init__(
        self,
        name: str,
        developer: str = "",
        description: str = "",
        category: str = "other",
        source: str = SOURCE_SPI,
        identifier: str = "",
        version: str = "",
        size: int = 0,
        url: str = "",
        installed: bool = False,
        removable: bool = True,
        extra: str = "",
        packages: Optional[Sequence[str]] = None,
    ):
        self.name = name
        self.developer = developer
        self.description = description
        self.category = category or "other"
        self.source = source
        self.identifier = identifier or name
        self.version = version
        self.size = size
        self.url = url
        self.installed = installed
        self.removable = removable
        self.extra = extra
        self.packages = list(packages or [])
        self._search_blob: Optional[str] = None

    # -- свойства ---------------------------------------------------------

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source.upper())

    @property
    def category_label(self) -> str:
        return category_label(self.category)

    @property
    def size_label(self) -> str:
        return human_size(self.size)

    @property
    def state_label(self) -> str:
        return "установлен" if self.installed else "доступен"

    @property
    def key(self) -> str:
        """Уникальный ключ приложения внутри каталога."""
        return "%s:%s" % (self.source, self.identifier)

    @property
    def search_blob(self) -> str:
        """Строка для поиска; считается один раз.

        Каталог — десятки тысяч приложений, и поиск идёт на каждое нажатие:
        пересборка строки каждый раз заметно тормозила ввод.
        """
        blob = self._search_blob
        if blob is None:
            parts = [
                self.name,
                self.developer,
                self.description,
                self.category,
                self.source_label,
                self.identifier,
                " ".join(self.packages),
            ]
            blob = " ".join(part for part in parts if part).lower()
            self._search_blob = blob
        return blob

    # -- сериализация -----------------------------------------------------

    def as_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "developer": self.developer,
            "description": self.description,
            "category": self.category,
            "source": self.source,
            "identifier": self.identifier,
            "version": self.version,
            "size": self.size,
            "url": self.url,
            "installed": self.installed,
            "extra": self.extra,
            "packages": list(self.packages),
        }

    def __repr__(self) -> str:  # pragma: no cover - служебное
        return "<App %s %s>" % (self.source, self.name)


class Catalog:
    """Каталог приложений: хранение, фильтрация, сортировка."""

    def __init__(self, apps: Optional[Iterable[App]] = None):
        self.apps: List[App] = list(apps or [])

    def __len__(self) -> int:
        return len(self.apps)

    def extend(self, apps: Iterable[App]) -> None:
        seen = {app.key for app in self.apps}
        for app in apps:
            if app.key in seen:
                continue
            seen.add(app.key)
            self.apps.append(app)

    def clear(self) -> None:
        self.apps = []

    def remove_source(self, source: str) -> None:
        """Убирает из каталога записи источника (контейнер удалён или перечитан)."""
        self.apps = [app for app in self.apps if app.source != source]

    # -- выборки ----------------------------------------------------------

    def by_source(self, source: str) -> List[App]:
        if not source or source == "all":
            return list(self.apps)
        return [app for app in self.apps if app.source == source]

    def by_category(self, category: str) -> List[App]:
        if not category or category == CATEGORY_ALL:
            return list(self.apps)
        if category == CATEGORY_INSTALLED:
            return [app for app in self.apps if app.installed]
        wanted = category.strip().lower()
        return [
            app
            for app in self.apps
            if (app.category or "").lower() == wanted or app.category_label.lower() == wanted
        ]

    def search(self, query: str) -> List[App]:
        query = (query or "").strip().lower()
        if not query:
            return list(self.apps)
        terms = query.split()
        result = []
        for app in self.apps:
            blob = app.search_blob
            if all(term in blob for term in terms):
                result.append(app)
        return result

    def filter(
        self,
        source: str = "all",
        category: str = CATEGORY_ALL,
        query: str = "",
        only_installed: bool = False,
    ) -> List[App]:
        apps = self.by_source(source)
        if only_installed:
            apps = [app for app in apps if app.installed]
        if category and category != CATEGORY_ALL:
            if category == CATEGORY_INSTALLED:
                apps = [app for app in apps if app.installed]
            else:
                wanted = category.strip().lower()
                apps = [
                    app
                    for app in apps
                    if (app.category or "").lower() == wanted or app.category_label.lower() == wanted
                ]
        if query:
            terms = query.strip().lower().split()
            apps = [app for app in apps if all(term in app.search_blob for term in terms)]
        return apps

    # -- сортировка -------------------------------------------------------

    SORTS = ("name", "developer", "source", "size", "category")

    def sort(self, apps: List[App], mode: str = "name") -> List[App]:
        if mode == "developer":
            return sorted(apps, key=lambda app: (app.developer.lower(), app.name.lower()))
        if mode == "source":
            return sorted(apps, key=lambda app: (app.source, app.name.lower()))
        if mode == "size":
            return sorted(apps, key=lambda app: (-app.size, app.name.lower()))
        if mode == "category":
            return sorted(apps, key=lambda app: (app.category.lower(), app.name.lower()))
        return sorted(apps, key=lambda app: app.name.lower())

    # -- категории --------------------------------------------------------

    def categories(self, source: str = "all", only_installed: bool = False) -> List[str]:
        apps = self.by_source(source)
        if only_installed:
            apps = [app for app in apps if app.installed]
        return unique((app.category or "other").lower() for app in apps)

    def category_counts(self, source: str = "all") -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for app in self.by_source(source):
            key = (app.category or "other").lower()
            counts[key] = counts.get(key, 0) + 1
        return counts

    def stats(self) -> Dict[str, int]:
        stats = {"total": len(self.apps), "installed": 0}
        for source in ALL_SOURCES:
            stats[source] = 0
        for app in self.apps:
            if app.installed:
                stats["installed"] += 1
            stats[app.source] = stats.get(app.source, 0) + 1
        return stats
