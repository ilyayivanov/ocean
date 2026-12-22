# Руководство по развертыванию Immich в Docker Compose (без модуля распознавания объектов и с автосозданием альбомов)

Данная инструкция составлена в едином стиле с основным руководством для вашей конфигурации (Ubuntu Server `192.168.89.203`, TrueNAS `192.168.89.202`, датасет `safe/archive` смонтирован в `/mnt/nas/archive`).

В данной конфигурации:
* **Контейнер машинного обучения (`immich-machine-learning`) полностью исключен**, что экономит ~1.5–2 ГБ ОЗУ и не нагружает процессор при загрузке фото.
* **База данных PostgreSQL** размещается строго на быстром локальном NVMe SSD виртуальной машины (`~/docker/immich/postgres`), так как работа БД поверх сетевой NFS-шары нестабильна.
* **Служебные файлы Immich** (загрузки с мобильных устройств, миниатюры, перекодированные видео) хранятся в `/mnt/nas/archive/immich`.
* **Ваш личный фотоархив** со своей структурой папок хранится в `/mnt/nas/archive/custom` и подключается к Immich как внешняя библиотека в режиме «только чтение» (`ro`).
* **Контейнер `immich-folder-album-creator`** автоматически создает и обновляет альбомы в Immich на основе 2-го уровня вложенности папок внутри `/external`, рекурсивно объединяя все вложенные подпапки без копирования файлов.

---

## Шаг 1. Подготовка директорий и прав доступа в Ubuntu Server

Выполните команды в терминале Ubuntu Server (`192.168.89.203`):

1. **Создайте локальный каталог для базы данных PostgreSQL на SSD и назначьте владельца `archive_admin` (`UID=1100`, `GID=1100`):**
   ```bash
   mkdir -p ~/docker/immich/postgres
   sudo chown -R 1100:1100 ~/docker/immich/postgres
   ```

2. **Проверьте доступ к смонтированному датасету `/mnt/nas/archive` и создайте раздельные подкаталоги:**
   ```bash
   sudo -u archive_admin ls -la /mnt/nas/archive
   sudo -u archive_admin mkdir -p /mnt/nas/archive/immich /mnt/nas/archive/custom
   ```
   *(Примечание: создание каталогов от имени `archive_admin` гарантирует, что в TrueNAS они сразу получат нужного владельца `UID=1100` и права доступа `750`).*

---

## Шаг 2. Обновление файла `~/docker/docker-compose.yml`

Откройте существующий файл конфигурации:
```bash
nano ~/docker/docker-compose.yml
```

Добавьте три основных сервиса Immich (`immich-server`, `immich-redis`, `immich-postgres`) к уже работающему `qbittorrent`. Замените `НАДЕЖНЫЙ_ПАРОЛЬ_БД` на свой пароль (используйте только латинские буквы и цифры, без спецсимволов):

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
      - UMASK=022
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

  immich-server:
    container_name: immich_server
    image: ghcr.io/immich-app/immich-server:release
    user: "1100:1100" # Запуск от имени archive_admin (UID=1100) для записи в /mnt/nas/archive
    ports:
      - 2283:2283 # Веб-интерфейс и API Immich
    environment:
      - TZ=Europe/Moscow
      - DB_HOSTNAME=immich_postgres
      - DB_USERNAME=postgres
      - DB_PASSWORD=НАДЕЖНЫЙ_ПАРОЛЬ_БД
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
      - POSTGRES_PASSWORD=НАДЕЖНЫЙ_ПАРОЛЬ_БД
      - POSTGRES_USER=postgres
      - POSTGRES_DB=immich
      - POSTGRES_INITDB_ARGS=--data-checksums
      - DB_STORAGE_TYPE=SSD
    volumes:
      - ./immich/postgres:/var/lib/postgresql/data # База данных на быстром NVMe SSD
    shm_size: 128mb
    restart: unless-stopped
