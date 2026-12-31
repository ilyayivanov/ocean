# Docker Compose и IP-адреса сервисов на Ubuntu

На Ubuntu VM 101 (`192.168.89.203`) работает один проект Compose в `~/docker`. Каждому веб-сервису выделен отдельный адрес в домашней сети.

| Сервис | IP на Ubuntu | Веб-адрес |
| --- | --- | --- |
| qBittorrent | `192.168.89.205` | `http://qbittorrent.ocean.home.arpa/` |
| Picard | `192.168.89.206` | `http://picard.ocean.home.arpa/` |
| Lyrion | `192.168.89.207` | `http://lyrion.ocean.home.arpa:9000/` или `http://lyrion.ocean.home.arpa/` [после настройки порта 80](#6-откройте-веб-интерфейс-lyrion-на-порту-80) |
| Immich | `192.168.89.208` | `https://immich.ocean.home.arpa/` |

Jellyfin работает в LXC 102 со своим IP `192.168.89.204`. После [переноса Jellyfin на порт 80](proxmox-truenas-ubuntu-nas-guide.md#шаг-5-перенос-jellyfin-на-порт-80) направьте `jellyfin.ocean.home.arpa` на этот IP и открывайте `http://jellyfin.ocean.home.arpa/`.

## Перенос работающей установки скриптом

Если Docker Compose и Caddy уже настроены, а записи DNS созданы, запустите [скрипт переноса](../scripts/setup-service-addresses.sh) на Ubuntu VM 101 из каталога проекта. Используйте учётную запись владельца `~/docker` с правами `sudo`. Убедитесь, что адреса из таблицы выделены этому серверу в локальной сети.

```bash
./scripts/setup-service-addresses.sh
```

При необходимости `sudo` запросит пароль. Скрипт проверяет Netplan в отдельном каталоге, добавляет дополнительные IP через `ip address add` и записывает их в Netplan для последующих загрузок только после проверки сервисов. Основной IP и маршрут по умолчанию остаются доступны во время переноса. При ошибке скрипт удаляет только добавленные им адреса и восстанавливает изменённые файлы.

После проверки сервисов Ubuntu скрипт подключится к Proxmox как `admin@192.168.89.201` и запустит настройку Jellyfin через `pct exec 102`. По запросу `su` введите пароль `root` на Proxmox. Скрипт проверяет DNS, а записи MikroTik остаются под вашим управлением. Резервные копии файлов Ubuntu сохраняются в `/var/backups/ocean-services/`. Compose при этом перезаписывается в нормализованном YAML с сохранением значений. Комментарии остаются в резервной копии.

## 1. Настройте адреса на Ubuntu

Убедитесь, что адреса `.205`–`.208` свободны и исключены из динамического пула DHCP на MikroTik. Если выбрали другие адреса, подставьте их в Netplan, Compose, Caddy и DNS.

На Ubuntu выполните `ip -br -4 addr` и `sudo netplan get`. Найдите интерфейс с `192.168.89.203/24` и дополните его существующий список `addresses` в файле из `/etc/netplan/`.

```yaml
addresses:
  - 192.168.89.203/24
  - 192.168.89.205/24
  - 192.168.89.206/24
  - 192.168.89.207/24
  - 192.168.89.208/24
```

Сохраните настройки шлюза и DNS. Из консоли Ubuntu VM в Proxmox выполните `sudo sh -c 'umask 022; netplan try'`. Проверьте адреса командой `ip -br -4 addr` и убедитесь, что SSH по-прежнему доступен по `192.168.89.203`, затем подтвердите изменения. [Документация Netplan](https://netplan.readthedocs.io/en/stable/netplan-try/)

## 2. Проверьте конфигурацию Caddy

Если раньше добавляли HTTP-блоки для qBittorrent, Picard или Lyrion, уберите их из `/etc/caddy/Caddyfile`. При переходе Jellyfin на прямой доступ уберите и его блок. Если в Caddy остаются другие сайты на порту 80, добавьте в каждый их блок `bind 192.168.89.203`, чтобы Caddy освободил порт 80 на новых IP. Проверить слушающие сокеты можно командой `sudo ss -ltnp 'sport = :80'`. [Директива bind в Caddy](https://caddyserver.com/docs/caddyfile/directives/bind)

Для Immich используйте действующий сертификат и локальный порт `127.0.0.1:2283`. В его блоке Caddy задайте `bind 192.168.89.208`. При переносе рабочего стека сначала оставьте оба адреса, `bind 192.168.89.203 192.168.89.208`, чтобы клиенты со старой DNS-записью могли подключаться. После смены DNS и истечения её TTL оставьте только `192.168.89.208`. Если HTTPS для Immich ещё не настроен, выполните этот шаг по [инструкции Immich HTTPS](../immich/immich-https-guide.md) после запуска контейнера.

После каждой правки проверьте и перезагрузите Caddy.

```bash
sudo -u caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile &&
    sudo systemctl reload caddy
```

## 3. Подготовьте данные и Compose

Установите Docker и подключите `/mnt/nas/media` по [основной инструкции](proxmox-truenas-ubuntu-nas-guide.md#этап-7-подключение-датасета-media-и-запуск-qbittorrent-в-ubuntu). Перед запуском Immich подготовьте `/mnt/nas/archive` и локальный каталог базы данных по [инструкции Immich](../immich/immich-setup-guide.md#шаг-1-подготовка-директорий-и-прав-доступа-в-ubuntu-server).

```bash
mkdir -p ~/docker/{qbittorrent,torrent/temp,picard,lyrion/config,lyrion/playlists}
cd ~/docker
```

Если Lyrion уже работает под именем `lms`, сохраните его имя сервиса, `container_name`, UID/GID и каталоги конфигурации и плейлистов (`./lms` в прежней инструкции). Примените новые сетевые параметры к этому сервису и замените `lyrion` на `lms` в командах ниже. В примере источники музыки — `/mnt/nas/media/music` и `/mnt/nas/media/wdrst`. Проверьте регистр и доступность путей. Если у вас только `/mnt/nas/media/Music`, используйте его для `/music` и уберите секцию `/wdrst`. Для новой установки с `PUID=1001` и `PGID=1001` задайте права командой `sudo chown 1001:1001 ~/docker/lyrion/{config,playlists}`.

Перед правкой сохраните копию действующего `~/docker/docker-compose.yml`. В существующем проекте сверяйте настройки сервисов с примером и сохраняйте пути к данным, имена сервисов и используемые версии образов. Перед запуском Immich задайте в `~/docker/.env` переменную `IMMICH_DB_PASSWORD`. Для работающего Immich используйте текущий пароль PostgreSQL. Для новой установки задайте длинный случайный пароль, например из букв и цифр. Ограничьте доступ командой `chmod 600 ~/docker/.env`.

Содержимое `~/docker/docker-compose.yml`.

```yaml
services:
  qbittorrent:
    image: lscr.io/linuxserver/qbittorrent:latest
    container_name: qbittorrent
    ports:
      - "192.168.89.205:80:80"
      - 6881:6881
      - 6881:6881/udp
    environment:
      - PUID=1000
      - PGID=1000
      - UMASK=022
      - TZ=Europe/Moscow
      - WEBUI_PORT=80
      - TORRENTING_PORT=6881
    volumes:
      - ./qbittorrent:/config
      - ./torrent/temp:/temp # Буфер активных закачек на SSD
      - type: bind
        source: /mnt/nas/media
        target: /media # Единый датасет media (UID 1000)
        bind:
          propagation: rshared
    restart: unless-stopped

  picard:
    image: jlesage/musicbrainz-picard:latest
    container_name: picard
    ports:
      - "192.168.89.206:80:5800"
    environment:
      - USER_ID=1000
      - GROUP_ID=1000
      - UMASK=027
      - TZ=Europe/Moscow
      - DARK_MODE=1
      - KEEP_APP_RUNNING=1
    volumes:
      - ./picard:/config:rw
      - type: bind
        source: /mnt/nas/media
        target: /storage
        bind:
          propagation: rshared
    restart: unless-stopped

  lyrion:
    image: lmscommunity/lyrionmusicserver:stable
    container_name: lyrion
    network_mode: host
    environment:
      - PUID=1001
      - PGID=1001
      - TZ=Europe/Moscow
      - HTTP_PORT=9000
      - EXTRA_ARGS=--httpaddr 192.168.89.207 --advertiseaddr 192.168.89.207
    volumes:
      - ./lyrion/config:/config:rw
      - ./lyrion/playlists:/playlist:rw
      - /etc/localtime:/etc/localtime:ro
      - /etc/timezone:/etc/timezone:ro
      - type: bind
        source: /mnt/nas/media/music
        target: /music
        read_only: true
        bind:
          propagation: rshared
      - type: bind
        source: /mnt/nas/media/wdrst
        target: /wdrst
        read_only: true
        bind:
          propagation: rshared
    restart: unless-stopped

  immich-server:
    container_name: immich_server
    image: ghcr.io/immich-app/immich-server:release
    user: "1100:1100" # Запуск от имени archive_admin (UID=1100) для записи в /mnt/nas/archive
    ports:
      - "127.0.0.1:2283:2283"
    environment:
      - TZ=Europe/Moscow
      - DB_HOSTNAME=immich_postgres
      - DB_USERNAME=postgres
      - DB_PASSWORD=${IMMICH_DB_PASSWORD:-}
      - DB_DATABASE_NAME=immich
      - REDIS_HOSTNAME=immich_redis
    volumes:
      - /etc/localtime:/etc/localtime:ro
      - type: bind
        source: /mnt/nas/archive/immich
        target: /data # Служебные файлы, миниатюры и загрузки с телефонов
        bind:
          propagation: rshared
      - type: bind
        source: /mnt/nas/archive/custom
        target: /external # Ваш личный архив со своей структурой папок
        read_only: true # Защита от случайного удаления или изменения файлов из Immich
        bind:
          propagation: rshared
    depends_on:
      - immich-redis
      - immich-postgres
    restart: unless-stopped

  immich-redis:
    container_name: immich_redis
    image: docker.io/valkey/valkey:9
    healthcheck:
      test: redis-cli ping || exit 1
    restart: unless-stopped

  immich-postgres:
    container_name: immich_postgres
    image: ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0
    environment:
      - POSTGRES_PASSWORD=${IMMICH_DB_PASSWORD:-}
      - POSTGRES_USER=postgres
      - POSTGRES_DB=immich
      - POSTGRES_INITDB_ARGS=--data-checksums
      - DB_STORAGE_TYPE=SSD
    volumes:
      - ./immich/postgres:/var/lib/postgresql/data # База данных на быстром NVMe SSD
    shm_size: 128mb
    restart: unless-stopped

  immich-folder-album-creator:
    profiles: [albums]
    container_name: immich_folder_album_creator
    image: salvoxia/immich-folder-album-creator:latest
    environment:
      - TZ=Europe/Moscow
      - API_URL=http://immich_server:2283/api
      - API_KEY_FILE=/immich_api_key.secret
      - ROOT_PATH=/external
      - CRON_EXPRESSION=0 * * * *
      - ALBUM_LEVELS=2
      - "ALBUM_SEPARATOR= - "
      - RUN_IMMEDIATELY=true
    volumes:
      - type: bind
        source: ./immich/api_key.secret
        target: /immich_api_key.secret
        read_only: true
        bind:
          create_host_path: false
    depends_on:
      - immich-server
    restart: unless-stopped
```

qBittorrent и Picard используют публикацию портов Docker на выбранных IP. Для qBittorrent порт Web UI внутри контейнера тоже меняется на `80`, как требует образ LinuxServer. Существующие перенаправления торрент-порта `6881` могут продолжать вести на `192.168.89.203`. [Публикация портов Docker](https://docs.docker.com/engine/network/port-publishing/) · [WEBUI_PORT в LinuxServer](https://docs.linuxserver.io/images/docker-qbittorrent/#webui_port-variable)

Сеть `host` сохраняет обнаружение плееров Lyrion. Через `EXTRA_ARGS` Lyrion слушает HTTP на `.207:9000` и объявляет этот IP плеерам. Если адрес сервера прописан на плеере вручную, обновите его на `192.168.89.207`. [Параметры сервера Lyrion](https://github.com/LMS-Community/slimserver/blob/public/9.1/slimserver.pl) · [Скрипт запуска образа](https://github.com/LMS-Community/slimserver-platforms/blob/public/9.1/Docker/start-container.sh)

## 4. Примените конфигурацию

```bash
cd ~/docker
docker compose --profile albums config --quiet
docker compose up -d --no-deps qbittorrent picard lyrion
```

Если настраиваете только один из этих сервисов, укажите в команде только его имя. После подготовки архива и пароля запустите Immich. При первой установке настройте HTTPS перед входом в веб-интерфейс.

```bash
docker compose up -d immich-server
```

Сервис альбомов подключается после [создания ключа API](../immich/immich-setup-guide.md#шаг-4-первичная-настройка-в-веб-интерфейсе-immich-и-получение-api-ключа) и сохранения его в `~/docker/immich/api_key.secret`. Явный запуск активирует профиль `albums` для этого сервиса. [Профили Docker Compose](https://docs.docker.com/compose/how-tos/profiles/)

```bash
docker compose up -d --no-deps immich-folder-album-creator
```

## 5. Обновите DNS на MikroTik

В `IP → DNS → Static` добавьте или обновите по одной записи типа `A` на каждое имя. Используйте тот же MikroTik, который отвечает на запросы `.home.arpa` в вашей [схеме DNS через WireGuard](mikrotik_wireguard_dns_guide.md). Команды ниже рассчитаны на новую запись qBittorrent и на уже существующую запись Immich. Для каждого имени выполните только подходящую команду.

```routeros
/ip dns static add name=qbittorrent.ocean.home.arpa type=A address=192.168.89.205
/ip dns static add name=picard.ocean.home.arpa type=A address=192.168.89.206
/ip dns static add name=lyrion.ocean.home.arpa type=A address=192.168.89.207
/ip dns static set [find where name="immich.ocean.home.arpa" and type=A] address=192.168.89.208
```

Если запись qBittorrent, Picard или Lyrion уже есть, обновите её через `set` по примеру Immich. Если запись Immich ещё не создана, используйте `add`. Если нужен прямой доступ к Jellyfin, его запись должна указывать на `192.168.89.204`. [Статические записи RouterOS](https://help.mikrotik.com/docs/spaces/ROS/pages/37748767/DNS#DNS-DNSStatic)

Откройте веб-адреса из таблицы с клиентского устройства. Если qBittorrent отклоняет запрос к домену из-за проверки заголовка `Host`, добавьте `qbittorrent.ocean.home.arpa` в поле **Web UI → Server domains**. Для Immich проверьте ответ `{"res":"pong"}` на `https://immich.ocean.home.arpa/api/server/ping`. [Настройки Web UI qBittorrent](https://github.com/qbittorrent/wiki/blob/master/Linux-WebUI-HTTPS-with-Let%27s-Encrypt-%26-Caddy2-reverse-proxy.md)

## 6. Откройте веб-интерфейс Lyrion на порту 80

После запуска Lyrion на `192.168.89.207:9000` выполните [скрипт настройки HTTP](../scripts/setup-lyrion-http.sh) из каталога проекта на Ubuntu. Скрипту нужен `nft` из пакета `nftables`. При необходимости `sudo` запросит пароль.

```bash
./scripts/setup-lyrion-http.sh
```

Скрипт настраивает только перенаправление `192.168.89.207:80` на `192.168.89.207:9000` и включает службу `ocean-lyrion-http.service` для загрузки правила после перезагрузки. Веб-интерфейс открывается на `http://lyrion.ocean.home.arpa/`. Плееры продолжают подключаться к порту `9000`. [Перенаправление портов в nftables](https://www.netfilter.org/projects/nftables/manpage.html)

Проверка из домашней сети или через WireGuard.

```bash
curl -fsS -o /dev/null -w '%{http_code}\n' http://lyrion.ocean.home.arpa/
```

Чтобы отключить перенаправление, выполните `sudo systemctl disable --now ocean-lyrion-http.service`.
