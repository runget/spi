"""Вспомогательные функции для SPI Store.

Содержит только «чистые» утилиты: форматирование размеров, перенос текста,
поиск команд в PATH и запуск коротких процессов с захватом вывода.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Iterable, List, Optional, Sequence, Tuple

SPINNER = "|/-\\"
SPINNER_TEXT = ("|", "/", "-", "\\")

SIZE_UNITS = ("Б", "КБ", "МБ", "ГБ", "ТБ")


def human_size(size: int) -> str:
    """Размер в байтах -> человекочитаемая строка."""
    if not size or size <= 0:
        return "-"
    value = float(size)
    index = 0
    while value >= 1024.0 and index < len(SIZE_UNITS) - 1:
        value /= 1024.0
        index += 1
    if index == 0:
        return "%d %s" % (int(value), SIZE_UNITS[index])
    return "%.1f %s" % (value, SIZE_UNITS[index])


def norm_key(text: str) -> str:
    """Нормализует имя для сравнения: только буквы и цифры, нижний регистр."""
    return re.sub(r"[^0-9a-zA-Zа-яА-Я]+", "", (text or "").lower())


def slug(text: str) -> str:
    """Нормализует имя в безопасный ключ (для файлов состояния)."""
    cleaned = re.sub(r"[^0-9a-zA-Zа-яА-Я._+-]+", "_", (text or "").strip().lower())
    return cleaned or "unknown"


def elide(text: str, width: int) -> str:
    """Обрезает строку до ширины, добавляя многоточие."""
    text = (text or "").replace("\t", " ").replace("\r", " ").replace("\n", " ")
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3].rstrip() + "..."


def pad(text: str, width: int) -> str:
    """Дополняет строку пробелами до ширины (обрезает, если длиннее)."""
    text = (text or "").replace("\t", " ").replace("\r", " ")
    if len(text) >= width:
        return text[:width]
    return text + " " * (width - len(text))


def has_command(name: str) -> bool:
    """Есть ли команда в PATH."""
    return shutil.which(name) is not None


def terminal_size(default: Tuple[int, int] = (80, 24)) -> Tuple[int, int]:
    """Размер терминала с безопасными значениями по умолчанию."""
    try:
        size = os.get_terminal_size()
        return max(40, size.columns), max(12, size.lines)
    except OSError:
        return default


def run_capture(
    argv: Sequence[str],
    timeout: int = 30,
    env: Optional[dict] = None,
) -> Tuple[int, str]:
    """Запускает команду и возвращает (код возврата, объединённый вывод).

    Вывод машинно разбирается (apt, flatpak, dpkg, distrobox), поэтому для
    стабильного формата используется локаль C.
    """
    environment = dict(os.environ if env is None else env)
    environment.setdefault("LC_ALL", "C")
    environment.setdefault("LANG", "C")
    try:
        result = subprocess.run(
            list(argv),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            env=environment,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, "превышено время ожидания"
    except OSError as exc:
        return 1, str(exc)
    output = result.stdout.decode("utf-8", "replace") if result.stdout else ""
    return result.returncode, output


def unique(values: Iterable[str]) -> List[str]:
    """Уникальные значения с сохранением порядка."""
    seen = set()
    result = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def format_table(rows: List[List[str]], headers: List[str], gap: int = 2) -> List[str]:
    """Формирует выровненную таблицу по столбцам (для текстового режима)."""
    if not rows:
        return []
    columns = len(headers)
    widths = [len(header) for header in headers]
    for row in rows:
        for index in range(columns):
            cell = row[index] if index < len(row) else ""
            widths[index] = max(widths[index], len(cell))
    separator = " " * gap
    lines = [separator.join(pad(headers[i], widths[i]) for i in range(columns)).rstrip()]
    for row in rows:
        lines.append(separator.join(pad(row[i] if i < len(row) else "", widths[i]) for i in range(columns)).rstrip())
    return lines


#: Каталоги, в которых удаление *.deb по ошибке в SPI_DOWNLOAD_DIR
#: недопустимо: там лежат пакеты и файлы системы, а не наш кэш.
_UNSAFE_CACHE_PREFIXES = (
    "/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/opt",
    "/proc", "/sbin", "/srv", "/sys", "/usr",
)
_UNSAFE_CACHE_DIRS = frozenset({
    "/", "/tmp", "/var", "/var/cache", "/var/lib", "/var/log", "/var/tmp",
    "/home", "/root", "/run",
})


def cache_dir_is_safe(directory: str) -> bool:
    """Можно ли чистить кэш в этом каталоге.

    SPI_DOWNLOAD_DIR — переменная окружения, поэтому опечатка вроде «/» или
    «/usr» не должна приводить к удалению чужих .deb.
    """
    if not directory:
        return False
    path = os.path.abspath(directory)
    if path in _UNSAFE_CACHE_DIRS:
        return False
    for prefix in _UNSAFE_CACHE_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return False
    home = os.path.expanduser("~")
    if home and path == home:
        return False
    # Каталог верхнего уровня (/mnt, /media, /data) — почти наверняка ошибка.
    return path.count(os.sep) >= 2
