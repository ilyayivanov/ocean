# Docker Compose на Ubuntu VM 101

qBittorrent, Picard, Lyrion, Immich и зависимости Immich работают в одном проекте Compose в `~/docker`. [Адреса сервисов](../../README.md#адреса) и [проверки текущей установки](../operations/verify-server.md).

## Подготовка Ubuntu

1. Установите Docker и подключите [`/mnt/nas/media`](../infrastructure/ubuntu.md#docker-и-nfs-для-медиатеки). Для Immich подготовьте [`/mnt/nas/archive` и локальный каталог базы](immich.md#шаг-1-подготовка-директорий-и-прав-доступа-в-ubuntu-server).
2. Исключите адреса `192.168.89.205`–`192.168.89.208` из динамического пула DHCP MikroTik. Найдите интерфейс с `192.168.89.203/24` через `ip -br -4 addr` и `sudo netplan get`. Добавьте дополнительные IP к имеющемуся списку `addresses` в Netplan:

   ```yaml
   addresses:
     - 192.168.89.203/24
     - 192.168.89.205/24
     - 192.168.89.206/24
     - 192.168.89.207/24
     - 192.168.89.208/24
   ```

   Сохраните текущие шлюз и DNS. Из консоли Ubuntu VM в Proxmox выполните `sudo sh -c 'umask 022; netplan try'`, проверьте адреса и доступность SSH по `.203`, затем подтвердите изменения.

## Файл Compose и данные

[configs/compose.yaml](../../configs/compose.yaml) содержит конфигурацию проекта. Относительные пути в нём рассчитаны на запуск из `~/docker`.

Для новой установки выполните из корня репозитория:

```bash
mkdir -p ~/docker/{qbittorrent,torrent/temp,picard,lyrion/config,lyrion/playlists}
cp -n configs/compose.yaml ~/docker/docker-compose.yml
if [ ! -e ~/docker/.env ]; then
    install -m 0600 configs/.env.example ~/docker/.env
fi
sudo chown 1001:1001 ~/docker/lyrion/{config,playlists}
```

В `~/docker/.env` задайте свой `IMMICH_DB_PASSWORD`. Для уже работающего Immich сохраните действующий пароль PostgreSQL. API-ключ автосоздания альбомов хранится в `~/docker/immich/api_key.secret`. [Настройка ключа](immich.md#шаг-5-настройка-и-запуск-immich-folder-album-creator).

Для действующей установки сохраните копию Compose, затем перенесите в него нужные изменения вручную. Сохраните имя проекта, имена сервисов и контейнеров, используемые версии образов, UID/GID и каталоги конфигурации и данных. Если сервис Lyrion называется `lms`, используйте это имя в командах ниже и сохраните существующие пути, например `./lms`. Проверьте регистр каталогов музыки. Шаблон использует `/mnt/nas/media/music` и `/mnt/nas/media/wdrst`. Если единственный каталог называется `Music`, укажите его для `/music` и уберите из локальной конфигурации привязку `/wdrst`.

## Запуск

```bash
cd ~/docker
docker compose --profile albums config --quiet
docker compose up -d --no-deps qbittorrent picard lyrion
docker compose up -d immich-server
```

При настройке отдельного сервиса укажите только его имя. qBittorrent и Picard публикуют HTTP на своих IP, а торрент-порт `6881` доступен и по основному IP Ubuntu. Lyrion работает в сети `host`, слушает на `.207:9000` и использует этот IP для обнаружения плееров. [HTTP-порт 80 для Lyrion](lyrion.md#веб-интерфейс-на-порту-80).

Для первого входа в Immich настройте [HTTPS через Caddy](immich-https.md). После создания ключа API запустите автосоздание альбомов. Явное имя сервиса активирует профиль `albums`.

```bash
docker compose up -d --no-deps immich-folder-album-creator
```

## DNS на MikroTik

В `IP → DNS → Static` добавьте или обновите по одной записи типа `A` на каждое имя из [таблицы адресов](../../README.md#адреса). Используйте MikroTik, который отвечает на запросы `.home.arpa` в [схеме DNS через WireGuard](../infrastructure/mikrotik.md). Пример добавления новой записи и обновления существующей:

```routeros
/ip dns static add name=qbittorrent.ocean.home.arpa type=A address=192.168.89.205
/ip dns static set [find where name="immich.ocean.home.arpa" and type=A] address=192.168.89.208
```

Проверьте разрешение имён и откройте сервисы с клиентского устройства. Для работающего стека со старыми IP используйте [инструкцию перехода](../operations/service-address-migration.md).
