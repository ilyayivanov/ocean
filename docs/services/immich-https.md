# HTTPS для Immich на порту 443

Immich открывается по адресу `https://immich.ocean.home.arpa` в домашней сети и через WireGuard. Caddy на выделенном адресе Ubuntu (`192.168.89.208`) принимает HTTPS и передаёт запросы контейнеру по `127.0.0.1:2283`.

## Подготовка

- На Ubuntu должны работать Immich и служба Caddy. Порт сервиса `immich-server` в `~/docker/docker-compose.yml` должен быть опубликован как `"127.0.0.1:2283:2283"`. Если меняли его, примените настройки командой `cd ~/docker && docker compose up -d --no-deps immich-server`. [Установка Immich](immich.md) · [Установка Caddy](https://caddyserver.com/docs/install#debian-ubuntu-raspbian)
- На Proxmox нужны файлы `/root/certs/homeCA.crt` и `/root/certs/homeCA.key`, доступ по SSH к `admin@192.168.89.201` и возможность переключиться на `root` через `su`. [Настройка homeCA](../infrastructure/home-ca.md)
- Добавьте адрес `192.168.89.208` в Ubuntu и настройте DNS согласно [общей инструкции Docker Compose](compose.md). Клиентам нужен доступ к этому IP по `443/tcp`.

## Запуск скрипта

На Ubuntu запустите [скрипт настройки HTTPS](../../scripts/server/setup-https.sh) из каталога проекта под своей обычной учётной записью.

```bash
./scripts/server/setup-https.sh setup
```

По запросу `su` введите пароль `root` на Proxmox. Для применения конфигурации может понадобиться пароль `sudo` на Ubuntu. Другой адрес Proxmox или SSH-псевдоним можно указать аргументом команды `setup`.

Скрипт подпишет сертификат через `homeCA`, сохранит файлы Immich в `~/certs/immich` и публичный сертификат CA в `~/certs/homeCA.crt`. Затем он запишет в `/etc/caddy/Caddyfile` единственный блок Immich, проверит конфигурацию и перезагрузит Caddy.

## Привязка Caddy

Добавьте `bind 192.168.89.208` внутрь блока `https://immich.ocean.home.arpa` в `/etc/caddy/Caddyfile`. Сохраните существующие параметры `tls` и `reverse_proxy 127.0.0.1:2283`.

```bash
sudo -u caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile &&
    sudo systemctl reload caddy
sudo ss -ltnp 'sport = :443'
```

Проверьте, что Caddy слушает HTTPS на `192.168.89.208:443`.

## Проверка

С клиентского устройства, где есть файл `homeCA.crt`, выполните:

```bash
curl --fail --cacert homeCA.crt https://immich.ocean.home.arpa/api/server/ping
```

Ожидаемый ответ — `{"res":"pong"}`. Откройте `https://immich.ocean.home.arpa` в браузере или приложении. Клиентское устройство должно доверять `homeCA`. [Доверие к локальному CA в Immich для Android](https://github.com/immich-app/immich/issues/29041)

## Продление сертификата

До истечения 365 дней повторите `./scripts/server/setup-https.sh setup`. Скрипт использует существующий ключ Immich и устанавливает новый сертификат.

Скрипт заново записывает `/etc/caddy/Caddyfile`. Перед запуском сохраните его копию. После запуска верните [привязку Caddy](#привязка-caddy) к выделенному IP, восстановите остальные действующие блоки из копии, проверьте и перезагрузите Caddy, затем повторите [клиентскую проверку HTTPS](#проверка).
