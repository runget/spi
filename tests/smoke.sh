#!/usr/bin/env bash
# Functional smoke tests for SPI v3. Must run as root inside a Debian-like
# disposable container. The host system is not touched.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

if [ "$(id -u)" -ne 0 ]; then
    echo "Запустите тесты от root внутри контейнера." >&2
    exit 1
fi

PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); printf '  ok   %s\n' "$*"; }
fail() { FAIL=$((FAIL + 1)); printf '  FAIL %s\n' "$*"; }

WORK="$(mktemp -d /tmp/spi-smoke.XXXXXX)"
chmod 0755 "$WORK"
OUT="$WORK/stdout"
ERR="$WORK/stderr"
RC=0

run() {
    : >"$OUT"
    : >"$ERR"
    "$@" >"$OUT" 2>"$ERR" </dev/null
    RC=$?
}

check_rc() {
    local desc="$1" want="$2"
    shift 2
    run "$@"
    if [ "$RC" -eq "$want" ]; then
        ok "$desc"
    else
        fail "$desc (rc=$RC, ожидался $want)"
        sed -n '1,12p' "$OUT" "$ERR" 2>/dev/null | sed 's/^/       /'
    fi
}

assert_contains() {
    local desc="$1" needle="$2"
    if grep -Fq -- "$needle" "$OUT" "$ERR" 2>/dev/null; then
        ok "$desc"
    else
        fail "$desc (не найдено: $needle)"
        sed -n '1,12p' "$OUT" "$ERR" 2>/dev/null | sed 's/^/       /'
    fi
}

assert_not_contains() {
    local desc="$1" needle="$2"
    if grep -Fq -- "$needle" "$OUT" "$ERR" 2>/dev/null; then
        fail "$desc (неожиданно найдено: $needle)"
    else
        ok "$desc"
    fi
}

assert_file() {
    local desc="$1" path="$2"
    if [ -f "$path" ]; then ok "$desc"; else fail "$desc (нет файла $path)"; fi
}

assert_file_contains() {
    local desc="$1" needle="$2" path="$3"
    if [ ! -f "$path" ]; then
        fail "$desc (нет файла $path)"
    elif grep -Fq -- "$needle" "$path"; then
        ok "$desc"
    else
        fail "$desc (не найдено '$needle' в $path)"
        sed -n '1,12p' "$path" 2>/dev/null | sed 's/^/       /'
    fi
}

assert_no_file() {
    local desc="$1" path="$2"
    if [ ! -e "$path" ]; then ok "$desc"; else fail "$desc (файл существует: $path)"; fi
}

assert_eq() {
    local desc="$1" got="$2" want="$3"
    if [ "$got" = "$want" ]; then ok "$desc"; else fail "$desc (got='$got', want='$want')"; fi
}

assert_log_contains() {
    local desc="$1" needle="$2"
    if grep -Fq -- "$needle" "$FAKE_LOG" 2>/dev/null; then
        ok "$desc"
    else
        fail "$desc (не найдено в fake.log: $needle)"
        sed -n '1,45p' "$FAKE_LOG" 2>/dev/null | sed 's/^/       /'
    fi
}

assert_log_not_contains() {
    local desc="$1" needle="$2"
    if grep -Fq -- "$needle" "$FAKE_LOG" 2>/dev/null; then
        fail "$desc (неожиданно найдено в fake.log: $needle)"
    else
        ok "$desc"
    fi
}

echo "== Сборка пакета =="
check_rc "build.sh" 0 ./build.sh "$WORK/dist"
VERSION="$(awk '/^Version:/{print $2; exit}' packaging/control)"
# Версия для человека — «v4», версия пакета — «4».
DISPLAY_VERSION="v${VERSION}"
DEB="$WORK/dist/spi_v${VERSION}.deb"
assert_file "deb собран" "$DEB"
if [ ! -f "$DEB" ]; then
    echo "Сборка не удалась, дальнейшие тесты невозможны." >&2
    exit 1
fi

echo "== Установка пакета =="
check_rc "apt-get install ./spi_v${VERSION}.deb" 0 \
    apt-get install -y --reinstall --no-install-recommends \
    -o Dpkg::Options::="--force-confnew" -o Dpkg::Options::="--force-confmiss" "$DEB"
# A prior SPI run may have rewritten the conffiles (repo-update). Reset them to
# the content bundled in the package so the checks below are deterministic.
dpkg-deb --fsys-tarfile "$DEB" | tar -xO ./etc/spi/repo/packages.txt > /etc/spi/repo/packages.txt
dpkg-deb --fsys-tarfile "$DEB" | tar -xO ./etc/spi/repo/drivers.txt > /etc/spi/repo/drivers.txt
assert_eq "статус пакета установлен" \
    "$(dpkg-query -W -f='${Status}' spi 2>/dev/null)" "install ok installed"
assert_eq "архитектура all" "$(dpkg-deb -f "$DEB" Architecture)" "all"
assert_eq "версия ${VERSION}" "$(dpkg-deb -f "$DEB" Version)" "$VERSION"
assert_eq "права /usr/bin/spi" "$(stat -c %a /usr/bin/spi)" "755"
assert_eq "права /usr/share/spi/spm" "$(stat -c %a /usr/share/spi/spm)" "755"
dpkg-deb -e "$DEB" "$WORK/ctrl"
assert_file "conffiles извлечён" "$WORK/ctrl/conffiles"
assert_file "md5sums извлечён" "$WORK/ctrl/md5sums"
gzip -t /usr/share/doc/spi/changelog.gz
ok "changelog.gz корректен"
gzip -t /usr/share/man/man1/spi.1.gz
ok "man-страница корректна"
gzip -t /usr/share/man/man1/rdt.1.gz
ok "man-страница rdt корректна"

echo "== Базовый CLI =="
check_rc "spi version" 0 spi version
assert_contains "версия ${DISPLAY_VERSION}" "SPI ${DISPLAY_VERSION}"
check_rc "spi --version" 0 spi --version
assert_contains "spi --version содержит ${DISPLAY_VERSION}" "SPI ${DISPLAY_VERSION}"
check_rc "spi help" 0 spi help
assert_contains "help содержит install" "install --apt"
assert_contains "help содержит раздел обозначений" "Обозначения в выводе"
for marker in "[OK]" "[!]" "[..]" "[?]" "[x]" "[i]"; do
    assert_contains "help описывает $marker" "$marker"
