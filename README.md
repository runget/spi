# SPI v3 — System Package Installer

Универсальный установщик пакетов для Debian 13/12, Ubuntu, Linux Mint, ZorinOS
и Runget OS. Основная целевая система — **Debian 13 (trixie)**.
Это форк [SPI 2.0](https://github.com/Kolyadual/spi) от Kolyadual с исправлением
регрессий, ошибок и переработкой опасных мест.

**Версия:** 3.0.4  
**Лицензия:** GNU GPL v3.0 или новее  
**Пакет:** `spi_v3.0.4.deb` (архитектура `all`)

---

## Что нового в v3

### v3.0.4

- В `spi help` добавлен раздел «Обозначения в выводе»: расшифровка каждого
  маркера (`[OK]`, `[!]`, `[..]`, `[?]`, `[x]`, `[i]`) и тегов источника.
- Те же обозначения описаны в README и man-странице.
- Ошибки и предупреждения самого `spi` и `rdt` теперь тоже помечаются `[!]`,
  списки — `[i]`, установка драйверов — `[..]` и `[OK]`.
- Добавлен тест: каждый маркер, встречающийся в выводе, обязан быть описан
  в `spi help`.

### v3.0.3

- В выводе CLI больше нет эмодзи. Вместо них используются текстовые маркеры:
  `[OK]` — успех, `[!]` — ошибка или предупреждение, `[..]` — ход работы,
  `[?]` — поиск, `[x]` — очистка, `[i]` — заголовок списка.
- Добавлена автоматическая проверка: тесты падают, если в исходниках,
  README или списке пакетов появится эмодзи.
- Пакет пересобран, набор тестов проходит на Debian 13.

### v3.0.2

- Полный набор тестов (151 проверка) подтверждён на Debian 13 (trixie).
- Документация и инструкции по сборке переведены на `debian:trixie`.
- Репозиторий проекта опубликован: `https://github.com/runget/spi`.

### v3.0.1

- `spi repo-update` и список драйверов по умолчанию снова используют исходный
  репозиторий Kolyadual, поэтому обновление работает без авторизации.
- Проект перенесён в `https://github.com/runget/spi`.

### Исправленные баги v2

- **Неопределённая функция `check_root`.** В v2 она вызывалась, но отсутствовала,
  из-за чего `install`, `remove` и `update` печатали `command not found`.
  Теперь есть явные проверки root с понятными сообщениями.
- **Несовпадающие пути к репозиторию.** Пакет ставил список в
  `/etc/spi/repo/packages.txt`, а SPM читал `/etc/packages/default/packages.txt`.
  На свежей установке список всегда был пуст. Путь унифицирован.
- **Неверный формат `packages.txt`.** В deb лежал файл формата `NAME=...`, который
  SPM не понимал. Теперь используется документированный формат
  `название|разработчик|описание|url|категория`, а некорректные строки
  отбрасываются с предупреждением.
- **Регрессия с контейнерами.** В v2 убрали автоматическое создание контейнеров,
  но команды `--yum`, `--aur` и `update` продолжали их ожидать. Контейнеры
  создаются лениво — только когда действительно нужны.
- **`sudo` внутри SPM без зависимости.** `spi repo-update` запускал SPM без root
  и не мог записать файл. SPM больше не вызывает sudo: права проверяются явно.
- **Бесполезный sudo при поиске.** `spi search` требовал пароль только чтобы
  прочитать список пакетов. Убрано.
- **Падение без аргумента.** `spm download` и `spm install` без цели вызывали
  `AttributeError: 'NoneType' object has no attribute 'isdigit'`. Теперь — код 2
  и подсказка.
- **Загрузка без проверок.** Не было таймаутов, повторов, проверки размера и
  формата. HTML-страница ошибки могла сохраниться как `.deb`. Теперь загрузка
  атомарная, проверяется magic-заголовок `!<arch>`, частичные файлы удаляются.
- **Ложный успех установки.** `dpkg -i` + `apt-get -f install` могли вернуть
  успех, даже если пакет не установлен. Теперь используется
  `apt-get install ./file.deb` и финальная проверка через `dpkg-query`.
- **Неверный экспорт приложений.** При запуске через sudo distrobox экспортировал
  ярлыки в профиль root. Теперь операции distrobox выполняются от имени
  пользователя, вызвавшего sudo (`SUDO_USER`).
- **Небезопасные архивы.** `init.conf` выполнялся через `source` от root —
  это произвольное выполнение кода. Теперь конфиг разбирается как набор
  `KEY=VALUE`, проверяются `APP_NAME`, `BIN_PATH` и `DESKTOP_FILE`.
- **Удаление ярлыков не там.** v2 искал `.desktop` в `/usr/share/applications`,
  хотя distrobox кладёт их в `~/.local/share/applications`. Исправлено.
- **Драйверы.** `rdt` больше не требует root для `list`, проверяет имена,
  ограничивает скачивание и имеет локальный fallback `drivers.txt`.
- **Мёртвые ссылки.** Slack, Opera, Skype, MAX и Legacy Launcher удалены из
  списка (404/прекращены/HTML вместо deb). Lutris, Pegasus и PortProton
  переведены на стабильные GitHub-release URL, ссылки Google Drive очищены от
  временных токенов.
- **Метаданные deb.** `Architecture: all` вместо `amd64`, корректный
  `Installed-Size`, права `0755` в самом пакете, `conffiles`, `md5sums`,
  copyright, changelog и man-страница.

### Новые возможности

- `spi list [категория]` — список пакетов SPI.
- `spi download <пакет|номер>` — скачать deb без установки.
- `spi downloaded` и `spi cleanup [--yes]` — работа с кэшем.
- `spi version` / `spi --version`.
- `spi install --deb <файл>` — явная установка локального deb.
- `spi install --rpm` — псевдоним `--alien`.
- `spi repo-update [URL]` — обновление списка из произвольного URL.
- `spm --force` — принудительная повторная загрузка.
- Понятные коды возврата и сообщения об ошибках.

---

## Требования

Обязательные зависимости (ставятся автоматически как `Depends`):

- `python3` (3.8+)
- `python3-requests`
- `curl`
- `ca-certificates`

Опциональные бэкенды (`Suggests`, нужны только для соответствующих команд):

- `distrobox` + `podman` (или `docker`) — `--yum`, `--aur`, `run`;
- `flatpak` — `--flatpak`;
- `alien` — `--alien` / `--rpm`.

SPI сам установит отсутствующий бэкенд при первом использовании
(если запущен через sudo).

---

## Установка

```bash
sudo apt-get update
sudo apt-get install -y ./spi_v3.0.4.deb
```

Если `apt-get install ./...` недоступен:

```bash
sudo dpkg -i spi_v3.0.4.deb
sudo apt-get -f install -y
```

Проверка:

```bash
spi version
spi help
spi list
```

### Обновление с v2

```bash
sudo apt-get install -y ./spi_v3.0.4.deb
```

Файлы в `/etc/spi/repo/` объявлены как `conffiles`, поэтому ваш изменённый
список пакетов не будет молча перезаписан (dpkg спросит при конфликте).

### Удаление

```bash
sudo apt-get remove -y spi
sudo apt-get purge -y spi    # также удалит conffiles
```

Кэш `/var/cache/spi/downloads` можно удалить вручную или через
`sudo spi cleanup --yes`.

---

## Быстрый старт

```bash
# Поиск и список
spi search chrome
spi list
spi list games

# Установка из SPI-репозитория
sudo spi install --spi chrome
sudo spi install --spi 1          # по номеру из spi list
sudo spi install --deb ./app.deb  # локальный deb

# APT
sudo spi install --apt htop
sudo spi remove  --apt htop

# Контейнеры (рекомендуется без sudo — используется профиль пользователя)
spi install --yum htop
spi install --aur spotify
spi remove  --yum htop
spi run spotify

# Flatpak (без sudo — в профиль пользователя, с sudo — системно)
spi install --flatpak org.gimp.GIMP
spi remove  --flatpak org.gimp.GIMP

# Драйверы (rdt — отдельная команда для тех же действий)
spi drivers-list
sudo spi install --driver nvidia
rdt list
sudo rdt install nvidia

# Архивы
sudo spi install --archive myapp.tar.xz
sudo spi remove  --archive myapp

# Репозиторий и кэш
sudo spi repo-update
spi download 1
spi downloaded
spi cleanup --yes

# Обновление системы и контейнеров
sudo spi update
```

> **Важно:** `--yum`, `--aur`, `--flatpak` (без sudo) и `run` работают с
> профилем пользователя. Не запускайте их через sudo без необходимости.
> Если sudo всё же использован, SPI выполнит distrobox-операции от имени
> `SUDO_USER`.

---

## Обозначения в выводе

SPI не использует эмодзи. Строки состояния начинаются с текстовых маркеров;
они же перечислены в `spi help`:

| Маркер | Значение |
|--------|----------|
| `[OK]` | Успех: операция выполнена. |
| `[!]` | Ошибка или предупреждение; подробности в той же строке. |
| `[..]` | Выполняется: идёт работа, например исправление зависимостей. |
| `[?]` | Поиск: результаты по запросу. |
| `[x]` | Удаление: файлы кэша, которые будут стёрты. |
| `[i]` | Информация: заголовок списка или таблицы. |

Кроме того, строки операций помечаются источником:
`[APT]`, `[SPI]`, `[DNF]`, `[AUR]`, `[Flatpak]`, `[Archive]`, `[Alien]`.

---

## Репозиторий пакетов

По умолчанию `repo-update` обращается к исходному репозиторию Kolyadual:

```
https://github.com/Kolyadual/spi/releases/download/spi/packages.txt
```

База драйверов по умолчанию также берётся из оригинального репозитория:

```
https://github.com/Kolyadual/spi/releases/download/spi/drivers.txt
```

Оба URL публичные, поэтому `spi repo-update` работает без авторизации.

Собственный репозиторий проекта — `https://github.com/runget/spi` (публичный).
В нём лежат исходники, актуальный `packages.txt` и deb-пакеты. Проверенный
список можно подключить явно:

```bash
sudo spi repo-update --url https://raw.githubusercontent.com/runget/spi/main/packages.txt
```

Чтобы использовать другой список (свой сервер или собственный форк):

```bash
sudo spi repo-update --url https://example.org/spi/packages.txt
# или
sudo SPI_REPO_URL=https://example.org/spi/packages.txt spi repo-update
```

Формат файла:

```
# комментарии разрешены
название|разработчик|описание|https://example.org/app.deb|категория
```

Требования к строкам: минимум 4 поля через `|`, URL начинается с `http://`
или `https://`, имя пакета уникально.

Пути:

- `/etc/spi/repo/packages.txt` — список пакетов;
- `/etc/spi/repo/drivers.txt` — локальный fallback драйверов;
- `/var/cache/spi/downloads` — кэш root;
- `~/.cache/spi/downloads` — кэш обычного пользователя.

Переменные окружения:

- `SPI_REPO_DIR` — каталог репозитория;
- `SPI_DOWNLOAD_DIR` — каталог загрузок;
- `SPI_REPO_URL` — URL списка пакетов;
- `SPI_DRIVER_URL` — URL списка драйверов;
- `SPI_DRIVER_LOCAL` — локальный файл драйверов.

---

## Архивные пакеты

Архив (`.tar`, `.tar.gz`, `.tar.xz`, `.tar.bz2`) должен содержать `init.conf`
в корне или в единственном каталоге верхнего уровня:

```ini
APP_NAME=myapp
BIN_PATH=bin/myapp
DESKTOP_FILE=myapp.desktop
ICON_PATH=myapp.png
```

- `APP_NAME` — только буквы, цифры, `.`, `_`, `+`, `-`; без `/`;
- `BIN_PATH` — относительный путь внутри архива, без `..`;
- `DESKTOP_FILE` и `ICON_PATH` — необязательные относительные пути.

Установка копирует файлы в `/opt/<APP_NAME>`, создаёт символическую ссылку
`/usr/local/bin/<APP_NAME>` и, при наличии, ярлык в меню приложений.
`init.conf` **не исполняется** как shell-скрипт.

---

## Сборка из исходников

Основная целевая система — Debian 13 (trixie). Сборка и тесты выполнялись в
контейнере Debian 13; набор также проходит на Debian 12. Хост-система не
изменялась.

```bash
podman run --rm -it -v "$PWD:/src:Z" -w /src debian:trixie bash -lc '
  apt-get update &&
  apt-get install -y --no-install-recommends dpkg-dev gzip coreutils findutils &&
  ./build.sh
'
```

Результат: `spi_v3.0.4.deb` в корне проекта.

Полный набор проверок (shellcheck, py_compile, lintian, функциональные тесты):

```bash
podman run --rm -it -v "$PWD:/src:Z" -w /src debian:trixie bash -lc '
  apt-get update &&
  apt-get install -y --no-install-recommends \
    dpkg-dev gzip coreutils findutils python3 python3-requests curl \
    ca-certificates shellcheck lintian sudo tar xz-utils &&
  ./tests/smoke.sh
'
```

Контейнер после сборки удаляется; на хосте остаются только исходники и
собранный deb.

---

## Структура репозитория

```
src/spi              основной CLI
src/spm              менеджер репозитория и загрузчик deb
src/rdt              менеджер драйверов
packages.txt         список пакетов SPI
drivers.txt          список драйверов
packaging/           control, postinst, conffiles, changelog, copyright, man (spi.1, rdt.1)
build.sh             сборка deb
tests/smoke.sh       функциональные тесты в контейнере
README.md
CHANGELOG.md
LICENSE
```

---

## Ограничения

- Установка `.deb` и APT поддерживается только в Debian-подобных системах.
- Для `--yum`/`--aur` нужен distrobox и podman/docker; первое создание
  контейнера и сборка `yay` занимают время и требуют сети.
- Список пакетов — это сторонние URL. Они могут меняться или истекать;
  SPI проверяет формат скачанного файла, но не подписывает пакеты.
- `spi update` выполняет полное обновление APT, Flatpak и существующих
  контейнеров — запускайте осознанно.

---

## Безопасность

- Аргументы имён пакетов валидируются, чтобы исключить подстановку опций
  (`--`, проверка допустимых символов).
- `init.conf` не исполняется.
- Загрузки ограничены по времени, проверяются на формат deb и пишутся
  атомарно.
- SPM не вызывает sudo автоматически; права запрашиваются у пользователя.

---

## Лицензия и авторство

SPI v2.0 и ранее: **Kolyadual** (2025), GNU GPL v3.0.  
Изменения v3: **parovozvless**, **kirilldual0987** (2026).

Это модифицированная версия; изменения перечислены в `CHANGELOG.md`.
Полный текст лицензии — в файле `LICENSE` и
`/usr/share/common-licenses/GPL-3` после установки.
