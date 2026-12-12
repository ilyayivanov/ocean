# Настройка MusicBrainz Picard и Lyrion Music Server для классической музыки (Docker / Ubuntu Server)

Данная инструкция дополняет основную конфигурацию домашнего сервера (`VM 101 — Ubuntu Server 192.168.89.203`) и обеспечивает развертывание теггера **MusicBrainz Picard** и медиасервера **Lyrion Music Server (LMS 9.0+)** с корректным разграничением прав доступа (`media_admin` `1000:1000` для записи и `media_reader` `1000:1001` для чтения).

---

## 1. Развертывание контейнеров в Docker

1. **Подключитесь к Ubuntu Server по SSH и создайте рабочие директории:**
   ```bash
   mkdir -p ~/docker/picard ~/docker/lms/config ~/docker/lms/playlists
   cd ~/docker
   ```

2. **Добавьте сервисы `picard` и `lms` в файл `~/docker/docker-compose.yml`:**
   ```yaml
   services:
     qbittorrent:
       image: lscr.io/linuxserver/qbittorrent:latest
       container_name: qbittorrent
       ports:
         - 8080:8080 # Веб-интерфейс qBittorrent
         - 6881:6881
         - 6881:6881/udp
       environment:
         - PUID=1000
         - PGID=1000
         - UMASK=027
         - TZ=Europe/Moscow
         - WEBUI_PORT=8080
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
         - 5800:5800 # Веб-интерфейс Picard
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

     lms:
       image: lmscommunity/lyrionmusicserver:stable
       container_name: lms
       network_mode: host
       environment:
         - PUID=1000
         - PGID=1001
         - TZ=Europe/Moscow
         - HTTP_PORT=9000
       volumes:
         - ./lms/config:/config:rw
         - ./lms/playlists:/playlist:rw
         - type: bind
           source: /mnt/nas/media/Music
           target: /music
           read_only: true
           bind:
             propagation: rshared
       restart: unless-stopped
   ```

3. **Запустите обновленный стек:**
   ```bash
   docker compose up -d
   ```
   * Веб-интерфейс **MusicBrainz Picard**: `http://192.168.89.203:5800`
   * Веб-интерфейс **Lyrion Music Server**: `http://192.168.89.203:9000`

---

## 2. Настройка MusicBrainz Picard под Lyrion 9.0+

Начиная с версии 9.0, Lyrion имеет нативную поддержку классической музыки и использует следующие теги:
* `COMPOSER` — композитор (группировка в разделе *Композиторы*).
* `WORK` — название крупного произведения целиком (объединяет все части в единый блок внутри альбома).
* `TITLE` — название конкретной части (например, *I. Allegro con brio*).
* `CONDUCTOR` — дирижер.
* `ARTIST` / `ALBUMARTIST` — солисты и оркестр (сохраняются без подмены на композитора).

### Шаг 1. Плагины и обложки
1. Откройте **Options -> Options... -> Plugins**, установите и включите плагин **Classical Extras**. В его настройках активируйте заполнение тегов произведения и частей (*Populate Work & Movement tags*).
2. Перейдите в **Options -> Options... -> Cover Art**:
   * Включите **Save cover images as separate files** и укажите имя файла `cover` (сохраняет `cover.jpg` рядом с треками — стандартный формат для Lyrion).

### Шаг 2. Скрипт переименования файлов (File Naming Script)
Откройте **Options -> Options... -> File Naming**:
1. Включите **Move files when saving** и укажите целевой каталог: `/storage/Music`.
2. Включите **Rename files when saving**.
3. Нажмите **Edit file naming script...** и вставьте скрипт:

```text
$noop(--- Корневая папка: Композитор, иначе Исполнитель альбома ---)
$set(_root_artist,$if2(%composer%,%albumartist%,%artist%,Unknown Composer))
$set(_root_artist,$rreplace(%_root_artist%,[\\/:*?"<>|],_))

$noop(--- Папка альбома: Альбом [Дирижер/Исполнитель] (Год) ---)
$set(_album_folder,$if2(%album%,Unknown Album))
$set(_performer,$if(%conductor%,%conductor%,%albumartist%))
$if($and(%_performer%,$ne(%_performer%,%_root_artist%)),
    $set(_album_folder,%_album_folder% [%_performer%])
)
$if(%date%,$set(_album_folder,%_album_folder% \($left(%date%,4)\)))
$set(_album_folder,$rreplace(%_album_folder%,[\\/:*?"<>|],_))

$noop(--- Имя файла: Диск-Трек. Произведение - Часть ---)
$set(_disc_track,$if($gt(%totaldiscs%,1),%discnumber%-,)$num(%tracknumber%,2))
$set(_track_title,$if($and(%work%,$ne(%work%,%title%)),%work% - %title%,%title%))
$set(_track_title,$rreplace(%_track_title%,[\\/:*?"<>|],_))

%_root_artist%/%_album_folder%/%_disc_track%. %_track_title%
```

### Шаг 3. Скрипт нормализации тегов (Tagging Script)
Откройте **Options -> Options... -> Scripting**, нажмите **Add new script**, назовите его `Classical for Lyrion` и вставьте скрипт (очищает `TITLE` от дублирования названия произведения, если оно уже записано в тег `WORK`):

```text
$noop(--- Если заполнено поле WORK и TITLE начинается с него, оставляем в TITLE только название части ---)
$if($and(%work%,%title%),
    $set(_work_escaped,$rreplace(%work%,\([\\^$.|?*+\(\)\[\]{}]\),\\$1))
    $set(title,$rreplace(%title%,^%_work_escaped%[:\s\-–—]+,))
)

$noop(--- Передаем сортировку композитора и дирижера для корректного алфавитного списка в LMS ---)
$if(%composersort%,$set(composersort,%composersort%))
$if(%conductorsort%,$set(conductorsort,%conductorsort%))
```

---

## 3. Базовая настройка Lyrion Music Server (`http://192.168.89.203:9000`)

1. **Основные настройки (Settings -> Basic Settings):**
   * Папка медиатеки (*Media Folders*): `/music`
   * Папка плейлистов (*Playlists Folder*): `/playlist`
2. **Настройки классики (Settings -> My Music):**
   * Включите группировку произведений по тегу `WORK` (*Group Classical Works*).
   * Отметьте отображение ролей **Композиторы (Composers)** и **Дирижеры (Conductors)** в главном меню.
3. **Современный интерфейс (Settings -> Manage Plugins):**
   * Установите плагин **Material Skin** и перезапустите сервер по запросу. После активации современный адаптивный интерфейс (включая мобильную версию) станет доступен по адресу `http://192.168.89.203:9000/material`.