done
assert_contains "help описывает теги источника" "[APT] [SPI] [DNF] [AUR] [Flatpak] [Archive]"
check_rc "spi list" 0 spi list
assert_contains "list содержит chrome" "chrome"
check_rc "spi list games" 0 spi list games
assert_contains "list games содержит lutris" "lutris"
assert_contains "нумерация сохраняется при фильтре" "5. pegasus-fe"
check_rc "spi list --category" 0 spi list --category games
assert_contains "list --category содержит lutris" "lutris"
check_rc "spi list --category=" 0 spi list --category=games
assert_contains "list --category= содержит lutris" "lutris"
check_rc "spi list с неизвестной опцией" 2 spi list --bogus
check_rc "spi search chrome" 0 spi search chrome
assert_contains "поиск нашёл chrome" "chrome"
check_rc "spi search с опцией отклонён" 1 spi search -x
check_rc "spi install без типа" 2 spi install
check_rc "spi install без цели" 2 spi install --apt
check_rc "spi remove без цели" 2 spi remove --apt
check_rc "spi run без программы" 2 spi run
check_rc "spi run --help" 0 spi run --help
assert_contains "справка run" "использование: spi run"
check_rc "неизвестная команда" 2 spi nosuchcommand
check_rc "запрет option injection" 2 spi install --apt -y
assert_contains "сообщение о некорректном имени" "некорректн"
check_rc "spi install --spi --version отклонён" 2 spi install --spi --version
check_rc "spi download --version отклонён" 1 spi download --version
assert_not_contains "версия SPM не печатается" "SPM 4."
check_rc "spi run локальной команды" 0 spi run true

echo "== SPM и локальный репозиторий =="
PORT=18765
SRV="$WORK/srv"
REPO="$WORK/repo"
DL="$WORK/downloads"
USERDL="$WORK/userdl"
mkdir -p "$SRV" "$REPO" "$DL" "$USERDL" "$WORK/dummy/DEBIAN" "$WORK/dummy/usr/share/spi-test"

cat >"$WORK/dummy/DEBIAN/control" <<'EOF'
Package: spi-test
Version: 1.0
Architecture: all
Maintainer: Test <test@example.com>
Description: SPI smoke test package
EOF
printf 'ok\n' >"$WORK/dummy/usr/share/spi-test/ok"
dpkg-deb --root-owner-group --build "$WORK/dummy" "$WORK/dummy/spi-test_1.0_all.deb" >/dev/null
cp "$WORK/dummy/spi-test_1.0_all.deb" "$SRV/"
printf '<html>not a deb</html>\n' >"$SRV/bad.deb"

cat >"$SRV/packages.txt" <<EOF
# test repository
good|Test|Installable test package|http://127.0.0.1:$PORT/spi-test_1.0_all.deb|test
bad|Test|HTML masquerading as deb|http://127.0.0.1:$PORT/bad.deb|test
missing|Test|Missing file|http://127.0.0.1:$PORT/missing.deb|test
EOF
printf '<html>broken list</html>\n' >"$SRV/invalid.txt"

( cd "$SRV" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 ) >"$WORK/http.log" 2>&1 &
HTTP_PID=$!
cleanup() {
    [ -n "${HTTP_PID:-}" ] && kill "$HTTP_PID" 2>/dev/null || true
}
trap cleanup EXIT

for _ in $(seq 1 50); do
    curl -fsS "http://127.0.0.1:$PORT/packages.txt" >/dev/null 2>&1 && break
    sleep 0.1
done

check_rc "spm update из локального URL" 0 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm update \
    --url "http://127.0.0.1:$PORT/packages.txt"
assert_file "packages.txt записан" "$REPO/packages.txt"
assert_file "repo.url сохранён" "$REPO/repo.url"
check_rc "spm update URL позиционно" 0 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm update \
    "http://127.0.0.1:$PORT/packages.txt"

check_rc "spm list с кастомным репозиторием" 0 \
    env SPI_REPO_DIR="$REPO" python3 /usr/share/spi/spm list
assert_contains "список содержит good" "good"

check_rc "spm search" 0 \
    env SPI_REPO_DIR="$REPO" python3 /usr/share/spi/spm search good
assert_contains "поиск SPM нашёл пакет" "good"

check_rc "spm download" 0 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm download good
GOOD_DEB="$(find "$DL" -maxdepth 1 -name '*.deb' -print -quit)"
assert_file "deb скачан" "$GOOD_DEB"
assert_eq "скачанный файл является deb" "$(head -c 8 "$GOOD_DEB" 2>/dev/null)" "!<arch>"
check_rc "повторная загрузка из кэша" 0 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm download good
assert_contains "использован кэш" "Использую кэш"
check_rc "загрузка по номеру" 0 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm download 1
assert_file "пакет по номеру доступен" "$(find "$DL" -maxdepth 1 -name '*.deb' -print -quit)"
check_rc "загрузка с --force" 0 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm download --force good
assert_not_contains "кэш не использован при --force" "Использую кэш"

check_rc "HTML не принимается как deb" 1 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm download bad
assert_no_file "битый deb не сохранён" "$DL/bad.deb"
assert_no_file "part-файл удалён" "$DL/bad.deb.part"
assert_eq "не осталось .part после ошибки" "$(find "$DL" -name '*.part' | wc -l)" "0"

check_rc "404 обрабатывается" 1 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm download missing
assert_no_file "отсутствующий deb не сохранён" "$DL/missing.deb"
assert_eq "не осталось .part после 404" "$(find "$DL" -name '*.part' | wc -l)" "0"

check_rc "spm install из локального репозитория" 0 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm install good
assert_contains "spi-test установлен" "установлен"
check_rc "spi remove --apt" 0 spi remove --apt spi-test
check_rc "spi install --deb" 0 spi install --deb "$WORK/dummy/spi-test_1.0_all.deb"
check_rc "пакет spi-test установлен" 0 dpkg-query -W -f='${Status}' spi-test
check_rc "spi remove --spi (alias apt)" 0 spi remove --spi spi-test
check_rc "spi install --spi good" 0 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" spi install --spi good
check_rc "spi remove --apt spi-test (2)" 0 spi remove --apt spi-test
check_rc "spi install --apt coreutils" 0 spi install --apt coreutils

check_rc "spm без аргумента не падает" 2 python3 /usr/share/spi/spm download
assert_not_contains "нет traceback" "Traceback"
check_rc "spm install без цели" 2 python3 /usr/share/spi/spm install
check_rc "spm неизвестное действие" 2 python3 /usr/share/spi/spm bogus
check_rc "spm list без файла" 1 env SPI_REPO_DIR="$WORK/norepo" python3 /usr/share/spi/spm list
assert_contains "подсказка repo-update" "repo-update"

check_rc "spi repo-update --url" 0 \
    env SPI_REPO_DIR="$REPO" spi repo-update --url "http://127.0.0.1:$PORT/packages.txt"
check_rc "spi repo-update без URL (env)" 0 \
    env SPI_REPO_DIR="$REPO" SPI_REPO_URL="http://127.0.0.1:$PORT/packages.txt" spi repo-update
check_rc "spi list с SPI_REPO_DIR" 0 env SPI_REPO_DIR="$REPO" spi list
check_rc "repo-update --url= пустой отклонён" 2 \
    env SPI_REPO_DIR="$WORK/norepo2" spi repo-update --url=
assert_contains "подсказка про --url" "spi repo-update --url"
check_rc "spi download по номеру" 0 \
    env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$DL" spi download 1
assert_file "spi download сохранил пакет" "$(find "$DL" -maxdepth 1 -name '*.deb' -print -quit)"