```

**Ключевые особенности конфигурации:**
* **`user: "1100:1100"`:** Позволяет `immich-server` записывать файлы в NFS-шару `/mnt/nas/archive/immich` от имени `archive_admin` без ошибок `Permission denied`.
* **`propagation: rshared`:** Обеспечивает корректную работу с `x-systemd.automount` в `/etc/fstab`.
* **`read_only: true` для `/external`:** Позволяет свободно управлять файлами в `/mnt/nas/archive/custom` с ПК или телефона по SMB, защищая оригиналы от случайного изменения или удаления через интерфейс Immich.

---

## Шаг 3. Запуск базовых контейнеров Immich (без перезапуска `qbittorrent`)

Чтобы развернуть сервисы Immich и не затрагивать уже работающий `qbittorrent`, укажите имена новых сервисов в команде запуска:

```bash
cd ~/docker
docker compose up -d immich-server immich-redis immich-postgres
```

---

## Шаг 4. Первичная настройка в веб-интерфейсе Immich и получение API-ключа

1. **Создайте учетную запись администратора:**
   * Откройте в браузере `http://192.168.89.203:2283` и пройдите мастер создания первого пользователя.

2. **Отключите модуль машинного обучения (распознавание объектов/лиц):**
   * Нажмите на иконку профиля в правом верхнем углу -> **Администрирование** (*Administration*) -> **Настройки** (*Settings*) -> **Настройки машинного обучения** (*Machine Learning Settings*).
   * Переведите главный переключатель **Включено** (*Enabled*) в положение **Выкл** и нажмите **Сохранить** (это избавит логи от ошибок недоступности ML-сервера).

3. **Подключите ваш архив `/mnt/nas/archive/custom` как внешнюю библиотеку:**
   * Перейдите в **Администрирование** (*Administration*) -> **Внешние библиотеки** (*External Libraries*).
   * Нажмите **Создать библиотеку** (*Create Library*), выберите владельца (вашу учетную запись) и укажите путь импорта:
     ```text
     /external
     ```
   * Убедитесь, что в параметрах библиотеки не заданы шаблоны исключения (*Exclusion Patterns*), блокирующие вложенные подпапки.
   * Нажмите **Сканировать** (*Scan*), чтобы Immich рекурсивно проиндексировал все существующие фото и видео (включая все вложенные подпапки) и построил превью в `/mnt/nas/archive/immich/thumbs` без копирования оригиналов. Дождитесь завершения первичной индексации файлов.

4. **Создайте API-ключ для автоматического создания альбомов:**
   * Нажмите на иконку профиля в правом верхнем углу -> **Настройки учетной записи** (*Account Settings*) -> **Ключи API** (*API Keys*).
   * Нажмите **Новый ключ API** (*New API Key*), задайте понятное имя (например, `folder-album-creator`).
   * Выберите права доступа (или оставьте полный доступ — **All**, так как скрипт работает локально внутри Docker-сети и требует прав на чтение ассетов и управление альбомами: `album.read`, `album.create`, `album.update`, `asset.read`).
   * Скопируйте и сохраните сгенерированный ключ (после закрытия окна посмотреть его повторно будет невозможно).

---

## Шаг 5. Настройка и запуск `immich-folder-album-creator`

Сервис `immich-folder-album-creator` периодически опрашивает API Immich, анализирует пути файлов во внешней библиотеке `/external` и автоматически создает одноименные альбомы.

1. **Сохраните API-ключ в защищенный файл секрета на хосте:**
   Выполните в терминале Ubuntu Server (подставьте ваш ключ вместо `ВАШ_API_КЛЮЧ`):
   ```bash
   mkdir -p ~/docker/immich
   echo -n "ВАШ_API_КЛЮЧ" > ~/docker/immich/api_key.secret
   chmod 600 ~/docker/immich/api_key.secret
   ```

