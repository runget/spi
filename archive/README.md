# Архив старых сборок

Здесь лежат пакеты прошлых выпусков SPI, снятые с GitHub Releases,
включая заменённую сборку `pre-release-v4-1`,
чтобы ссылки в документации и старых инструкциях не превращались в мёртвые.
Эти версии **не поддерживаются**: исправления безопасности и новые возможности
выходят только в актуальной ветке.

| Версия | Пакет | Контрольные суммы |
|---|---|---|
| 3.0 | [`v3.0/spi_v3.0.deb`](v3.0/spi_v3.0.deb) | [`v3.0/SHA256SUMS`](v3.0/SHA256SUMS) |
| 3.0.1 | [`v3.0.1/spi_v3.0.1.deb`](v3.0.1/spi_v3.0.1.deb) | [`v3.0.1/SHA256SUMS`](v3.0.1/SHA256SUMS) |
| 3.0.2 | [`v3.0.2/spi_v3.0.2.deb`](v3.0.2/spi_v3.0.2.deb) | [`v3.0.2/SHA256SUMS`](v3.0.2/SHA256SUMS) |
| 3.0.3 | [`v3.0.3/spi_v3.0.3.deb`](v3.0.3/spi_v3.0.3.deb) | [`v3.0.3/SHA256SUMS`](v3.0.3/SHA256SUMS) |
| 3.0.4 | [`v3.0.4/spi_v3.0.4.deb`](v3.0.4/spi_v3.0.4.deb) | [`v3.0.4/SHA256SUMS`](v3.0.4/SHA256SUMS) |
| 4.3.0 | [`v4.3.0/spi_v4.3.0.deb`](v4.3.0/spi_v4.3.0.deb) | [`v4.3.0/SHA256SUMS`](v4.3.0/SHA256SUMS) |
| v4, сборка 2 (заменена) | [`v4/build-2/spi_v4.deb`](v4/build-2/spi_v4.deb) | [`v4/build-2/SHA256SUMS`](v4/build-2/SHA256SUMS) |
| 4.3.0~pre-release-v4-1 | [`pre-release-v4-1/spi_v4.3.0.pre-release-v4-1.deb`](pre-release-v4-1/spi_v4.3.0.pre-release-v4-1.deb) | [`pre-release-v4-1/SHA256SUMS`](pre-release-v4-1/SHA256SUMS) |

Установка (не рекомендуется для повседневного использования):

```bash
cd archive/v3.0.4
sha256sum -c SHA256SUMS
sudo apt-get install -y ./spi_v3.0.4.deb
```

Актуальная сборка — в разделе Releases репозитория: `spi_v4.deb`.