check_rc "невалидный список не ломает старый" 1 \
    env SPI_REPO_DIR="$REPO" python3 /usr/share/spi/spm update --url "http://127.0.0.1:$PORT/invalid.txt"

check_rc "spm downloaded" 0 env SPI_DOWNLOAD_DIR="$DL" python3 /usr/share/spi/spm downloaded
check_rc "spi cleanup без TTY" 1 env SPI_DOWNLOAD_DIR="$DL" spi cleanup
assert_contains "подсказка --yes" "--yes"
check_rc "spi cleanup --yes" 0 env SPI_DOWNLOAD_DIR="$DL" spi cleanup --yes
assert_no_file "кэш очищен" "$GOOD_DEB"
check_rc "spi cleanup с лишним аргументом отклонён" 2 \
    env SPI_DOWNLOAD_DIR="$DL" spi cleanup --force
assert_contains "cleanup: сообщение о параметре" "неизвестный параметр"
check_rc "spi cleanup --yes с лишним аргументом отклонён" 2 \
    env SPI_DOWNLOAD_DIR="$DL" spi cleanup --yes extra
check_rc "cleanup не чистит системный каталог" 1 \
    env SPI_DOWNLOAD_DIR=/etc spi cleanup --yes
assert_contains "cleanup: небезопасный каталог" "Небезопасный каталог кэша"

echo "== SPI Store =="
STORE_STATE="$WORK/store-state"
mkdir -p "$STORE_STATE"
STORE_ENV="SPI_REPO_DIR=$REPO SPI_DOWNLOAD_DIR=$DL SPI_STORE_STATE_DIR=$STORE_STATE"

check_rc "spi store --help" 0 spi store --help
assert_contains "справка магазина" "SPI Store"
assert_contains "справка упоминает графический режим" "графический"
check_rc "spi store tui --help" 0 spi store tui --help
check_rc "spi store list" 0 env $STORE_ENV spi store list --source spi --no-apt --no-flatpak
assert_contains "подкоманда list работает" "good"
check_rc "spi store json" 0 env $STORE_ENV spi store json --source spi --no-apt --no-flatpak
assert_contains "подкоманда json работает" "\"name\""
check_rc "spi store search" 0 env $STORE_ENV spi store search good --source spi --no-apt --no-flatpak
assert_contains "подкоманда search работает" "good"
check_rc "без дисплея магазин объясняет fallback" 1 env $STORE_ENV spi store
assert_contains "подсказка про tui" "spi store tui"
assert_file "desktop-файл магазина установлен" "/usr/share/applications/org.runget.spi.Store.desktop"
assert_file "иконка приложения установлена" "/usr/share/icons/hicolor/scalable/apps/org.runget.spi.Store.svg"
if command -v desktop-file-validate >/dev/null 2>&1; then
    check_rc "desktop-файл валиден" 0 desktop-file-validate /usr/share/applications/org.runget.spi.Store.desktop
else
    echo "  skip проверка desktop-файла (нет desktop-file-validate)"
fi
check_rc "графический модуль импортируется" 0 python3 -c \
    "import sys; sys.path.insert(0, '/usr/share/spi'); import spi_store.gui.window"
check_rc "GUI покрывает установку из других дистрибутивов" 0 python3 -c "
import sys
sys.path.insert(0, '/usr/share/spi')
from spi_store.gui import commands
op = commands.container_install('yum', 'htop')
assert op.argv[-2:] == ['--yum', 'htop'], op.argv
op = commands.container_install('aur', 'yay')
assert op.argv[-2:] == ['--aur', 'yay'], op.argv
assert commands.container_create('yum') is not None
assert commands.container_create('aur') is not None
assert commands.container_search('aur', 'x') is not None
"
check_rc "GUI умеет настройки и запуск с аргументами" 0 python3 -c "
import sys
sys.path.insert(0, '/usr/share/spi')
from spi_store.gui import commands
op = commands.set_repo_url('https://example.org/packages.txt')
assert op is not None and 'repo-update' in op.argv
assert commands.run_program('x', ['--flag']).argv[-1] == '--flag'
assert commands.downloaded_files() is not None
"
check_rc "GUI покрывает все операции SPI" 0 python3 -c "
import sys
sys.path.insert(0, '/usr/share/spi')
from spi_store.gui import commands
from spi_store.model import App
need = []
for flag in ('--deb', '--alien', '--archive', '--yum', '--aur', '--flatpak', '--driver', '--apt'):
    if flag not in open('/usr/share/spi/spi_store/gui/commands.py').read():
        need.append(flag)
assert not need, 'нет операций: ' + ','.join(need)
ops = [commands.install_app(App(name='x', source='apt', identifier='x')),
       commands.remove_app(App(name='x', source='apt', identifier='x')),
       commands.download_app(App(name='x', source='spi', identifier='x')),
       commands.update_repo(), commands.update_system(),
       commands.cleanup_cache(), commands.run_program('x'),
       commands.remove_archive_app('x'), commands.install_driver('nvidia')]
assert all(op.argv for op in ops)
assert commands.install_local_file('/tmp/a.deb') is not None
assert commands.install_local_file('/tmp/a.rpm') is not None
assert commands.install_local_file('/tmp/a.tar.gz') is not None
assert commands.install_local_file('/tmp/a.txt') is None
"
check_rc "модуль иконок импортируется" 0 python3 -c \
    "import sys; sys.path.insert(0, '/usr/share/spi'); import spi_store.gui.icons"
check_rc "spi store --version" 0 spi store --version
assert_contains "версия магазина" "${DISPLAY_VERSION}"
assert_contains "метка сборки магазина" "${DISPLAY_VERSION}"
check_rc "spi-store доступен в PATH" 0 spi-store --version
assert_eq "spi-store — симлинк на /usr/share/spi/store" \
    "$(readlink -f /usr/bin/spi-store)" "/usr/share/spi/store"
assert_file "точка входа магазина установлена" "/usr/share/spi/store"
assert_file "модули магазина установлены" "/usr/share/spi/spi_store/cli.py"
assert_file "man-страница магазина" "/usr/share/man/man1/spi-store.1.gz"

check_rc "spi store --list" 0 env $STORE_ENV spi store --list --source spi --no-apt --no-flatpak
assert_contains "каталог содержит good" "good"
check_rc "spi store --list --category" 0 env $STORE_ENV spi store --list --source spi --category test --no-apt --no-flatpak
assert_contains "фильтр по категории работает" "good"
check_rc "spi store --search" 0 env $STORE_ENV spi store --search good --source spi --no-apt --no-flatpak
assert_contains "поиск в магазине нашёл пакет" "good"
check_rc "spi store --json" 0 env $STORE_ENV spi store --json --source spi --no-apt --no-flatpak
assert_contains "json содержит имя пакета" "\"name\": \"good\""
check_rc "spi store search без совпадений" 0 env $STORE_ENV spi store search zzzz-nope --source spi --no-apt --no-flatpak
assert_contains "пустой поиск сообщает об этом" "Ничего не найдено"
check_rc "spi store list с пустой категорией" 0 env $STORE_ENV spi store list --source spi --category nosuch --no-apt --no-flatpak
check_rc "spi store --json валиден" 0 env $STORE_ENV sh -c \
    "spi store --json --source spi --no-apt --no-flatpak | python3 -c 'import json,sys; json.load(sys.stdin)'"
