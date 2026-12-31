# Настройка сервисов Ocean

Команды в инструкциях запускаются из корня репозитория либо по абсолютному пути.

| Скрипт | Хост запуска и зависимости | Инструкция |
| --- | --- | --- |
| [setup-https.sh](setup-https.sh) | Ubuntu VM 101, Caddy, OpenSSL, SSH к Proxmox с существующим `homeCA` и доступ `sudo` | [HTTPS Immich и продление](../../docs/services/immich-https.md) |
| [setup-jellyfin-http.sh](setup-jellyfin-http.sh) | Клиент с SSH к Proxmox, доступ к `su` и LXC 102 с Jellyfin | [Порт 80 Jellyfin](../../docs/services/jellyfin.md#шаг-5-перенос-jellyfin-на-порт-80) |
| [setup-lyrion-http.sh](setup-lyrion-http.sh) | Ubuntu VM 101, `nft`, systemd и `sudo` | [Порт 80 Lyrion](../../docs/services/lyrion.md#веб-интерфейс-на-порту-80) |
| [setup-service-addresses.sh](setup-service-addresses.sh) | Ubuntu VM 101, действующий Compose и Caddy, Netplan, Python с PyYAML, `ip`, `curl`, `sudo` и соседний исполняемый скрипт настройки Jellyfin | [Миграция адресов](../../docs/operations/service-address-migration.md) |
