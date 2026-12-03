"""Выполнение системных операций в графическом режиме.

Операции идут в отдельном потоке, чтобы окно не замирало. Вывод команды
построчно передаётся в интерфейс через GLib.idle_add, поэтому обновление
безопасно делать прямо из обработчика.
"""

from __future__ import annotations

import os
import queue
import signal
import subprocess
import threading
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from gi.repository import GLib

from ..util import has_command


class Operation:
    """Одна запущенная операция."""

    def __init__(self, title: str, argv: Sequence[str], privileged: bool = False):
        self.title = title
        self.argv = list(argv)
        self.privileged = privileged
        self.lines: List[str] = []
        self.returncode: Optional[int] = None
        self.finished = False
        self.cancelled = False
        self.error = ""

    def ok(self) -> bool:
        return self.returncode == 0


class OperationRunner:
    """Запускает операции в фоне и сообщает о ходе."""

    def __init__(
        self,
        on_line: Optional[Callable[[Operation, str], None]] = None,
        on_done: Optional[Callable[[Operation], None]] = None,
    ):
        self.on_line = on_line
        self.on_done = on_done
        self.current: Optional[Operation] = None
        self._thread: Optional[threading.Thread] = None
        self._process: Optional[subprocess.Popen] = None
        self._queue: "queue.Queue[Tuple[str, object]]" = queue.Queue()

    # -- права ------------------------------------------------------------

    @staticmethod
    def can_privilege() -> bool:
        if os.geteuid() == 0:
            return True
        return has_command("pkexec") or has_command("sudo")

    @staticmethod
    def privilege_hint() -> str:
        if os.geteuid() == 0:
            return ""
        if has_command("pkexec"):
            return "Запрос прав root будет подтверждён системным диалогом."
        if has_command("sudo"):
            return ("sudo без терминала требует кэша прав: выполните "
                    "`sudo -v` в терминале, затем повторите действие.")
        return "Для этой операции нужны права root. Запустите программу от root."

    @staticmethod
    def _with_env(argv: Sequence[str]) -> List[str]:
        """Команда с неинтерактивным фронтендом debconf.

        sudo по умолчанию сбрасывает окружение, pkexec — целиком, поэтому
        переменную нужно передать внутри команды, а не в env процесса.
        """
        return ["env", "DEBIAN_FRONTEND=noninteractive"] + list(argv)

    def wrap(self, argv: Sequence[str], privileged: bool) -> Optional[List[str]]:
        """Оборачивает команду в механизм повышения прав."""
        argv = list(argv)
        if not privileged:
            return argv
        if os.geteuid() == 0:
            return self._with_env(argv)
        if has_command("pkexec"):
            return ["pkexec"] + self._with_env(argv)
        if has_command("sudo"):
            return ["sudo", "-n"] + self._with_env(argv)
        return None

    # -- запуск -----------------------------------------------------------

    def start(
        self,
        title: str,
        argv: Sequence[str],
        privileged: bool = False,
        env: Optional[Dict[str, str]] = None,
    ) -> Optional[Operation]:
        if self.current is not None and not self.current.finished:
            return None
        command = self.wrap(argv, privileged)
        if command is None:
            operation = Operation(title, argv, privileged)
            operation.finished = True
            operation.error = self.privilege_hint()
            operation.returncode = 1
            self.current = operation
            if self.on_done:
                GLib.idle_add(self.on_done, operation)
            return operation

        operation = Operation(title, command, privileged)
        self.current = operation
        event_queue: "queue.Queue[Tuple[str, object]]" = queue.Queue()
        self._queue = event_queue
        self._thread = threading.Thread(
            target=self._run,
            args=(operation, command, env, event_queue),
            name="spi-store-op",
            daemon=True,
        )
        self._thread.start()
        return operation

    def _run(
        self,
        operation: Operation,
        command: List[str],
        env: Optional[Dict[str, str]],
        event_queue: "queue.Queue[Tuple[str, object]]",
    ) -> None:
        environment = dict(os.environ)
        if env:
            environment.update(env)
        environment.setdefault("DEBIAN_FRONTEND", "noninteractive")
        try:
            self._process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=environment,
                start_new_session=True,
            )
        except OSError as exc:
            operation.error = str(exc)
            operation.returncode = 127
            operation.finished = True
            event_queue.put(("done", operation))
            return
        try:
            self._pump(operation, event_queue)
            operation.returncode = self._process.wait()
        except Exception as exc:  # pragma: no cover - защитный код
            operation.error = str(exc)
            operation.returncode = 1
        operation.finished = True
        event_queue.put(("done", operation))

    def _pump(self, operation: Operation, event_queue: "queue.Queue[Tuple[str, object]]") -> None:
        stream = self._process.stdout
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
                line = buffer[:position].rstrip()
                buffer = buffer[position + len(separator):]
                if line:
                    operation.lines.append(line)
                    event_queue.put(("line", line))
        if buffer.strip():
            line = buffer.strip()
            operation.lines.append(line)
            event_queue.put(("line", line))

    # -- опрос ------------------------------------------------------------

    def poll(self) -> None:
        """Раздаёт накопленные события в главный поток GTK."""
        while True:
            try:
                kind, payload = self._queue.get_nowait()
            except queue.Empty:
                break
            if kind == "line":
                if self.on_line:
                    self.on_line(self.current, str(payload))
            elif kind == "done":
                operation = payload
                if self.on_done:
                    self.on_done(operation)

    @staticmethod
    def _signal_group(process: subprocess.Popen, sig: int) -> None:
        """Сигнал всей группе: sudo/pkexec оставляют дочерние процессы."""
        try:
            os.killpg(os.getpgid(process.pid), sig)
        except (OSError, ProcessLookupError):
            try:
                process.send_signal(sig)
            except OSError:
                pass

    def _kill_after(self, process: subprocess.Popen, timeout: float = 3.0) -> None:
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._signal_group(process, signal.SIGKILL)

    def cancel(self) -> None:
        """Останавливает текущую операцию: SIGTERM, затем SIGKILL группе."""
        operation = self.current
        if operation is None or operation.finished:
            return
        operation.cancelled = True
        process = self._process
        if process is None:
            return
        self._signal_group(process, signal.SIGTERM)
        threading.Thread(
            target=self._kill_after, args=(process,), name="spi-store-kill", daemon=True
        ).start()