check_rc "spi store без TTY завершается" 0 bash -c \
    "printf '1\n0\n0\n' | env $STORE_ENV spi store --text --source spi --no-apt --no-flatpak"
assert_contains "текстовый режим показывает меню" "Главное меню"
assert_contains "текстовый режим показывает каталог" "good"
check_rc "текстовый режим: загруженные файлы" 0 bash -c \
    "printf '7\n3\n0\n0\n' | env $STORE_ENV spi store --text --source spi --no-apt --no-flatpak"
assert_contains "список загрузок пуст" "Загруженных пакетов нет"
check_rc "текстовый режим: установка из файла" 0 bash -c \
    "printf '5\n1\n/nonexistent/file.deb\n0\n0\n' | env $STORE_ENV spi store --text --source spi --no-apt --no-flatpak"
assert_contains "текстовый режим: файл не найден" "Файл не найден"
check_rc "текстовый режим: обновления" 0 bash -c \
    "printf '4\n0\n0\n' | env $STORE_ENV spi store --text --source spi --no-apt --no-flatpak"
assert_contains "текстовый режим: раздел обновлений" "Обновлени"
check_rc "текстовый режим: установка из другого дистрибутива" 0 bash -c \
    "printf '5\n2\n\n0\n0\n' | env $STORE_ENV spi store --text --source spi --no-apt --no-flatpak"
assert_contains "текстовый режим: выбор Fedora" "Fedora"
check_rc "текстовый режим: настройки" 0 bash -c \
    "printf '9\n\n0\n0\n' | env $STORE_ENV spi store --text --source spi --no-apt --no-flatpak"
assert_contains "текстовый режим: адрес списка пакетов" "Адрес списка пакетов"
check_rc "spi store updates" 0 env $STORE_ENV spi store updates
assert_not_contains "spi store updates без ошибок" "[!]"
check_rc "spi doctor" 0 spi doctor
assert_contains "doctor показывает итог" "Ошибок нет"
check_rc "spi store tui --text форсирует текст" 0 bash -c \
    "printf '0\n' | env $STORE_ENV spi store tui --text --source spi --no-apt --no-flatpak"
assert_contains "tui --text показывает меню" "Главное меню"

if command -v xvfb-run >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1; then
    timeout 25 xvfb-run -a python3 /usr/share/spi/store --no-apt --no-flatpak >"$WORK/gui.log" 2>&1
    if grep -q "Traceback" "$WORK/gui.log"; then
        fail "графический режим падает под Xvfb"
        sed -n '1,15p' "$WORK/gui.log" | sed 's/^/       /'
    else
        ok "графический режим запускается под Xvfb"
    fi
else
    echo "  skip графический режим (нет xvfb-run)"
fi

echo "== Установка через SPI Store =="
# Реестр spm помнит прошлые установки: убираем хвосты, иначе каталог
# покажет good уже установленным и магазин предложит «Удалить».
spi remove --apt spi-test >/dev/null 2>&1 || true
rm -f "$STORE_STATE/resolved.json"
check_rc "перед установкой пакета нет" 1 dpkg-query -W -f='${Status}' spi-test
printf '1\n2\n1\nд\n0\n0\n' | env $STORE_ENV spi store --text --source spi --no-apt --no-flatpak >"$WORK/store.log" 2>&1
assert_file_contains "магазин сообщил об установке" "установлен" "$WORK/store.log"
check_rc "пакет spi-test установлен магазином" 0 dpkg-query -W -f='${Status}' spi-test
assert_file "файл состояния создан" "$STORE_STATE/resolved.json"
assert_file_contains "в файле состояния имя пакета" "spi-test" "$STORE_STATE/resolved.json"
check_rc "каталог показывает установленным" 0 env $STORE_ENV spi store --list --source spi --installed --no-apt --no-flatpak
assert_contains "установленный пакет в списке" "good"

echo "== Удаление через SPI Store =="
printf '1\n2\n1\nд\n0\n0\n' | env $STORE_ENV spi store --text --source spi --no-apt --no-flatpak >"$WORK/store-remove.log" 2>&1
check_rc "пакет spi-test удалён магазином" 1 dpkg-query -W -f='${Status}' spi-test

echo "== Архивные пакеты =="
APP="$WORK/app"
mkdir -p "$APP/bin"
cat >"$APP/init.conf" <<'EOF'
APP_NAME=helloapp
BIN_PATH=bin/hello
DESKTOP_FILE=hello.desktop
ICON_PATH=icon.png
EVIL=$(touch /tmp/spi-pwned)
EOF
printf '#!/bin/sh\necho hello-from-archive\n' >"$APP/bin/hello"
printf '[Desktop Entry]\nType=Application\nName=Hello\nExec=helloapp\n' >"$APP/hello.desktop"
printf 'png' >"$APP/icon.png"
printf 'hidden\n' >"$APP/.hidden"
tar -czf "$WORK/helloapp.tar.gz" -C "$APP" .

check_rc "установка архива" 0 spi install --archive "$WORK/helloapp.tar.gz"
assert_file "бинарник в /opt" "/opt/helloapp/bin/hello"
assert_file "скрытый файл скопирован" "/opt/helloapp/.hidden"
assert_file "ярлык установлен" "/usr/share/applications/hello.desktop"
assert_eq "симлинк создан" "$(readlink -f /usr/local/bin/helloapp)" "/opt/helloapp/bin/hello"
run /usr/local/bin/helloapp
assert_contains "приложение запускается" "hello-from-archive"
assert_no_file "init.conf не исполнялся" "/tmp/spi-pwned"
assert_file "манифест установленных файлов" "/opt/helloapp/.spi-installed"
assert_file "иконка установлена" "/usr/share/pixmaps/icon.png"
check_rc "удаление архива" 0 spi remove --archive helloapp
assert_no_file "каталог /opt удалён" "/opt/helloapp"
assert_no_file "симлинк удалён" "/usr/local/bin/helloapp"
assert_no_file "ярлык удалён" "/usr/share/applications/hello.desktop"
assert_no_file "иконка удалена" "/usr/share/pixmaps/icon.png"

NEST="$WORK/nest"
mkdir -p "$NEST/nested/bin"
printf 'APP_NAME=nestedapp\nBIN_PATH=bin/hello\n' >"$NEST/nested/init.conf"
printf '#!/bin/sh\necho nested\n' >"$NEST/nested/bin/hello"
chmod +x "$NEST/nested/bin/hello"
printf 'x\n' >"$NEST/nested/setuidfile"
chmod 4755 "$NEST/nested/setuidfile"
mkdir -p "$NEST/nested/shared"
chmod 2775 "$NEST/nested/shared"
tar -czf "$WORK/nested.tar.gz" -C "$NEST" nested
check_rc "вложенный init.conf найден" 0 spi install --archive "$WORK/nested.tar.gz"
assert_file "вложенное приложение установлено" "/opt/nestedapp/bin/hello"
assert_eq "setuid-бит снят" "$(stat -c %a /opt/nestedapp/setuidfile)" "755"
assert_eq "setgid с каталога снят" "$(stat -c %a /opt/nestedapp/shared)" "775"
check_rc "удаление вложенного архива" 0 spi remove --archive nestedapp

