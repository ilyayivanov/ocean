# Руководство по развертыванию Immich в Docker Compose (без модуля распознавания объектов)

Данная инструкция составлена в едином стиле с основным руководством для вашей конфигурации (Ubuntu Server `192.168.89.203`, TrueNAS `192.168.89.202`, датасет `safe/archive` смонтирован в `/mnt/nas/archive`).

В данной конфигурации:
* **Контейнер машинного обучения (`immich-machine-learning`) полностью исключен**, что экономит ~1.5–2 ГБ ОЗУ и не нагружает процессор при загрузке фото.
* **База данных PostgreSQL** размещается строго на быстром локальном NVMe SSD виртуальной машины (`~/docker/immich/postgres`), так как работа БД поверх сетевой NFS-шары нестабильна.
* **Служебные файлы Immich** (загрузки с мобильных устройств, миниатюры, перекодированные видео) хранятся в `/mnt/nas/archive/immich`.
* **Ваш личный фотоархив** со своей структурой папок хранится в `/mnt/nas/archive/custom` и подключается к Immich как внешняя библиотека в режиме «только чтение» (`ro`).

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

Добавьте три сервиса Immich (`immich-server`, `immich-redis`, `immich-postgres`) к уже работающему `qbittorrent`. Замените `НАДЕЖНЫЙ_ПАРОЛЬ_БД` на свой пароль (используйте только латинские буквы и цифры, без спецсимволов):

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

## Шаг 3. Запуск только новых контейнеров (без перезапуска `qbittorrent`)

Чтобы развернуть только сервисы Immich и не затрагивать уже работающий `qbittorrent`, укажите имена новых сервисов в команде запуска:

```bash
cd ~/docker
docker compose up -d immich-server immich-redis immich-postgres
```

### Полезные команды управления:
* **Запустить новые сервисы, гарантированно не пересоздавая уже работающие:**
  ```bash
  docker compose up -d --no-recreate
  ```
* **Перезапустить только `immich-server` после правки его секции (не трогая БД и Redis):**
  ```bash
  docker compose up -d --no-deps immich-server
  ```

---

## Шаг 4. Первичная настройка в веб-интерфейсе Immich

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
   * Нажмите **Сканировать** (*Scan*), чтобы Immich проиндексировал существующие фото и видео и построил превью (сохранив их в `/mnt/nas/archive/immich/thumbs`) без копирования или изменения оригиналов.
