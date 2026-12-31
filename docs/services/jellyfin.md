# Jellyfin в LXC 102

Запуск Jellyfin в непривилегированном LXC-контейнере на Proxmox позволяет безопасно использовать встроенную графику процессора Intel Core i5-14400 (Intel Quick Sync) для перекодирования видео на лету без конфликта драйверов и риска зависания гипервизора.

## Шаг 1. Подготовка хоста Proxmox (монтирование NFS и проверка iGPU)

Выполните команды в консоли узла Proxmox (`ocean` -> `Shell`):

1. **Убедитесь, что видеоядро Intel UHD 730 активно на хосте:**
   ```bash
   ls -l /dev/dri
   ```
   В выводе должны присутствовать устройства `card0` (или `card1`) и `renderD128`.

2. **Установите `nfs-common` на хосте Proxmox (если не установлен) и создайте точку монтирования датасета `media`:**
   ```bash
   apt update && apt install -y nfs-common
   mkdir -p /mnt/nas/media
   ```

3. **Настройте авто-монтирование датасета `media` в режиме «только чтение» (`ro`):**
   Добавьте строку в `/etc/fstab` хоста Proxmox:
   ```bash
   echo "192.168.89.202:/mnt/tank/media /mnt/nas/media nfs ro,defaults,_netdev,x-systemd.automount,x-systemd.idle-timeout=60 0 0" >> /etc/fstab
   systemctl daemon-reload
   systemctl restart mnt-nas-media.automount
   ```
   Проверьте доступность файлов как от имени хоста, так и от имени `UID/GID 1001` (`media_reader`, через утилиту `setpriv`):
   ```bash
   ls -la /mnt/nas/media
   setpriv --reuid=1001 --regid=1001 --clear-groups ls -la /mnt/nas/media
   ```
   *(Примечание: обе команды должны открывать каталог без ошибки `Permission denied`, так как на Этапе 4 для датасета `media` заданы права `750` с группой `1001` (`r-x`), а подготовительный скрипт `lxc-pve-prestart-hook` выполняется от имени `root` хоста).*

---

## Шаг 2. Создание LXC-контейнера для Jellyfin

1. **Скачайте шаблон контейнера Ubuntu 24.04 LTS:**
   * В веб-интерфейсе Proxmox выберите `local (ocean)` -> **CT Templates** -> **Templates**.
   * Найдите `ubuntu-24.04-standard` и нажмите **Download**.

2. **Нажмите `Create CT`** в правом верхнем углу Proxmox и заполните вкладки:
   * **General:**
     * *Node:* `ocean`
     * *CT ID:* `102`
     * *Hostname:* `jellyfin`
     * Поставьте галочку **Unprivileged container** (обязательно для безопасности).
     * Задайте пароль `root` для контейнера.
   * **Template:** выберите скачанный шаблон `ubuntu-24.04-standard`.
   * **Disks:** *Storage:* `local-lvm`, *Disk size:* `20` (GiB — этого хватит для системы, обложек медиатеки и кэша транскодирования на NVMe SSD).
   * **CPU:** *Cores:* `4` (в LXC ядра не блокируются жестко и используются динамически только при необходимости).
   * **Memory:** *Memory (MiB):* `2048` (2 ГБ), *Swap (MiB):* `512`.
   * **Network:**
     * *Bridge:* `vmbr0`
     * *IPv4:* `Static`, адрес `192.168.89.204/24`, *Gateway:* `192.168.89.1`.
   * **DNS:** оставьте *use host settings*.
   * На вкладке **Confirm** снимите галочку **Start after created** и нажмите **Finish**.

3. **Настройте порядок автозапуска контейнера:**
   Перейдите в `102 (jellyfin)` -> **Options** -> **Start/Shutdown order** -> **Edit**, включите **Start at boot** и задайте *Start/Shutdown order* = `2` (чтобы Jellyfin запускался после поднятия TrueNAS `VM 100`).

---

## Шаг 3. Проброс видеоядра Intel (`/dev/dri`) и датасета `media` в LXC 102

В непривилегированном LXC-контейнере ID пользователей внутри контейнера смещены на `100000` относительно хоста (например, внутренний `UID 1001` соответствует `UID 101001` на хосте Proxmox). Чтобы Jellyfin мог корректно работать с правами из TrueNAS (`UID/GID 1001` — `media_reader`) и обращаться к видеокарте (`/dev/dri`), настроим маппинг ID.

1. **Узнайте GID групп `video` и `render` на хосте Proxmox (`ocean` -> `Shell`):**
   ```bash
   getent group video render
   ```
   Запомните числовые значения групп (в современных версиях Proxmox это обычно `video:x:44` и `render:x:104` или `106`).

2. **Откройте конфигурацию контейнера `/etc/pve/lxc/102.conf`:**
   ```bash
   nano /etc/pve/lxc/102.conf
   ```
   Добавьте в конец файла следующие строки (подставив ваши значения GID для `video` и `render` из предыдущего шага, если они отличаются от `44` и `104`):
   ```text
   # Проброс устройства Intel UHD Graphics 730 (Quick Sync)
   dev0: /dev/dri/card0,gid=44
   dev1: /dev/dri/renderD128,gid=104

   # Монтирование датасета media из TrueNAS в режиме Read-Only
   mp0: /mnt/nas/media,mp=/media,ro=1

   # Сопоставление UID/GID 1001 (media_reader) 1-в-1 между хостом и контейнером
   lxc.idmap: u 0 100000 1001
   lxc.idmap: g 0 100000 1001
   lxc.idmap: u 1001 1001 1
   lxc.idmap: g 1001 1001 1
   lxc.idmap: u 1002 101002 64534
   lxc.idmap: g 1002 101002 64534
   ```
   *(Примечание: если в `/dev/dri` на шаге 1 у вас отображался `card1` вместо `card0`, укажите `dev0: /dev/dri/card1,gid=44`).*