# Точка-точка в имени файла — обычное имя, а не path traversal.
DOTS="$WORK/dotsapp"
mkdir -p "$DOTS/bin"
printf 'APP_NAME=dotsapp\nBIN_PATH=bin/app..x  # обычный файл\n' >"$DOTS/init.conf"
printf '#!/bin/sh\necho dots\n' >"$DOTS/bin/app..x"
chmod +x "$DOTS/bin/app..x"
tar -czf "$WORK/dotsapp.tar.gz" -C "$DOTS" .
check_rc "архив с .. в имени файла и inline-комментарием" 0 \
    spi install --archive "$WORK/dotsapp.tar.gz"
assert_file "файл с .. установлен" "/opt/dotsapp/bin/app..x"
check_rc "удаление архива с .." 0 spi remove --archive dotsapp

# Одинаковый .desktop у двух приложений: второй не должен затирать первый.
for name in firstapp secondapp; do
    mkdir -p "$WORK/$name/bin"
    printf 'APP_NAME=%s\nBIN_PATH=bin/run\nDESKTOP_FILE=shared.desktop\n' "$name" \
        >"$WORK/$name/init.conf"
    printf '#!/bin/sh\ntrue\n' >"$WORK/$name/bin/run"
    chmod +x "$WORK/$name/bin/run"
    printf '[Desktop Entry]\nName=%s\nExec=%s\n' "$name" "$name" \
        >"$WORK/$name/shared.desktop"
    tar -czf "$WORK/$name.tar.gz" -C "$WORK/$name" .
done
check_rc "первый архив с общим ярлыком" 0 spi install --archive "$WORK/firstapp.tar.gz"
check_rc "общий ярлык у второго приложения отклонён" 1 \
    spi install --archive "$WORK/secondapp.tar.gz"
assert_contains "сообщение о чужом ярлыке" "уже принадлежит другому приложению"
check_rc "удаление первого приложения" 0 spi remove --archive firstapp
assert_no_file "общий ярлык удалён вместе с владельцем" "/usr/share/applications/shared.desktop"
check_rc "второй архив ставится после освобождения ярлыка" 0 \
    spi install --archive "$WORK/secondapp.tar.gz"
check_rc "удаление второго приложения" 0 spi remove --archive secondapp

BAD="$WORK/badapp"
mkdir -p "$BAD/bin"
printf 'APP_NAME=../../evil\nBIN_PATH=bin/x\n' >"$BAD/init.conf"
printf '#!/bin/sh\n' >"$BAD/bin/x"
tar -czf "$WORK/badapp.tar.gz" -C "$BAD" .
check_rc "path traversal в APP_NAME отклонён" 1 spi install --archive "$WORK/badapp.tar.gz"
assert_no_file "файл вне /opt не создан" "/evil"

BAD2="$WORK/badapp2"
mkdir -p "$BAD2/bin"
printf 'APP_NAME=safeapp\nBIN_PATH=../x\n' >"$BAD2/init.conf"
printf '#!/bin/sh\n' >"$BAD2/bin/x"
tar -czf "$WORK/badapp2.tar.gz" -C "$BAD2" .
check_rc "path traversal в BIN_PATH отклонён" 1 spi install --archive "$WORK/badapp2.tar.gz"

NOINIT="$WORK/noinit"
mkdir -p "$NOINIT/bin"
printf '#!/bin/sh\n' >"$NOINIT/bin/x"
tar -czf "$WORK/noinit.tar.gz" -C "$NOINIT" .
check_rc "архив без init.conf отклонён" 1 spi install --archive "$WORK/noinit.tar.gz"

SYM="$WORK/symlinkapp"
mkdir -p "$SYM/bin"
printf 'APP_NAME=symlinkapp\nBIN_PATH=bin/x\n' >"$SYM/init.conf"
printf '#!/bin/sh\necho safe\n' >"$SYM/bin/x"
ln -s /etc/passwd "$SYM/bin/absolute-escape"
tar -czf "$WORK/symlinkapp.tar.gz" -C "$SYM" .
check_rc "абсолютная ссылка в архиве отклонена" 1 spi install --archive "$WORK/symlinkapp.tar.gz"
assert_contains "сообщение об абсолютной ссылке" "абсолютную символическую ссылку"
assert_no_file "приложение с абсолютной ссылкой не установлено" "/opt/symlinkapp"

SYM2="$WORK/symlinkapp2"
mkdir -p "$SYM2/bin"
printf 'APP_NAME=symlinkapp2\nBIN_PATH=bin/x\n' >"$SYM2/init.conf"
printf '#!/bin/sh\necho safe\n' >"$SYM2/bin/x"
ln -s ../../../../../../etc/passwd "$SYM2/bin/relative-escape"
tar -czf "$WORK/symlinkapp2.tar.gz" -C "$SYM2" .
check_rc "относительная ссылка за пределы архива отклонена" 1 \
    spi install --archive "$WORK/symlinkapp2.tar.gz"
assert_contains "сообщение о выходе за пределы" "выходит за пределы архива"
assert_no_file "приложение с относительной ссылкой не установлено" "/opt/symlinkapp2"
# Жёсткая ссылка на файл вне архива: tar обычно отклоняет её сам, но
# проверка не должна пропустить такой архив к установке.
HARD="$WORK/hardlinkapp"
mkdir -p "$HARD/bin"
printf 'APP_NAME=hardlinkapp\nBIN_PATH=bin/x\n' >"$HARD/init.conf"
printf '#!/bin/sh\necho safe\n' >"$HARD/bin/x"
python3 - "$HARD" <<'TARLINK'
import sys
import tarfile

root = sys.argv[1]
with tarfile.open(root + ".tar.gz", "w:gz") as archive:
    archive.add(root + "/init.conf", arcname="init.conf")
    archive.add(root + "/bin", arcname="bin")
    link = tarfile.TarInfo("bin/leak")
    link.type = tarfile.LNKTYPE
    link.linkname = "/etc/shadow"
    archive.addfile(link)
TARLINK
check_rc "жёсткая ссылка на /etc/shadow отклонена" 1 spi install --archive "$HARD.tar.gz"
assert_no_file "приложение с жёсткой ссылкой не установлено" "/opt/hardlinkapp"


