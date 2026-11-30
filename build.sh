#!/usr/bin/env bash
# Build the SPI Debian package. Run inside a Debian-based container.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

VERSION="$(awk '/^Version:/{print $2; exit}' packaging/control)"
OUTDIR="${1:-$ROOT}"

for tool in dpkg-deb gzip md5sum install; do
    command -v "$tool" >/dev/null 2>&1 || {
        echo "Ошибка: не найден $tool. Установите dpkg-dev." >&2
        exit 1
    }
done

for file in src/spi src/spm src/rdt src/store packages.txt drivers.txt README.md \
            packaging/control packaging/postinst packaging/conffiles \
            packaging/changelog packaging/copyright packaging/spi.1 packaging/rdt.1 \
            packaging/spi-store.1 packaging/spi-store.desktop \
            packaging/icons/org.runget.spi.Store.svg; do
    [ -f "$ROOT/$file" ] || { echo "Ошибка: отсутствует $file" >&2; exit 1; }
done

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
install -Dm644 packaging/changelog        "$STAGE/usr/share/doc/spi/changelog.Debian"
install -Dm644 packaging/spi.1            "$STAGE/usr/share/man/man1/spi.1"
install -Dm644 packaging/rdt.1            "$STAGE/usr/share/man/man1/rdt.1"
install -Dm644 packaging/spi-store.1      "$STAGE/usr/share/man/man1/spi-store.1"
install -Dm644 packaging/spi-store.desktop \
    "$STAGE/usr/share/applications/spi-store.desktop"
install -Dm644 packaging/icons/org.runget.spi.Store.svg \
    "$STAGE/usr/share/icons/hicolor/scalable/apps/org.runget.spi.Store.svg"

gzip -9n "$STAGE/usr/share/doc/spi/changelog.Debian"
gzip -9n "$STAGE/usr/share/man/man1/spi.1"
gzip -9n "$STAGE/usr/share/man/man1/rdt.1"
gzip -9n "$STAGE/usr/share/man/man1/spi-store.1"

install -d -m 0755 "$STAGE/DEBIAN"
install -Dm644 packaging/conffiles        "$STAGE/DEBIAN/conffiles"
install -Dm755 packaging/postinst         "$STAGE/DEBIAN/postinst"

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

echo "Собран пакет: $PACKAGE"
sha256sum "$PACKAGE"
