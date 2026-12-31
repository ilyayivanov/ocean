# qBittorrent

Настройте и запустите контейнер на Ubuntu VM 101 по [инструкции Docker Compose](compose.md).

## Доступ к медиатеке и первый вход

Проверьте доступ к `/media` с UID и GID контейнера. В журналах при первом запуске выводится временный пароль для веб-интерфейса.

```bash
docker exec -u 1000:1000 qbittorrent ls -la /media
docker logs qbittorrent
```

Запуск `docker exec` от `root` может дать `Permission denied` из-за `Root Squash` на NFS. При проблеме с UID 1000 сверьте владельца, группу и ACL на [TrueNAS](../infrastructure/truenas-acl.md#2-настройка-posix-acl-для-датасета-media-пул-tank).

## Пути загрузок

В `http://qbittorrent.ocean.home.arpa/` откройте **Options → Downloads**.

- В **Default Save Path** укажите `/media`. При добавлении торрента выбирайте нужный подкаталог, например `/media/Movies` или `/media/Shows`.
- Включите **Keep incomplete torrent in** и укажите `/temp`. Незавершённые загрузки хранятся на SSD, готовые файлы переносятся на NAS.
- Если веб-интерфейс отклоняет доменное имя, укажите `qbittorrent.ocean.home.arpa` в **Web UI → Server domains**.