3. **Разрешите хосту Proxmox использовать `UID/GID 1001` в пространстве имен контейнеров:**
   ```bash
   echo "root:1001:1" >> /etc/subuid
   echo "root:1001:1" >> /etc/subgid
   ```

---

## Шаг 4. Установка и настройка Jellyfin внутри LXC 102

1. **Запустите контейнер `102 (jellyfin)` и откройте его `Console`** (вход: логин `root` и пароль, заданный при создании).
   *(Примечание: если при запуске возникнет ошибка `pre-start hook`, проверить точную причину можно командой `pct start 102 --debug` в консоли хоста Proxmox).*

2. **Создайте пользователя `media_reader` (`UID=1001`, `GID=1001`) внутри контейнера:**
   ```bash
   groupadd -g 1001 media_reader
   useradd -u 1001 -g 1001 -s /usr/sbin/nologin -M media_reader
   ```

3. **Установите Jellyfin из официального репозитория и драйверы Intel Media Driver (для поддержки 14-го поколения CPU):**
   ```bash
   apt update && apt install -y curl gnupg intel-media-va-driver-non-free vainfo
   curl -fsSL https://repo.jellyfin.org/install-debuntu.sh | bash
   ```

4. **Переведите службу Jellyfin на работу от имени `UID=1001` (`media_reader`) и дайте доступ к видеокарте:**
   * Добавьте пользователя `media_reader` в группы `video` и `render`:
     ```bash
     usermod -aG video,render media_reader
     ```
   * Переопределите пользователя запуска службы через `systemd` и передайте права на каталоги данных и кэша Jellyfin:
     ```bash
     mkdir -p /etc/systemd/system/jellyfin.service.d
     cat << 'EOF' > /etc/systemd/system/jellyfin.service.d/override.conf
     [Service]
     User=media_reader
     Group=media_reader
     EOF

     chown -R 1001:1001 /var/lib/jellyfin /var/cache/jellyfin /var/log/jellyfin /etc/jellyfin
     systemctl daemon-reload
     systemctl restart jellyfin
     ```

5. **Проверьте доступность видеоускорителя и медиатеки внутри контейнера:**
   ```bash
   su -s /bin/bash media_reader -c "vainfo && ls -la /media"
   ```
   Команда `vainfo` должна вывести список поддерживаемых аппаратных кодеков Intel Quick Sync (`VAProfileH264Main`, `VAProfileHEVCMain10`, `VAProfileAV1Profile0` и др.), а `ls -la /media` — содержимое вашего датасета `media` из TrueNAS.

6. **При новой установке завершите первичную настройку по адресу `http://192.168.89.204:8096/`:**
   * Пройдите мастер первичной настройки, создайте учетную запись администратора и добавьте библиотеки, указав пути внутри `/media` (например, `/media/Movies` с типом *Фильмы*, `/media/Shows` с типом *Сериалы*).
   * **Включите аппаратное транскодирование:** откройте **Панель управления** -> **Воспроизведение** -> **Транскодирование**:
     * *Аппаратное ускорение:* выберите **Intel QuickSync (QSV)**.
     * Отметьте галочками аппаратное декодирование для форматов **H264**, **HEVC**, **VP9**, **AV1** и **HEVC 10bit**.
     * Прокрутите вниз и нажмите **Сохранить**.
   * **Включите DLNA-сервер (при необходимости):** перейдите в **Панель управления** -> **DLNA** -> поставьте галочку **Включить сервер DLNA** и нажмите **Сохранить**.

## Шаг 5. Перенос Jellyfin на порт 80

Если запись `jellyfin.ocean.home.arpa` уже настроена, из каталога проекта запустите [скрипт переноса](../../scripts/server/setup-jellyfin-http.sh) командой `./scripts/server/setup-jellyfin-http.sh`. Он подключится к `admin@192.168.89.201` и выполнит настройку внутри LXC через `pct exec 102`. Когда `su` запросит пароль, введите пароль `root` на Proxmox. При неудачном запуске Jellyfin скрипт восстанавливает прежние настройки службы.

Для ручного переноса выполните команды от имени `root` в консоли **LXC 102**. Сначала убедитесь, что порт 80 свободен. Если `ss` показывает слушающий процесс, освободите порт перед переносом.

```bash
ss -ltnp 'sport = :80'
```

Добавьте отдельный файл настроек systemd, чтобы служба могла открыть порт 80 от имени `media_reader`. Настройки пользователя и группы уже заданы на предыдущем шаге. [Документация systemd](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#AmbientCapabilities=)

```bash
install -d /etc/systemd/system/jellyfin.service.d
cat > /etc/systemd/system/jellyfin.service.d/20-http-port.conf <<'EOF'
[Service]
AmbientCapabilities=CAP_NET_BIND_SERVICE
EOF
systemctl daemon-reload
```

Откройте `http://192.168.89.204:8096/` и в **Панель управления → Сеть** установите **локальный порт HTTP** (`Local HTTP port number`) в `80`. Сохраните настройки и перезапустите службу из консоли LXC. [Настройка портов Jellyfin](https://jellyfin.org/docs/general/post-install/networking/#port-bindings)

```bash
systemctl restart jellyfin
ss -ltnp 'sport = :80'
curl --fail http://192.168.89.204/System/Ping
```

Запись `jellyfin.ocean.home.arpa` на MikroTik должна указывать на `192.168.89.204`. Если для LXC действует сетевой фильтр, разрешите `80/tcp` из домашней сети и WireGuard. Откройте `http://jellyfin.ocean.home.arpa/` с клиентского устройства и обновите адрес в приложениях, где был сохранён порт `8096`.
