# Домашний сервер Ocean

Proxmox VE на узле `ocean` запускает три гостевые системы.

- **TrueNAS VM 100** получает SATA-контроллер и обслуживает `tank/media` и `safe/archive` по SMB и NFS.
- **Ubuntu VM 101** монтирует оба датасета и запускает qBittorrent, Picard, Lyrion, Immich и Caddy. База Immich хранится на локальном SSD Ubuntu.
- **Jellyfin LXC 102** получает медиатеку через NFS-монтирование на хосте Proxmox и использует Intel Quick Sync для видео. Lyrion обслуживает музыкальную библиотеку.

## Адреса

Таблица описывает конфигурацию по репозиторию. Применение перехода на выделенные IP и порты нужно подтвердить по [чек-листу сверки](docs/operations/verify-server.md).

| Узел или сервис | IP | Адрес и инструкция |
| --- | --- | --- |
| Proxmox VE | `192.168.89.201` | `https://ocean.home.arpa:8006/` · [Proxmox](docs/infrastructure/proxmox.md) |
| TrueNAS VM 100 | `192.168.89.202` | `https://truenas.ocean.home.arpa/` · [TrueNAS](docs/infrastructure/truenas.md) |
| Ubuntu VM 101 | `192.168.89.203` | SSH на основной IP · [Ubuntu](docs/infrastructure/ubuntu.md) |
| Jellyfin LXC 102 | `192.168.89.204` | `http://jellyfin.ocean.home.arpa/` · [Jellyfin](docs/services/jellyfin.md) |
| qBittorrent | `192.168.89.205` | `http://qbittorrent.ocean.home.arpa/` · [qBittorrent](docs/services/qbittorrent.md) |
| Picard | `192.168.89.206` | `http://picard.ocean.home.arpa/` · [Picard](docs/services/picard.md) |
| Lyrion | `192.168.89.207` | `http://lyrion.ocean.home.arpa/` · [Lyrion](docs/services/lyrion.md) |
| Immich | `192.168.89.208` | `https://immich.ocean.home.arpa/` · [Immich](docs/services/immich.md) |

## Настройка и обслуживание

- [Развёртывание Docker Compose](docs/services/compose.md) и [файл конфигурации](configs/compose.yaml).
- [Диски TrueNAS](configs/hdd-inventory.md) и [ACL и доступ с Windows](docs/infrastructure/truenas-acl.md).
- [MikroTik и DNS через WireGuard](docs/infrastructure/mikrotik.md), [домашний CA](docs/infrastructure/home-ca.md), [ИБП и порядок запуска](docs/infrastructure/ups.md).
- [Проверка хранилища и восстановление файлов из образов](docs/operations/storage.md), [обслуживание фотоархива](docs/operations/immich-tools.md), [подготовка аудиотеки](docs/operations/music-tools.md).
- [Серверные скрипты](scripts/server/README.md), [продление HTTPS Immich](docs/services/immich-https.md) и [переход на выделенные адреса](docs/operations/service-address-migration.md).
