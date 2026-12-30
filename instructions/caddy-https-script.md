# HTTPS для домашних сервисов через Caddy и homeCA

Скрипт [setup-https.sh](../scripts/setup-https.sh) выпускает отдельный сертификат на каждое DNS-имя и добавляет сайт к существующему Caddy на Ubuntu (`192.168.89.203`). Все сайты используют порт `443`. Скрипт проверяет сертификат и конфигурацию перед перезагрузкой Caddy. [Настройка Caddy в проекте](../immich/immich-https-guide.md)

| Сервис | DNS-имя | HTTP-адрес для Caddy | Каталог на Ubuntu |
|---|---|---|---|
| Picard | `picard.ocean.home.arpa` | `127.0.0.1:5800` | `~/certs/picard` |
| Lyrion | `lyrion.ocean.home.arpa` | `127.0.0.1:9000` | `~/certs/lyrion` |
| qBittorrent | `qbittorrent.ocean.home.arpa` | `127.0.0.1:8080` | `~/certs/qbittorrent` |

## Подготовка

1. На Ubuntu с Caddy откройте терминал в каталоге проекта. Нужен доступ по SSH к `admin@192.168.89.201` и возможность выполнить `su` в аккаунт `root` на Proxmox. Скрипт использует `/root/certs/homeCA.crt` и `/root/certs/homeCA.key`. При первом SSH-подключении сверьте отпечаток ключа хоста Proxmox перед подтверждением. [Настройка homeCA](proxmox-truenas-ubuntu-nas-guide.md#этап-5-настройка-единого-локального-центра-сертификации-root-ca-и-доверенного-https-для-proxmox-и-truenas) · [Руководство SSH](https://man.openbsd.org/ssh)
2. Откройте терминал дачного MikroTik и добавьте A-записи для нужных сервисов.

   ```routeros
   /ip dns static add name=picard.ocean.home.arpa type=A address=192.168.89.203
   /ip dns static add name=lyrion.ocean.home.arpa type=A address=192.168.89.203
   /ip dns static add name=qbittorrent.ocean.home.arpa type=A address=192.168.89.203
   ```

   Если запись с таким именем уже есть, обновите её адрес в **IP → DNS → Static**. Проверьте с клиента через WireGuard командой `nslookup picard.ocean.home.arpa` и повторите для остальных имён. Все три имени должны указывать на Caddy (`192.168.89.203`). [Настройка DNS через WireGuard](mikrotik_wireguard_dns_guide.md)

## Выпуск и установка

На Ubuntu запустите команду для нужного сервиса из своей обычной учётной записи, чтобы сертификаты попали в ваш `~/certs`.

```bash
./scripts/setup-https.sh setup picard.ocean.home.arpa 127.0.0.1:5800
./scripts/setup-https.sh setup lyrion.ocean.home.arpa 127.0.0.1:9000
./scripts/setup-https.sh setup qbittorrent.ocean.home.arpa 127.0.0.1:8080
```

По запросу `su` введите пароль `root` на Proxmox. Когда скрипт применит конфигурацию Caddy, `sudo` может запросить пароль вашей учётной записи на Ubuntu. Если для входа на Proxmox используется другой адрес или псевдоним из SSH-конфигурации, передайте его последним аргументом, например `admin@ocean.home.arpa`.

Скрипт сохраняет ключ, запрос и сертификат в `~/certs/<сервис>`. При первом запуске он сохраняет публичный сертификат CA в `~/certs/homeCA.crt`, а при следующих сверяет отпечаток с локальной копией. Ключ CA хранится на Proxmox, ключ сервиса — на Ubuntu. Скрипт добавляет импорт в существующий Caddyfile при необходимости и сохраняет блок нового сайта в `/etc/caddy/https-services/`. При ошибке проверки или перезагрузки он восстанавливает предыдущие файлы Caddy. [Импорт файлов в Caddy](https://caddyserver.com/docs/caddyfile/directives/import)

## Проверка

Откройте HTTPS-адрес сервиса на клиентском устройстве, где `homeCA` добавлен в доверенные корневые сертификаты.

- Для Picard откройте `https://picard.ocean.home.arpa` и проверьте, что загружается графический интерфейс. [Reverse proxy для Picard](https://github.com/jlesage/docker-musicbrainz-picard#reverse-proxy)
- Для Lyrion проверьте `https://lyrion.ocean.home.arpa/material`, если установлен Material Skin. HTTPS здесь обслуживает веб-интерфейс. Подключение плееров и их обнаружение используют порты Lyrion. [HTTPS и порты Lyrion](https://lyrion.org/faq/lms/)
- Для qBittorrent проверьте вход в Web UI. Если настроен список **Server domains**, добавьте `qbittorrent.ocean.home.arpa` в этот список и оставьте включённой проверку заголовка Host. Если Web UI разрешает вход без пароля с localhost, отключите это исключение перед подключением Caddy. [Настройка qBittorrent за Caddy](https://github.com/qbittorrent/wiki/blob/master/Linux-WebUI-HTTPS-with-Let%27s-Encrypt-%26-Caddy2-reverse-proxy.md)

Если нужен доступ к Picard и qBittorrent только через HTTPS, после проверки ограничьте публикацию их веб-портов в Docker Compose до loopback. Укажите `"127.0.0.1:5800:5800"` для Picard и `"127.0.0.1:8080:8080"` для qBittorrent, затем пересоздайте соответствующие контейнеры. Для Lyrion сначала проверьте, нужен ли плеерам прямой доступ к порту `9000`. [Порты Lyrion](https://lyrion.org/faq/lms/)

## Продление

Сертификаты действуют 365 дней. Для продления повторите ту же команду `setup`. Скрипт использует существующий ключ сервиса и устанавливает новый сертификат.