# Обход старой проверки: ссылка считается от корня распаковки, а приложение
# ставится из вложенного каталога. В архиве ссылка ведёт на безобидную
# заглушку внутри /tmp, после установки в /opt — на /etc/shadow.
ESCAPE="$WORK/escapeapp"
mkdir -p "$ESCAPE/a/pkg/sub" "$ESCAPE/a/pkg/bin" "$ESCAPE/etc"
printf 'APP_NAME=escapeapp\nBIN_PATH=bin/x\nDESKTOP_FILE=sub/leak.desktop\n' >"$ESCAPE/a/pkg/init.conf"
printf '#!/bin/sh\necho safe\n' >"$ESCAPE/a/pkg/bin/x"
chmod +x "$ESCAPE/a/pkg/bin/x"
ln -s ../../../etc/shadow "$ESCAPE/a/pkg/sub/leak.desktop"
printf 'decoy\n' >"$ESCAPE/etc/shadow"
tar -czf "$WORK/escapeapp.tar.gz" -C "$ESCAPE" .
check_rc "ссылка за пределы каталога приложения отклонена" 1 \
    spi install --archive "$WORK/escapeapp.tar.gz"
assert_contains "сообщение о выходе за пределы приложения" "выходит за пределы архива"
assert_no_file "утечка через .desktop не создана" "/usr/share/applications/leak.desktop"
assert_no_file "приложение с утечкой не установлено" "/opt/escapeapp"

# Законная относительная ссылка внутри приложения не должна ломать установку.
LINKOK="$WORK/linkok"
mkdir -p "$LINKOK/pkg/bin"
printf 'APP_NAME=linkok\nBIN_PATH=bin/real\n' >"$LINKOK/pkg/init.conf"
printf '#!/bin/sh\necho link-ok\n' >"$LINKOK/pkg/bin/real"
chmod +x "$LINKOK/pkg/bin/real"
ln -s real "$LINKOK/pkg/bin/alias"
tar -czf "$WORK/linkok.tar.gz" -C "$LINKOK" .
check_rc "внутренняя относительная ссылка разрешена" 0 spi install --archive "$WORK/linkok.tar.gz"
assert_file "приложение со внутренней ссылкой установлено" "/opt/linkok/bin/alias"
check_rc "удаление приложения со ссылкой" 0 spi remove --archive linkok

echo "== Драйверы =="
printf 'test:coreutils\n' >"$WORK/drivers.txt"
check_rc "rdt version" 0 /usr/share/spi/rdt version
assert_contains "версия rdt" "RDT ${DISPLAY_VERSION}"
check_rc "rdt доступен в PATH" 0 rdt version
assert_eq "rdt — симлинк на /usr/share/spi/rdt" \
    "$(readlink -f /usr/bin/rdt)" "/usr/share/spi/rdt"
check_rc "rdt list" 0 env SPI_DRIVER_URL="file://$WORK/drivers.txt" /usr/share/spi/rdt list
assert_contains "драйвер test в списке" "test"
check_rc "spi drivers-list" 0 env SPI_DRIVER_URL="file://$WORK/drivers.txt" spi drivers-list
check_rc "spi install --driver" 0 env SPI_DRIVER_URL="file://$WORK/drivers.txt" spi install --driver test
check_rc "неизвестный драйвер" 1 env SPI_DRIVER_URL="file://$WORK/drivers.txt" /usr/share/spi/rdt install nosuch
check_rc "некорректное имя драйвера" 1 env SPI_DRIVER_URL="file://$WORK/drivers.txt" /usr/share/spi/rdt install ../x
check_rc "rdt install с лишним аргументом отклонён" 2 \
    env SPI_DRIVER_URL="file://$WORK/drivers.txt" /usr/share/spi/rdt install nvidia extra
check_rc "rdt list с аргументом отклонён" 2 env SPI_DRIVER_URL="file://$WORK/drivers.txt" /usr/share/spi/rdt list extra

echo "== Не-root сценарии =="
if ! id tester >/dev/null 2>&1; then
    useradd -m -s /bin/bash tester
fi
chmod -R a+rX "$WORK"
chown tester "$USERDL"
check_rc "non-root spi list" 0 runuser -u tester -- spi list
check_rc "non-root install требует root" 1 runuser -u tester -- spi install --apt coreutils
assert_contains "сообщение о root" "root"
check_rc "non-root repo-update требует root" 1 runuser -u tester -- spi repo-update
check_rc "non-root download в свой кэш" 0 \
    runuser -u tester -- env SPI_REPO_DIR="$REPO" SPI_DOWNLOAD_DIR="$USERDL" spi download good
assert_file "пользовательский кэш создан" "$(find "$USERDL" -maxdepth 1 -name '*.deb' -print -quit)"
check_rc "non-root cleanup" 0 \
    runuser -u tester -- env SPI_DOWNLOAD_DIR="$USERDL" spi cleanup --yes
check_rc "non-root drivers-list" 0 \
    runuser -u tester -- env SPI_DRIVER_URL="file://$WORK/drivers.txt" spi drivers-list

echo "== Fake distrobox/flatpak/apt сценарии =="
FAKE="$WORK/fakebin"
FAKE_LOG="$WORK/fake.log"
mkdir -p "$FAKE"
: >"$FAKE_LOG"
cat >"$FAKE/distrobox" <<EOF
#!/usr/bin/env bash
printf 'distrobox %s\n' "\$*" >>"$FAKE_LOG"
case "\$1" in
    list)
        printf 'ID | NAME | STATUS | IMAGE\n'
        printf '1 | spi-yum | Up | fedora\n'
        printf '2 | spi-arch | Up | arch\n'
        ;;
    enter)
        # Как настоящий контейнер: показываем файлы пакета, чтобы проверить
        # экспорт ярлыка/бинарника, а не угадывание по имени пакета.
        case "\$*" in
            *" rpm -ql testpkg")    printf '/usr/bin/testpkg\n/usr/share/applications/testpkg.desktop\n' ;;
            *" rpm -ql onlybin")    printf '/usr/bin/onlybin\n' ;;
            *" pacman -Qlq archnvim") printf '/usr/bin/nvim\n/usr/share/applications/nvim.desktop\n' ;;
        esac
        ;;