2. **Добавьте сервис `immich-folder-album-creator` в `~/docker/docker-compose.yml`:**
   Откройте `nano ~/docker/docker-compose.yml` и добавьте в блок `services:` (после `immich-postgres`) следующую секцию:

   ```yaml
     immich-folder-album-creator:
       container_name: immich_folder_album_creator
       image: salvoxia/immich-folder-album-creator:latest
       environment:
         - TZ=Europe/Moscow
         - API_URL=http://immich_server:2283/api
         - API_KEY_FILE=/immich_api_key.secret
         - ROOT_PATH=/external
         - CRON_EXPRESSION=0 * * * *
         - ALBUM_LEVELS=2
         - ALBUM_SEPARATOR= - 
         - RUN_IMMEDIATELY=true
       volumes:
         - ./immich/api_key.secret:/immich_api_key.secret:ro
       depends_on:
         - immich-server
       restart: unless-stopped
   ```

   **Пояснение параметров `immich-folder-album-creator` и логики рекурсии:**
   * **`API_URL=http://immich_server:2283/api`:** Обращение напрямую к контейнеру `immich_server` по внутренней сети Docker.
   * **`ROOT_PATH=/external`:** Должен строго совпадать с путем импорта внешней библиотеки внутри контейнера `immich_server`.
   * **`CRON_EXPRESSION=0 * * * *`:** Расписание автоматической синхронизации альбомов (в данном примере — каждый час в 00 минут).
   * **`RUN_IMMEDIATELY=true`:** Запускает проверку и создание альбомов сразу при старте или перезапуске контейнера, не дожидаясь срабатывания расписания cron.
   * **`ALBUM_LEVELS=2` и `ALBUM_SEPARATOR= - `:** Задают глубину формирования имен альбомов по 2-му уровню вложенности от `/external`. **Рекурсивный сбор включен по умолчанию** — все файлы внутри папок на 3-м, 4-м и более глубоких уровнях автоматически объединяются в альбом 2-го уровня:
     * `/external/2025/Отпуск/IMG_001.jpg` -> альбом **`2025 - Отпуск`**
     * `/external/2025/Отпуск/День 1/RAW/IMG_002.jpg` -> тот же альбом **`2025 - Отпуск`**
     * `/external/2025/IMG_003.jpg` (файл лежит выше 2-го уровня) -> альбом **`2025`**
     * *Альтернатива (`ALBUM_LEVELS=2,2`):* Если нужно использовать в названии альбома **только** имя папки 2-го уровня (например, `Отпуск` вместо `2025 - Отпуск`), укажите `ALBUM_LEVELS=2,2`. Рекурсивный сбор всех вложенных подпапок при этом сохранится, а файлы, лежащие напрямую в папках 1-го уровня (`/external/2025/`), будут пропущены.
   * *Примечание:* Самому контейнеру `immich-folder-album-creator` не требуется монтировать `/mnt/nas/archive/custom`, так как пути к файлам он получает напрямую из базы данных Immich через API.

3. **Запустите новый контейнер и проверьте логи:**
   ```bash
   cd ~/docker
   docker compose up -d --no-recreate immich-folder-album-creator
   docker logs -f immich_folder_album_creator
   ```
   В логах должно отобразиться успешное подключение к серверу Immich, подсчет ассетов в `/external` и список созданных альбомов.

---

## Полезные команды управления стеком

* **Запустить новые сервисы, гарантированно не пересоздавая уже работающие:**
  ```bash
  docker compose up -d --no-recreate
  ```
* **Принудительно запустить синхронизацию альбомов вручную (не дожидаясь cron):**
  ```bash
  docker exec immich_folder_album_creator /script/immich_auto_album.sh
  ```
* **Перезапустить только `immich-folder-album-creator` после изменения правил именования альбомов (`ALBUM_LEVELS` и др.):**
  ```bash
  docker compose up -d --no-deps immich-folder-album-creator
  ```
* **Перезапустить только `immich-server` после правки его секции (не трогая БД и Redis):**
  ```bash
  docker compose up -d --no-deps immich-server
  ```
