# Как участвовать в разработке SPI

## Сборка и проверка

Всё собирается и тестируется на Debian 13 (trixie) от root:

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
    dpkg-dev gzip coreutils findutils python3 python3-requests curl \
    ca-certificates python3-gi gir1.2-gtk-3.0 xvfb \
    shellcheck lintian sudo tar xz-utils desktop-file-utils

./build.sh /tmp/spi-dist
sudo apt-get install -y /tmp/spi-dist/*.deb
sudo bash tests/smoke.sh
```

`tests/smoke.sh` собирает пакет ещё раз, ставит его и в конце удаляет,
поэтому запускать нужно на одноразовой машине или в контейнере. То же
самое делает CI (`.github/workflows/ci.yml`) на каждый push и pull request.

Отдельная проверка:

```bash
python3 tests/regressions.py <имя>   # список имён — без аргументов
```

## Правила изменений

- Один фикс или функция — один коммит с понятным сообщением
  (`fix(store): …`, `feat(cli): …`, `chore(release): …`).
- На каждое исправление — регрессионный тест в `tests/regressions.py` или
  проверка в `tests/smoke.sh`.
- Пользовательские сообщения и документация — по-русски; код и имена —
  по-английски, как в окружающих файлах.
- Не добавляйте в репозиторий собранные `.deb` и `__pycache__` — они в
  `.gitignore`.
- Версия хранится в пяти файлах; `build.sh` проверяет их совпадение с
  `packaging/control`. При выпуске обновите также `CHANGELOG.md`,
  `packaging/changelog`, `README.md` и `RELEASE-NOTES.md`.

## Безопасность

Не публикуйте уязвимости в issues — см. [SECURITY.md](SECURITY.md).
