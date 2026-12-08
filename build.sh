#!/usr/bin/env bash
# Build the SPI Debian package. Run inside a Debian-based container.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

VERSION="$(awk '/^Version:/{print $2; exit}' packaging/control)"
OUTDIR="${1:-$ROOT}"

for tool in dpkg-deb gzip md5sum sha256sum sort install; do
    command -v "$tool" >/dev/null 2>&1 || {
        echo "Ошибка: не найден $tool. Установите dpkg-dev." >&2
        exit 1
    }
done

for file in src/spi src/spm src/rdt src/store packages.txt drivers.txt README.md \
            packaging/control packaging/postinst packaging/postrm packaging/conffiles \
            packaging/changelog packaging/copyright packaging/spi.1 packaging/rdt.1 \
            packaging/spi-store.1 packaging/org.runget.spi.Store.desktop \
            packaging/icons/org.runget.spi.Store.svg; do
    [ -f "$ROOT/$file" ] || { echo "Ошибка: отсутствует $file" >&2; exit 1; }
done

# VERSION продублирован в пяти файлах: рассинхрон при релизе ловится здесь,
# а не после публикации пакета с разными версиями в --version и в контроле.
check_version() {
    local file="$1" pattern="$2" found
    found="$(grep -oE "$pattern" "$ROOT/$file" | head -n 1 | grep -oE '[0-9][0-9.]*' | sed 's/\.$//' || true)"
    if [ "$found" != "$VERSION" ]; then
        echo "Ошибка: версия в $file ($found) не совпадает с packaging/control ($VERSION)" >&2
        exit 1
    fi
}
check_version src/spi '^VERSION="[^"]+"'
check_version src/spm '^VERSION = "[^"]+"'
check_version src/rdt '^VERSION="[^"]+"'
check_version src/spi_store/__init__.py '^VERSION = "[^"]+"'
check_version src/store '^Version v?[0-9][^ ]*'

STAGE="$(mktemp -d)"
trap 'rm -rf -- "$STAGE"' EXIT
chmod 0755 "$STAGE"

install -Dm755 src/spi                    "$STAGE/usr/bin/spi"
install -Dm755 src/spm                    "$STAGE/usr/share/spi/spm"
install -Dm755 src/rdt                    "$STAGE/usr/share/spi/rdt"
install -Dm755 src/store                  "$STAGE/usr/share/spi/store"
install -d -m 0755                       "$STAGE/usr/share/spi/spi_store"
for module in src/spi_store/*.py; do
    install -Dm644 "$module" "$STAGE/usr/share/spi/spi_store/$(basename "$module")"
done
install -d -m 0755                       "$STAGE/usr/share/spi/spi_store/gui"
for module in src/spi_store/gui/*.py; do
    install -Dm644 "$module" "$STAGE/usr/share/spi/spi_store/gui/$(basename "$module")"
done
ln -s ../share/spi/rdt                    "$STAGE/usr/bin/rdt"
ln -s ../share/spi/store                  "$STAGE/usr/bin/spi-store"
install -Dm644 packages.txt               "$STAGE/etc/spi/repo/packages.txt"
install -Dm644 drivers.txt                "$STAGE/etc/spi/repo/drivers.txt"
install -Dm644 README.md                  "$STAGE/usr/share/doc/spi/README.md"
install -Dm644 packaging/copyright        "$STAGE/usr/share/doc/spi/copyright"
install -Dm644 packaging/changelog        "$STAGE/usr/share/doc/spi/changelog"
install -Dm644 packaging/spi.1            "$STAGE/usr/share/man/man1/spi.1"
install -Dm644 packaging/rdt.1            "$STAGE/usr/share/man/man1/rdt.1"
install -Dm644 packaging/spi-store.1      "$STAGE/usr/share/man/man1/spi-store.1"
install -Dm644 packaging/org.runget.spi.Store.desktop \
    "$STAGE/usr/share/applications/org.runget.spi.Store.desktop"
install -Dm644 packaging/spi.lintian-overrides \
    "$STAGE/usr/share/lintian/overrides/spi"
install -Dm644 packaging/icons/org.runget.spi.Store.svg \
    "$STAGE/usr/share/icons/hicolor/scalable/apps/org.runget.spi.Store.svg"

gzip -9n "$STAGE/usr/share/doc/spi/changelog"
gzip -9n "$STAGE/usr/share/man/man1/spi.1"
gzip -9n "$STAGE/usr/share/man/man1/rdt.1"
gzip -9n "$STAGE/usr/share/man/man1/spi-store.1"

install -d -m 0755 "$STAGE/DEBIAN"
install -Dm644 packaging/conffiles        "$STAGE/DEBIAN/conffiles"
install -Dm755 packaging/postinst         "$STAGE/DEBIAN/postinst"
install -Dm755 packaging/postrm           "$STAGE/DEBIAN/postrm"

INSTALLED_SIZE="$(du -sk "$STAGE" | awk '{print $1}')"
sed "s/^Installed-Size:.*/Installed-Size: $INSTALLED_SIZE/" packaging/control > "$STAGE/DEBIAN/control"
chmod 0644 "$STAGE/DEBIAN/control"

(
    cd "$STAGE"
    find usr etc -type f -print0 | sort -z | xargs -0 md5sum
) > "$STAGE/DEBIAN/md5sums"
chmod 0644 "$STAGE/DEBIAN/md5sums"

mkdir -p "$OUTDIR"
PACKAGE="$OUTDIR/spi_v${VERSION}.deb"
dpkg-deb --root-owner-group --build "$STAGE" "$PACKAGE" >/dev/null

HASH="$(sha256sum "$PACKAGE" | awk '{print $1}')"
echo "Собран пакет: $PACKAGE"
echo "$HASH  $(basename "$PACKAGE")"

# SHA256SUMS рядом с пакетом: старые записи сохраняются, запись текущей
# версии заменяется. Иначе файл годами показывает хэши прошлых сборок.
SUMS="$OUTDIR/SHA256SUMS"
SUMS_TMP="$(mktemp)"
if [ -f "$SUMS" ]; then
    grep -v "  $(basename "$PACKAGE")\$" "$SUMS" > "$SUMS_TMP" || true
fi
printf '%s  %s\n' "$HASH" "$(basename "$PACKAGE")" >> "$SUMS_TMP"
sort -k2 "$SUMS_TMP" -o "$SUMS_TMP"
mv -- "$SUMS_TMP" "$SUMS"
echo "Обновлён $SUMS"
