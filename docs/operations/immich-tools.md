# Обслуживание фотоархива Immich

Скрипты запускаются на Ubuntu VM 101 с Python 3 и доступом к смонтированному `/mnt/nas/archive`. Примеры даны из корня репозитория. Пользователю нужны права на соответствующие каталоги архива. Для применения переноса также нужен доступ к `docker ps` под той же учётной записью. До операции проверьте этот доступ, если запускаете скрипт от имени `archive_admin`.

## Перенос альбома

[move_album.py](../../scripts/immich/move_album.py) переносит оригиналы из внутреннего хранилища или внешней библиотеки в подкаталог `/mnt/nas/archive/custom`, добивается индексации копий и обновляет состав альбома. Для объединения с существующим альбомом укажите `--target-album` с его точным именем. Используйте API-ключ владельца альбома с правами на чтение и изменение задействованных ассетов, альбомов и внешней библиотеки. В интерактивной оболочке введите ключ без вывода и передайте его через переменную окружения:

```bash
read -rsp 'API-ключ Immich: ' IMMICH_API_KEY
printf '\n'
export IMMICH_API_KEY
python3 scripts/immich/move_album.py 'Отпуск' --target-dir 'Темы/Отпуск' --dry-run
```

Перед применением остановите автосоздание альбомов командой `docker compose --profile albums stop immich-folder-album-creator` из `~/docker`. Держите его остановленным до завершения операции. В следующем примере журнал располагается на локальной файловой системе. При запросе подтверждения удаления оригиналов проверьте результат предыдущих этапов и введите `ДА`.

```bash
python3 scripts/immich/move_album.py 'Отпуск' --target-dir 'Темы/Отпуск' \
    --apply --journal /var/tmp/immich-vacation.sqlite3
```

После прерывания используйте тот же журнал. Параметры альбома и каталога будут прочитаны из него. Путь может указывать и на журнал, созданный до перемещения скрипта в репозитории.

```bash
python3 scripts/immich/move_album.py --apply --resume /var/tmp/immich-vacation.sqlite3
```

После успешного завершения проверьте альбом в Immich и снова запустите автосоздание командой `docker compose up -d --no-deps immich-folder-album-creator` из `~/docker`, если оно работало до переноса. Ключ можно удалить из окружения командой `unset IMMICH_API_KEY`.

## Другие операции

- [export_album.py](../../scripts/immich/export_album.py) копирует оригиналы, сохраняя исходные файлы. Использует API и `IMMICH_API_KEY`. Для просмотра плана выполните `python3 scripts/immich/export_album.py 'Отпуск' /mnt/nas/archive/export --log-file /var/tmp/immich-export.log --dry-run`.
- [normalize_folders.py](../../scripts/immich/normalize_folders.py) предлагает имена вида `YYYYMMDD_CamelCaseName`. Предпросмотр: `python3 scripts/immich/normalize_folders.py --path /mnt/nas/archive/custom/Темы`. Для применения добавьте `--apply`. Флаг `--use-exif` требует Pillow.
- [rename_date_dirs.py](../../scripts/immich/rename_date_dirs.py) меняет `YYYY-MM-DD` на `YYYYMMDD` в именах папок. Предпросмотр: `python3 scripts/immich/rename_date_dirs.py /mnt/nas/archive/custom/Темы --recursive --dry-run`.
- [set-camera-redmi-note-13.sh](../../scripts/immich/set-camera-redmi-note-13.sh) записывает модель камеры Redmi Note 13 в MP4 и MOV с помощью ExifTool от имени `archive_admin`. Пример для отдельной копии файлов: `./scripts/immich/set-camera-redmi-note-13.sh /mnt/nas/archive/custom/Проверка`. Метаданные изменяются на месте.
