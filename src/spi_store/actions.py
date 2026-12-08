"""Операции SPI Store: установка, удаление, загрузка, обновление.

Все операции выполняются реальными системными командами (apt-get, flatpak,
spm, rdt). Вывод команды построчно передаётся в интерфейс, поэтому журнал
операции виден пользователю целиком.
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple

from .model import (
    App,
    SOURCE_APT,
    SOURCE_ARCHIVE,
    SOURCE_AUR,
    SOURCE_DRIVERS,
    SOURCE_FLATPAK,
    SOURCE_SPI,
    SOURCE_YUM,
)
from .util import cache_dir_is_safe, has_command, run_capture

DEFAULT_DOWNLOAD_DIR = "/var/cache/spi/downloads"


def download_dir() -> str:
    env = os.environ.get("SPI_DOWNLOAD_DIR")
    if env:
        return env
    if os.geteuid() == 0:
        return DEFAULT_DOWNLOAD_DIR
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(cache, "spi", "downloads")


class Task:
    """Фоновая задача, построчно отдающая вывод в очередь."""

    def __init__(
        self,
        title: str,
        argv: Sequence[str],
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
    ):
        self.title = title
        self.argv = list(argv)
        self.env = env
        self.cwd = cwd
        self.queue: "queue.Queue[Tuple[str, str]]" = queue.Queue()
        self.output: List[str] = []
        self.returncode: Optional[int] = None
        self.finished = False
        self.started = False
        self._thread: Optional[threading.Thread] = None

    # -- управление -------------------------------------------------------

    def start(self) -> "Task":
        if self.started:
            return self
        self.started = True
        self._thread = threading.Thread(target=self._run, name="spi-store-task", daemon=True)
        self._thread.start()
        return self

    def poll(self) -> List[str]:
        """Забирает накопленные строки вывода."""
        lines: List[str] = []
        while True:
            try:
                kind, payload = self.queue.get_nowait()
            except queue.Empty:
                break
            if kind == "line":
                lines.append(payload)
                self.output.append(payload)
            elif kind == "error":
                lines.append("[!] %s" % payload)
            elif kind == "done":
                self.returncode = int(payload)
                self.finished = True
        return lines

    @property
    def running(self) -> bool:
        return self.started and not self.finished

    def wait(self, timeout: Optional[float] = None) -> int:
        """Ждёт завершения; по таймауту возвращает 124, а не висит вечно."""
        deadline = None if timeout is None else time.monotonic() + timeout
        if self._thread is not None:
            self._thread.join(timeout)
        timed_out = False
        while not self.finished:
            self.poll()
            if self._thread is None or not self._thread.is_alive():
                break
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                break
            threading.Event().wait(0.05)
        self.poll()
        if timed_out and not self.finished:
            return 124
        return self.returncode if self.returncode is not None else 1

    # -- исполнение -------------------------------------------------------

    def _run(self) -> None:
        try:
            process = subprocess.Popen(
                self.argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                cwd=self.cwd,
                env=self.env,
            )
        except OSError as exc:
            self.queue.put(("error", "не удалось запустить %s: %s" % (self.argv[0], exc)))
            self.returncode = 127
            self.finished = True
            self.queue.put(("done", "127"))
            return

        self._pump(process, self.queue)
        self.returncode = process.wait()
        self.finished = True
        self.queue.put(("done", str(self.returncode)))

    @staticmethod
    def _pump(process: subprocess.Popen, target: "queue.Queue") -> None:
        """Читает вывод, корректно обрабатывая переводы строки и прогресс CR."""
        stream = process.stdout
        if stream is None:
            return
        fd = stream.fileno()
        buffer = ""
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buffer += chunk.decode("utf-8", "replace")
            while True:
                position = -1
                separator = ""
                for candidate in ("\n", "\r"):
                    index = buffer.find(candidate)
                    if index >= 0 and (position < 0 or index < position):
                        position = index
                        separator = candidate
                if position < 0:
                    break
                line = buffer[:position]
                buffer = buffer[position + len(separator):]
                if line.strip():
                    target.put(("line", line.rstrip()))
        if buffer.strip():
            target.put(("line", buffer.rstrip()))


class StoreActions:
    """Набор операций над каталогом."""

    def __init__(self, host, spm_path: Optional[str] = None, rdt_path: Optional[str] = None,
                 index=None):
        self.host = host
        self.index = index
        self.spm_path = spm_path or self._default_sibling("spm")
        self.rdt_path = rdt_path or self._default_sibling("rdt")
        self._prefix: List[str] = []
        self._privilege_ready = False

    @staticmethod
    def _default_sibling(name: str) -> str:
        here = os.path.dirname(os.path.abspath(__file__))
        candidates = [
            os.path.join(os.path.dirname(here), name),
            os.path.join("/usr/share/spi", name),
        ]
        for candidate in candidates:
            if os.path.isfile(candidate):
                return candidate
        return os.path.join("/usr/share/spi", name)

    # -- права ------------------------------------------------------------

    @property
    def is_root(self) -> bool:
        return os.geteuid() == 0

    def needs_root(self, app: App) -> bool:
        # Flatpak и контейнеры distrobox работают от пользователя.
        if app.source in (SOURCE_FLATPAK, SOURCE_YUM, SOURCE_AUR):
            return False
        return True

    def prepare_root(self) -> bool:
        """Готовит повышение прав. Возвращает False, если права недоступны."""
        if self.is_root:
            self._prefix = []
            self._privilege_ready = True
            return True
        if self._privilege_ready:
            return True
        if not has_command("sudo"):
            self.host.set_message("[!] sudo не найден. Запустите: sudo spi store")
            return False
        if not self.host.confirm_root():
            return False
        code = self.host.interactive_run(["sudo", "-v"], "Введите пароль root:")
        if code != 0:
            self.host.set_message("[!] не удалось получить права root")
            return False
        self._prefix = ["sudo", "-n"]
        self._privilege_ready = True
        return True

    def _wrap(self, argv: Sequence[str], env: Optional[Dict[str, str]] = None) -> List[str]:
        """Оборачивает команду в sudo с сохранением нужных переменных."""
        if not self._prefix:
            return list(argv)
        preserved = []
        for name in ("SPI_REPO_DIR", "SPI_DOWNLOAD_DIR", "SPI_REPO_URL", "SPI_DRIVER_URL", "SPI_DRIVER_LOCAL"):
            value = (env or {}).get(name) or os.environ.get(name)
            if value:
                preserved.append("%s=%s" % (name, value))
        command = list(self._prefix)
        if preserved:
            command.extend(["env"] + preserved)
        command.extend(argv)
        return command

    # -- операции ---------------------------------------------------------

    def install(self, app: App) -> Task:
        if self.needs_root(app) and not self.prepare_root():
            return self._failed_task("Установка отменена")
        if app.source == SOURCE_SPI:
            return self._spm_task("Установка %s" % app.name, ["install", app.identifier])
        if app.source == SOURCE_APT:
            return self._apt_task("Установка %s" % app.name, ["apt-get", "install", "-y", "--", app.identifier])
        if app.source == SOURCE_FLATPAK:
            return self._flatpak_task("Установка %s" % app.name, app.identifier)
        if app.source == SOURCE_DRIVERS:
            return self._rdt_task("Установка драйверов %s" % app.name, app.identifier)
        if app.source == SOURCE_YUM:
            return self._spi_task("Установка %s в Fedora" % app.name,
                                  ["install", "--yum", app.identifier])
        if app.source == SOURCE_AUR:
            return self._spi_task("Установка %s из AUR" % app.name,
                                  ["install", "--aur", app.identifier])
        return self._failed_task("Неизвестный источник: %s" % app.source)

    def remove(self, app: App, packages: Optional[Sequence[str]] = None) -> Task:
        if self.needs_root(app) and not self.prepare_root():
            return self._failed_task("Удаление отменено")
        if app.source == SOURCE_FLATPAK:
            return self._flatpak_task("Удаление %s" % app.name, app.identifier, uninstall=True)
        if app.source == SOURCE_DRIVERS:
            targets = list(packages or app.packages)
            if not targets:
                return self._failed_task("Неизвестно, какие пакеты удалять")
            return self._apt_task("Удаление драйверов %s" % app.name, ["apt-get", "remove", "-y", "--"] + targets)
        if app.source == SOURCE_YUM:
            return self._spi_task("Удаление %s из Fedora" % app.name,
                                  ["remove", "--yum", app.identifier])
        if app.source == SOURCE_AUR:
            return self._spi_task("Удаление %s из Arch" % app.name,
                                  ["remove", "--aur", app.identifier])
        if app.source == SOURCE_ARCHIVE:
            return self._spi_task("Удаление %s" % app.name,
                                  ["remove", "--archive", app.identifier])
        targets = list(packages or [app.identifier])
        if not targets:
            return self._failed_task("Неизвестно, какие пакеты удалять")
        return self._apt_task("Удаление %s" % app.name, ["apt-get", "remove", "-y", "--"] + targets)

    def download(self, app: App) -> Task:
        if app.source != SOURCE_SPI:
            return self._failed_task("Загрузка доступна только для пакетов SPI")
        return self._spm_task("Загрузка %s" % app.name, ["download", app.identifier])

    def update_repo(self) -> Task:
        if not self.prepare_root():
            return self._failed_task("Обновление отменено")
        return self._spm_task("Обновление списка пакетов", ["update"])

    def cleanup_cache(self) -> Task:
        directory = download_dir()
        if not cache_dir_is_safe(directory):
            return self._failed_task("Небезопасный каталог кэша: %s" % directory)
        if not self.prepare_root():
            return self._failed_task("Очистка отменена")
        return self._task(
            "Очистка кэша %s" % directory,
            [
                "find",
                directory,
                "-maxdepth",
                "1",
                "-type",
                "f",
                "(",
                "-name",
                "*.deb",
                "-o",
                "-name",
                "*.part",
                ")",
                "-print",
                "-delete",
            ],
        )

    def update_system(self) -> Task:
        if not self.prepare_root():
            return self._failed_task("Обновление системы отменено")
        script = (
            "set -e; "
            "DEBIAN_FRONTEND=noninteractive apt-get update; "
            "DEBIAN_FRONTEND=noninteractive apt-get upgrade -y; "
            "if command -v flatpak >/dev/null 2>&1; then "
            "flatpak update %s -y || true; "
            "fi" % self.flatpak_scope()
        )
        task = self._shell_task("Обновление системы", ["sh", "-c", script])
        return task

    def install_local(self, path: str) -> Task:
        """Установка локального .deb/.rpm/архива — общая для TUI и Text."""
        path = os.path.abspath(os.path.expanduser(path or ""))
        if not os.path.isfile(path):
            return self._failed_task("Файл не найден: %s" % path)
        lower = path.lower()
        if lower.endswith(".deb"):
            flag = "--deb"
        elif lower.endswith(".rpm"):
            flag = "--alien"
        elif lower.endswith((".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2", ".tbz2")):
            flag = "--archive"
        else:
            return self._failed_task(
                "Поддерживаются .deb, .rpm и tar-архивы с init.conf: %s" % os.path.basename(path)
            )
        if not self.prepare_root():
            return self._failed_task("Установка отменена")
        environment = dict(os.environ)
        environment["DEBIAN_FRONTEND"] = "noninteractive"
        return self._task(
            "Установка %s" % os.path.basename(path),
            self._wrap([shutil.which("spi") or "/usr/bin/spi", flag, path], environment),
            env=environment,
        )

    def install_in_container(self, kind: str, package: str) -> Task:
        """Установка пакета Fedora или Arch в контейнер distrobox."""
        package = (package or "").strip()
        if kind not in ("yum", "aur"):
            return self._failed_task("Неизвестный контейнер: %s" % kind)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+:@-]*", package):
            return self._failed_task("Некорректное имя пакета: %s" % package)
        flag = "--yum" if kind == "yum" else "--aur"
        label = "Fedora" if kind == "yum" else "Arch"
        return self._task(
            "Установка %s в контейнер %s" % (package, label),
            [shutil.which("spi") or "/usr/bin/spi", "install", flag, package],
        )

    def update_app(self, app: App) -> Task:
        """Обновление одного пакета из списка найденных обновлений."""
        identifier = (app.identifier or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+:@-]*", identifier):
            return self._failed_task("Некорректное имя пакета: %s" % identifier)
        if app.source == "apt-update":
            if not self.prepare_root():
                return self._failed_task("Обновление отменено")
            return self._apt_task(
                "Обновление %s" % app.name,
                ["apt-get", "install", "-y", "--only-upgrade", identifier],
            )
        if app.source == "flatpak-update":
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", identifier):
                return self._failed_task("Некорректный идентификатор Flatpak: %s" % identifier)
            return self._task(
                "Обновление %s" % app.name,
                ["flatpak", "update", self.flatpak_scope(), "-y", identifier],
            )
        if app.source in ("yum-update", "aur-update"):
            flag = "--yum" if app.source == "yum-update" else "--aur"
            return self._task(
                "Обновление %s" % app.name,
                [shutil.which("spi") or "/usr/bin/spi", "install", flag, identifier],
            )
        return self._failed_task("Неизвестный источник обновления: %s" % app.source)

    @staticmethod
    def repo_url_file() -> str:
        return os.path.join(os.environ.get("SPI_REPO_DIR", "/etc/spi/repo"), "repo.url")

    def repo_url(self) -> str:
        """Адрес списка пакетов SPI, заданный пользователем."""
        env = os.environ.get("SPI_REPO_URL")
        if env:
            return env
        try:
            with open(self.repo_url_file(), "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        return line
        except OSError:
            pass
        return ""

    def set_repo_url(self, url: str) -> Task:
        """Сохраняет адрес списка пакетов; пустая строка сбрасывает его."""
        url = (url or "").strip()
        if url and not re.match(r"^https?://", url):
            return self._failed_task("Адрес должен начинаться с http:// или https://")
        if not self.prepare_root():
            return self._failed_task("Сохранение адреса отменено")
        if not url:
            return self._task(
                "Сброс адреса списка пакетов",
                ["rm", "-f", self.repo_url_file()],
            )
        return self._task(
            "Сохранение адреса списка пакетов",
            [shutil.which("spi") or "/usr/bin/spi", "repo-update", url],
        )

    # -- контейнеры и диагностика ----------------------------------------

    @staticmethod
    def spi_binary() -> str:
        return shutil.which("spi") or "/usr/bin/spi"

    def _spi_task(self, title: str, arguments: Sequence[str]) -> Task:
        return self._task(title, [self.spi_binary()] + list(arguments))

    def container_status(self) -> str:
        """Текст состояния контейнеров для диалога."""
        code, output = run_capture([self.spi_binary(), "container", "list"], timeout=120)
        if not output.strip():
            return "Контейнеры недоступны: %s" % (output.strip() or "нет ответа")
        return output.strip()

    def container_packages(self, kind: str) -> str:
        """Список установленных пакетов контейнера (для справки)."""
        from .gui.catalogue import container_installed

        installed = container_installed(kind)
        if not installed:
            return "В контейнере нет установленных пакетов"
        return "\n".join("%s %s" % (name, version) for name, version in sorted(installed.items()))

    def remove_container_package(self, kind: str, package: str) -> Task:
        package = (package or "").strip()
        if kind not in ("yum", "aur"):
            return self._failed_task("Неизвестный контейнер: %s" % kind)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+:@-]*", package):
            return self._failed_task("Некорректное имя пакета: %s" % package)
        flag = "--yum" if kind == "yum" else "--aur"
        return self._spi_task(
            "Удаление %s из %s" % (package, self.container_label(kind)),
            ["remove", flag, package],
        )

    def container_create(self, kind: str) -> Task:
        return self._spi_task("Создание контейнера %s" % self.container_label(kind),
                              ["container", "create", kind])

    def container_remove(self, kind: str) -> Task:
        return self._spi_task("Удаление контейнера %s" % self.container_label(kind),
                              ["container", "remove", kind])

    def container_update(self, kind: str) -> Task:
        return self._spi_task("Обновление контейнера %s" % self.container_label(kind),
                              ["container", "update", kind])

    @staticmethod
    def container_label(kind: str) -> str:
        return "Fedora" if kind == "yum" else "Arch"

    def drivers_text(self) -> str:
        code, output = run_capture(["bash", self.rdt_path, "list"], timeout=60)
        return output.strip() or "Список драйверов пуст"

    def doctor_text(self) -> str:
        code, output = run_capture([self.spi_binary(), "doctor"], timeout=120)
        return output.strip() or "Диагностика не вернула данных"

    def install_driver(self, kind: str) -> Task:
        if not self.prepare_root():
            return self._failed_task("Установка отменена")
        return self._rdt_task("Установка драйверов %s" % kind, kind)

    # -- сборка команд ----------------------------------------------------

    def _spm_task(self, title: str, arguments: Sequence[str]) -> Task:
        command = ["python3", self.spm_path] + list(arguments)
        return self._task(title, self._wrap(command))

    def _rdt_task(self, title: str, kind: str) -> Task:
        command = ["bash", self.rdt_path, "install", kind]
        return self._task(title, self._wrap(command))

    def _apt_task(self, title: str, command: Sequence[str]) -> Task:
        environment = dict(os.environ)
        environment["DEBIAN_FRONTEND"] = "noninteractive"
        return self._task(title, self._wrap(command, environment), env=environment)

    @staticmethod
    def flatpak_scope() -> str:
        return "--system" if os.geteuid() == 0 else "--user"

    def _flatpak_task(self, title: str, identifier: str, uninstall: bool = False) -> Task:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", identifier or ""):
            return self._failed_task("Некорректный идентификатор Flatpak: %s" % identifier)
        scope = self.flatpak_scope()
        if uninstall:
            command = ["flatpak", "uninstall", scope, "-y", identifier]
        else:
            command = [
                "sh",
                "-c",
                "flatpak remote-add %s --if-not-exists flathub "
                "https://dl.flathub.org/repo/flathub.flatpakrepo >/dev/null 2>&1 || true; "
                "flatpak install %s -y flathub %s" % (scope, scope, identifier),
            ]
        return self._task(title, command)

    def _shell_task(self, title: str, command: Sequence[str]) -> Task:
        return self._task(title, self._wrap(command))

    def _task(self, title: str, command: Sequence[str], env: Optional[Dict[str, str]] = None) -> Task:
        return Task(title, command, env=env).start()

    def _failed_task(self, message: str) -> Task:
        task = Task(message, ["true"])
        task.queue.put(("line", "[!] %s" % message))
        task.returncode = 1
        task.finished = True
        task.started = True
        return task

    def after_task(self, task: Optional[Task], app: Optional[App]) -> None:
        """Обрабатывает результат операции: запоминает установленный пакет."""
        if app is not None and app.source in (SOURCE_YUM, SOURCE_AUR):
            try:
                from .gui.catalogue import invalidate_container_cache

                invalidate_container_cache(app.source)
            except Exception:  # noqa: BLE001 — кэш не критичен
                pass
        if task is None or app is None or self.index is None:
            return
        if task.returncode != 0:
            return
        if app.source != SOURCE_SPI:
            return
        path = self.path_of_downloaded(task.output)
        if not path:
            return
        name = self.deb_package_name(path)
        if name:
            self.index.record(app, name)

    # -- вспомогательное --------------------------------------------------

    def deb_package_name(self, path: str) -> Optional[str]:
        if not path or not os.path.isfile(path):
            return None
        code, output = run_capture(["dpkg-deb", "-f", path, "Package"], timeout=15)
        if code != 0:
            return None
        name = output.strip().splitlines()
        return name[0].strip() if name else None

    def path_of_downloaded(self, lines: Sequence[str]) -> Optional[str]:
        """Ищет путь к deb в выводе spm (загрузка, кэш или установка)."""
        prefixes = ("Файл:", "Использую кэш:", "Установка пакета:")
        for line in lines:
            for prefix in prefixes:
                if not line.startswith(prefix):
                    continue
                candidate = line.split(":", 1)[1].strip()
                # «Использую кэш: /path.deb (флаг --force — скачать заново)»
                if " (" in candidate:
                    candidate = candidate.split(" (", 1)[0].strip()
                if candidate and os.path.isfile(candidate):
                    return candidate
        return None

    def flatpak_ref(self, identifier: str) -> str:
        return identifier

    def cleanup_available(self) -> bool:
        directory = download_dir()
        if not os.path.isdir(directory):
            return False
        try:
            return any(
                name.endswith((".deb", ".part"))
                for name in os.listdir(directory)
            )
        except OSError:
            return False

    def downloaded_files(self) -> List[Tuple[str, int]]:
        directory = download_dir()
        result: List[Tuple[str, int]] = []
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            return result
        for name in names:
            if not name.endswith((".deb", ".part")):
                continue
            path = os.path.join(directory, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            result.append((path, size))
        return result

    def which(self, name: str) -> Optional[str]:
        return shutil.which(name)