esac
exit 0
EOF
cat >"$FAKE/podman" <<'EOF'
#!/bin/sh
exit 0
EOF
cat >"$FAKE/flatpak" <<EOF
#!/usr/bin/env bash
printf 'flatpak %s\n' "\$*" >>"$FAKE_LOG"
exit 0
EOF
cat >"$FAKE/apt-get" <<EOF
#!/usr/bin/env bash
printf 'apt-get %s\n' "\$*" >>"$FAKE_LOG"
exit 0
EOF
cat >"$FAKE/alien" <<EOF
#!/usr/bin/env bash
printf 'alien %s\n' "\$*" >>"$FAKE_LOG"
exit 0
EOF
chmod +x "$FAKE"/*

check_rc "fake yum install" 0 env PATH="$FAKE:$PATH" spi install --yum testpkg
assert_log_contains "dnf install вызван" "dnf install -y -- testpkg"
assert_log_contains "экспорт ярлыка из пакета" "distrobox-export --app testpkg.desktop"
check_rc "fake yum install без ярлыка" 0 env PATH="$FAKE:$PATH" spi install --yum onlybin
assert_log_contains "экспорт программы из пакета" "distrobox-export --bin /usr/bin/onlybin"
check_rc "fake aur install" 0 env PATH="$FAKE:$PATH" spi install --aur archnvim
assert_log_contains "yay вызван" "yay -S --needed --noconfirm archnvim"
assert_log_contains "экспорт ярлыка из Arch-пакета" "distrobox-export --app nvim.desktop"
check_rc "fake yum remove" 0 env PATH="$FAKE:$PATH" spi remove --yum testpkg
assert_log_contains "dnf remove вызван" "dnf remove -y -- testpkg"
check_rc "fake aur remove" 0 env PATH="$FAKE:$PATH" spi remove --aur testpkg
assert_log_contains "yay -R вызван" "yay -R --noconfirm testpkg"

# K2: удаление контейнерного пакета не должно трогать чужие файлы с тем же именем.
printf '#!/bin/sh\necho foreign\n' >"/usr/local/bin/notfromspi"
chmod +x "/usr/local/bin/notfromspi"
printf '[Desktop Entry]\nName=Foreign\nExec=/usr/local/bin/notfromspi\n' \
    >"/usr/share/applications/notfromspi.desktop"
check_rc "fake yum remove чужого имени" 0 env PATH="$FAKE:$PATH" spi remove --yum notfromspi
assert_file "чужой /usr/local/bin не удалён" "/usr/local/bin/notfromspi"
assert_file "чужой .desktop не удалён" "/usr/share/applications/notfromspi.desktop"
rm -f "/usr/local/bin/notfromspi" "/usr/share/applications/notfromspi.desktop"

# А настоящий экспорт distrobox (обёртка + ярлык) удаляться должен.
printf '#!/bin/sh\ndistrobox enter spi-yum -- spitest "$@"\n' >"/usr/local/bin/spitest"
printf '[Desktop Entry]\nName=SPI test\nExec=/usr/bin/distrobox enter spi-yum -- spitest %%U\n' \
    >"/usr/share/applications/spitest.desktop"
check_rc "fake yum remove своего экспорта" 0 env PATH="$FAKE:$PATH" spi remove --yum spitest
assert_no_file "обёртка distrobox удалена" "/usr/local/bin/spitest"
assert_no_file "ярлык distrobox удалён" "/usr/share/applications/spitest.desktop"
: >"$FAKE_LOG"
check_rc "fake multi remove apt" 0 env PATH="$FAKE:$PATH" spi remove --apt pkg-one pkg-two
assert_log_contains "apt-get remove получил оба пакета" "apt-get remove -y -- pkg-one pkg-two"

# K3: remove --spi резолвит имя приложения SPI в имя deb-пакета.
check_rc "spm install по номеру" 0 \
    env PATH="$FAKE:$PATH" SPI_STATE_DIR="$WORK/number-state" SPI_REPO_DIR="$REPO" \
    python3 /usr/share/spi/spm install 1
assert_eq "реестр по номеру -> имя из packages.txt" \
    "$(awk -F'\t' '$1 == "good" { print $2 }' "$WORK/number-state/installed.tsv" 2>/dev/null)" \
    "spi-test"
assert_eq "реестр: good -> spi-test" \
    "$(awk -F'\t' '$1 == "good" { print $2 }' /var/lib/spi/installed.tsv 2>/dev/null)" "spi-test"
: >"$FAKE_LOG"
check_rc "remove --spi резолвит deb-имя" 0 env PATH="$FAKE:$PATH" spi remove --spi good
assert_log_contains "удаляется spi-test, а не good" "apt-get remove -y -- spi-test"

: >"$FAKE_LOG"
check_rc "remove --spi не трогает одноимённый APT-пакет" 1 \
    env PATH="$FAKE:$PATH" SPI_STATE_DIR="$WORK/empty-state" spi remove --spi p7zip
assert_log_not_contains "apt-get не вызывался для p7zip" "p7zip"
assert_contains "подсказка указать deb-имя" "spi remove --apt"

: >"$FAKE_LOG"
check_rc "remove --spi с не-SPI именем" 0 \
    env PATH="$FAKE:$PATH" SPI_STATE_DIR="$WORK/empty-state" spi remove --spi notinrepo
assert_log_contains "неизвестное имя удаляется как deb" "apt-get remove -y -- notinrepo"
check_rc "fake multi remove spi alias" 0 env PATH="$FAKE:$PATH" spi remove --spi pkg-three pkg-four
assert_log_contains "alias --spi удаляет несколько пакетов" "apt-get remove -y -- pkg-three pkg-four"
check_rc "fake multi remove deb alias" 0 env PATH="$FAKE:$PATH" spi remove --deb pkg-five pkg-six
assert_log_contains "alias --deb удаляет несколько пакетов" "apt-get remove -y -- pkg-five pkg-six"
check_rc "fake run из контейнера" 0 env PATH="$FAKE:$PATH" spi run testpkg
assert_log_contains "наличие программы проверяется через sh -c" "sh -c command -v"
check_rc "fake flatpak install" 0 env PATH="$FAKE:$PATH" spi install --flatpak org.test.App
assert_log_contains "flatpak install вызван" "flatpak install --system -y flathub org.test.App"
check_rc "fake flatpak remove" 0 env PATH="$FAKE:$PATH" spi remove --flatpak org.test.App
assert_log_contains "flatpak uninstall вызван" "flatpak uninstall --system -y org.test.App"
printf 'fake rpm\n' >"$WORK/test.rpm"
check_rc "fake alien install" 0 env PATH="$FAKE:$PATH" spi install --alien "$WORK/test.rpm"
assert_log_contains "alien -i вызван" "alien -i $WORK/test.rpm"
check_rc "fake alien alias --rpm" 0 env PATH="$FAKE:$PATH" spi install --rpm "$WORK/test.rpm"
assert_log_contains "alias --rpm работает" "alien -i $WORK/test.rpm"
: >"$FAKE_LOG"
check_rc "spi update --help не обновляет" 0 env PATH="$FAKE:$PATH" spi update --help
assert_log_not_contains "apt-get при update --help не вызывался" "apt-get update"
check_rc "fake update" 0 env PATH="$FAKE:$PATH" spi update
assert_log_contains "apt-get update вызван" "apt-get update"
assert_log_contains "apt-get upgrade вызван" "apt-get upgrade -y"
assert_log_contains "flatpak update вызван" "flatpak update --system -y"
assert_log_contains "dnf update вызван" "sudo dnf update -y"
assert_log_contains "pacman -Syu вызван" "sudo pacman -Syu --noconfirm"

assert_no_emoji() {
    local desc="$1"
    shift
    if python3 - "$@" <<'PY'
import pathlib
import sys

RANGES = [
    (0x1F000, 0x1FAFF),
    (0x2600, 0x27BF),
    (0x2B00, 0x2BFF),
    (0xFE0F, 0xFE0F),
    (0x200D, 0x200D),
    (0x1F1E6, 0x1F1FF),
]

def is_emoji(ch):
    code = ord(ch)
    return any(low <= code <= high for low, high in RANGES)

bad = []
for name in sys.argv[1:]:
    path = pathlib.Path(name)
    if not path.is_file():
        continue
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        for ch in line:
            if is_emoji(ch):
                bad.append(f"{name}:{number}: U+{ord(ch):04X}")
                break
if bad:
    print("\n".join(bad[:20]), file=sys.stderr)
    sys.exit(1)
PY
    then
        ok "$desc"
    else
        fail "$desc"
    fi
}

assert_markers_documented() {
    local desc="$1"
    shift
    if python3 - "$@" <<'PY'
import re
import subprocess
import sys

pattern = re.compile(r"\[(OK|!|\.\.|\?|x|i)\]")
used = {}
for name in sys.argv[1:]:
    for number, line in enumerate(open(name, encoding="utf-8"), 1):
        for match in pattern.finditer(line):
            used.setdefault(match.group(0), f"{name}:{number}")

help_text = subprocess.run(["spi", "help"], capture_output=True, text=True).stdout
missing = {marker: where for marker, where in used.items() if marker not in help_text}
if missing:
    for marker, where in sorted(missing.items()):
        print(f"{marker} используется в {where}, но не описан в spi help", file=sys.stderr)
    sys.exit(1)
print("маркеры:", " ".join(sorted(used)))
PY
    then
        ok "$desc"
    else
        fail "$desc"
    fi
}

echo "== Регрессионные проверки =="
for regression in repo-url cleanup-no-shell archive-catalogue catalog-stats \
    flatpak-parsing flatpak-updates downloaded-path flatpak-scope \
    spi-installed-heuristics ops-env ops-queue catalog-dedup \
    catalogue-load-once icons-shutdown tui-unicode-key gui-update-queue \
    gui-operation-app flatpak-category cache-safety task-wait-timeout \
    registry-lookup search-blob-cache gui-fallback install-local \
    update-app-commands error-handling; do
    check_rc "regression: $regression" 0 python3 tests/regressions.py "$regression"
done

echo "== Статические проверки =="
for script in src/spi src/rdt build.sh tests/smoke.sh; do
    check_rc "bash -n $script" 0 bash -n "$script"
done
check_rc "py_compile src/spm" 0 python3 -m py_compile src/spm
check_rc "py_compile src/store" 0 python3 -m py_compile src/store
check_rc "py_compile модулей магазина" 0 python3 -m py_compile src/spi_store/*.py
check_rc "py_compile графических модулей" 0 python3 -m py_compile src/spi_store/gui/*.py
check_rc "py_compile регрессионных тестов" 0 python3 -m py_compile tests/regressions.py
check_rc "графическая карта команд импортируется" 0 python3 -c \
    "import sys; sys.path.insert(0, '/usr/share/spi'); import spi_store.gui.commands"
check_rc "расширенный каталог импортируется" 0 python3 -c \
    "import sys; sys.path.insert(0, '/usr/share/spi'); import spi_store.gui.catalogue"
check_rc "модуль окна импортируется" 0 python3 -c \
    "import sys; sys.path.insert(0, '/usr/share/spi'); import spi_store.gui.main"
check_rc "магазин импортируется" 0 python3 -c \
    "import sys; sys.path.insert(0, 'src'); import spi_store.cli"
assert_no_emoji "нет эмодзи в исходниках и документации" \
    src/spi src/spm src/rdt src/store src/spi_store/__init__.py \
    src/spi_store/model.py src/spi_store/sources.py src/spi_store/installed.py \
    src/spi_store/actions.py src/spi_store/ui_curses.py src/spi_store/ui_text.py \
    src/spi_store/cli.py src/spi_store/util.py src/spi_store/gui/__init__.py \
    src/spi_store/gui/window.py src/spi_store/gui/widgets.py src/spi_store/gui/icons.py \
    src/spi_store/gui/commands.py src/spi_store/gui/catalogue.py \
    src/spi_store/gui/ops.py src/spi_store/gui/main.py \
    src/spi_store/gui/commands.py src/spi_store/gui/catalogue.py \
    README.md CHANGELOG.md packages.txt drivers.txt \
    build.sh tests/smoke.sh tests/regressions.py packaging/control packaging/changelog \
    packaging/copyright packaging/spi.1 packaging/rdt.1 packaging/spi-store.1 \
    packaging/org.runget.spi.Store.desktop
assert_markers_documented "все маркеры вывода описаны в spi help" \
    src/spi src/spm src/rdt src/store src/spi_store/ui_curses.py \
    src/spi_store/ui_text.py src/spi_store/cli.py src/spi_store/actions.py \
    src/spi_store/gui/window.py src/spi_store/gui/widgets.py src/spi_store/gui/icons.py \
    src/spi_store/gui/commands.py src/spi_store/gui/catalogue.py
check_rc "man-страница описывает маркеры" 0 \
    grep -q 'OUTPUT MARKERS' packaging/spi.1
check_rc "README описывает маркеры" 0 \
    grep -q 'Обозначения в выводе' README.md
check_rc "README описывает магазин" 0 \
    grep -q 'SPI Store' README.md
check_rc "man-страница магазина существует" 0 \
    grep -q 'SPI-STORE' packaging/spi-store.1
check_rc "spi help упоминает магазин" 0 \
    grep -q 'spi store' src/spi
check_rc "список пакетов не перезаписан обновлением" 0 sh -c \
    "! grep -q 'Обновлено автоматически SPM' packages.txt"
check_rc "версия пакета — 4" 0 \
    grep -q 'Version: 4$' packaging/control
check_rc "в control есть GTK-зависимости" 0 \
    grep -q 'gir1.2-gtk-3.0' packaging/control
check_rc "repo-update по умолчанию — upstream Kolyadual" 0 \
    grep -q 'Kolyadual/spi/releases/download/spi/packages.txt' src/spm
check_rc "drivers по умолчанию — upstream Kolyadual" 0 \
    grep -q 'Kolyadual/spi/releases/download/spi/drivers.txt' src/rdt
if command -v shellcheck >/dev/null 2>&1; then
    check_rc "shellcheck" 0 shellcheck -S warning src/spi src/rdt build.sh tests/smoke.sh
else
    echo "  skip shellcheck (не установлен)"
fi
if command -v lintian >/dev/null 2>&1; then
    check_rc "lintian (errors only)" 0 lintian --fail-on error "$DEB"
else
    echo "  skip lintian (не установлен)"
fi

echo "== Удаление пакета =="
check_rc "purge пакета" 0 apt-get purge -y spi
assert_no_file "/etc/spi удалён при purge" "/etc/spi"
assert_no_file "/var/cache/spi удалён при purge" "/var/cache/spi"
assert_no_file "/usr/bin/spi удалён" "/usr/bin/spi"

cleanup
trap - EXIT

echo
echo "Пройдено: $PASS, провалено: $FAIL"
if [ "$FAIL" -ne 0 ]; then
    echo "Логи: $WORK"
    exit 1
fi
rm -rf "$WORK"
echo "Все проверки пройдены."
