# Changelog

Все заметные изменения проекта SPI. Формат основан на Keep a Changelog,
версии — semver.

## [3.0.3] — 2026-11-28

### Изменено

- Из вывода CLI убраны эмодзи. Отметка успеха (U+2705) заменена на `[OK]`,
  крестик (U+274C) и знак предупреждения (U+26A0) — на `[!]`, циклические
  стрелки (U+1F504) — на `[..]`, лупа (U+1F50D) — на `[?]`, корзина
  (U+1F5D1) — на `[x]`, посылка (U+1F4E6) — на `[i]`.
- В `tests/smoke.sh` добавлена проверка, что в исходниках, README, CHANGELOG
  и `packages.txt` нет эмодзи.
- Версия пакета поднята до 3.0.3.

## [3.0.2] — 2026-11-28

### Изменено

- Полный набор тестов подтверждён на Debian 13 (trixie): 151 проверка.
- Документация: Debian 13 указан основной целевой системой, инструкции по
  сборке и тестам используют образ `debian:trixie`.
- Репозиторий `https://github.com/runget/spi` сделан публичным; актуальный
  `packages.txt` доступен по обычному HTTPS из ветки `main`.

## [3.0.1] — 2026-11-28

### Исправлено

- `spi repo-update` и база драйверов по умолчанию снова смотрят на исходный
  репозиторий Kolyadual (`Kolyadual/spi` release assets), а не на приватный
  репозиторий v3. Обновление работает без авторизации.
- Homepage, User-Agent и документация обновлены под новый адрес
  `https://github.com/runget/spi`.

## [3.0] — 2026-11-28

Форк SPI 2.0 (Kolyadual). Цель — исправление регрессий, багов и опасных
поведений без изменения назначения программы.

### Исправлено

- `check_root` вызывался, но не был объявлен — `install`, `remove`, `update`
  падали с `command not found`.
- SPM читал `/etc/packages/default/packages.txt`, а пакет ставил файл в
  `/etc/spi/repo/packages.txt`; путь унифицирован.
- Поставляемый `packages.txt` был в формате `NAME=...` и не разбирался SPM;
  заменён на формат `name|developer|description|url|category`.
- В v2 удалили вызов `check_containers`, из-за чего `--yum`, `--aur` и `update`
  не работали на чистой системе; добавлено ленивое создание контейнеров.
- `spi repo-update` запускал SPM без root, `spm` использовал `sudo` без
  зависимости `sudo`; теперь права проверяются явно, sudo внутри SPM убран.
- `spm search` больше не требует sudo.
- `spm download`/`install` без аргумента больше не вызывают `AttributeError`.
- Загрузка deb: добавлены таймауты, retry, ограничение размера, атомарная
  запись, проверка magic `!<arch>` и удаление `.part` при ошибке.
- Установка deb: `apt-get install ./file.deb` и проверка `dpkg-query` вместо
  ложного успеха после `apt-get -f install`.
- Distrobox-операции выполняются от имени `SUDO_USER`, а не root.
- `init.conf` разбирается без `source`; проверяются `APP_NAME`, `BIN_PATH`,
  `DESKTOP_FILE`, запрещены абсолютные пути и `..`.
- Копирование архивов включает скрытые файлы (`cp -a base/.`).
- Удаление экспортированных ярлыков теперь смотрит в `~/.local/share/applications`
  и `~/.local/bin`.
- `rdt list` не требует root; добавлены валидация имён, fallback на локальный
  `drivers.txt`, проверка загруженной базы.
- Удалены нерабочие URL: Slack, Opera, Skype, MAX, Legacy Launcher.
- Lutris, Pegasus Frontend и PortProton переведены на стабильные
  GitHub-release ссылки; Google Drive ссылки очищены от временных параметров.
- Исправлены несоответствия версий (`2.0runget2.0`, `v2.0Off`) и опечатка в
  справке (`drivers-list # Поиск пакетов`).

### Добавлено

- Команды `spi list`, `spi download`, `spi downloaded`, `spi cleanup`,
  `spi version`.
- Алиасы `--deb` и `--rpm`.
- `spi repo-update [URL]`, `SPI_REPO_URL`, `SPI_DRIVER_URL`,
  `SPI_REPO_DIR`, `SPI_DOWNLOAD_DIR`.
- `spm --force`, `spm update --url`, `spm cleanup --yes`.
- `Suggests` для опциональных бэкендов; базовый пакет больше не тянет
  distrobox/podman/flatpak/alien автоматически.
- `conffiles`, `md5sums`, `/usr/share/doc/spi/copyright`, changelog,
  man-страница `spi.1`, README в составе пакета.
- `Architecture: all`, корректный `Installed-Size`, права `0755` внутри deb.
- Функциональные тесты `tests/smoke.sh` для запуска в контейнере.

### Изменено

- `spi update` обновляет только существующие контейнеры и не падает без
  flatpak/distrobox.
- Все изменяющие команды возвращают осмысленные коды и сообщения.
- Имена пакетов валидируются, чтобы исключить option injection.
- Обновление списка пакетов стало атомарным и валидирует каждую строку.

## [2.0] — 2025 (Kolyadual)

- Добавлены `--driver`, `drivers-list`, `rdt`.
- Удалён автоматический вызов создания контейнеров (регрессия).
- Обновлена справка и версия.

## [1.0] — 2025 (Kolyadual)

- Первый выпуск: APT, SPI, DNF, AUR, Flatpak, архивы, distrobox.
