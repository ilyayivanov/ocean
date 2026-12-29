# HTTPS для Jellyfin на порту 443

Адрес Jellyfin в домашней сети и через WireGuard — `https://jellyfin.ocean.home.arpa`. Используем тот же Caddy на Ubuntu (`192.168.89.203`), который обслуживает Immich. Caddy различает сервисы по имени хоста, поэтому оба могут использовать стандартный порт `443`. Запросы к Jellyfin он отправляет по HTTP в контейнер LXC 102 на `192.168.89.204:8096`. [Настройка Caddy для Immich](../immich/immich-https-guide.md) · [Адреса сайтов в Caddyfile](https://caddyserver.com/docs/caddyfile/concepts#addresses)

## 1. Настройте DNS и проверьте доступ к Jellyfin

Добавьте на дачном MikroTik запись, которая указывает на Ubuntu с Caddy.

```routeros
/ip dns static add name=jellyfin.ocean.home.arpa type=A address=192.168.89.203
```

Для клиентов в локальной сети и через WireGuard нужен доступ к `192.168.89.203` по `443/tcp`. Для Caddy нужен доступ к `192.168.89.204` по `8096/tcp`. Проброс портов из интернета не требуется. [DNS через WireGuard](../instructions/mikrotik_wireguard_dns_guide.md)

На Ubuntu проверьте, что Jellyfin отвечает. После запуска сервера этот запрос должен вернуть HTTP `200`.

```bash
curl --fail --max-time 10 -i http://192.168.89.204:8096/health
```

Если запрос не проходит, проверьте адрес контейнера и правила межсетевого экрана. [Развёртывание Jellyfin в LXC](../instructions/proxmox-truenas-ubuntu-nas-guide.md#этап-8-развертывание-медиа--и-dlna-сервера-jellyfin-в-lxc-контейнере-с-аппаратным-ускорением-intel-uhd-730) · [Эндпоинт проверки состояния Jellyfin](https://jellyfin.org/docs/general/networking/monitoring/)

## 2. Выпустите сертификат через homeCA

На Ubuntu создайте ключ Jellyfin и запрос на подпись.

```bash
mkdir -p ~/jellyfin-tls
cd ~/jellyfin-tls
umask 077
openssl req -new -newkey rsa:2048 -nodes \
  -keyout jellyfin.key -out jellyfin.csr \
  -subj '/CN=jellyfin.ocean.home.arpa'
```

Скопируйте `jellyfin.csr` в `/root/certs` на Proxmox и подпишите его существующим `homeCA`. Закрытый ключ `homeCA.key` храните на Proxmox. [Настройка домашнего центра сертификации](../instructions/proxmox-truenas-ubuntu-nas-guide.md#этап-5-настройка-единого-локального-центра-сертификации-root-ca-и-доверенного-https-для-proxmox-и-truenas)

```bash
cd /root/certs
cat > jellyfin.ext <<'EOF'
basicConstraints = CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = DNS:jellyfin.ocean.home.arpa
EOF

openssl x509 -req -in jellyfin.csr \
  -CA homeCA.crt -CAkey homeCA.key -CAcreateserial \
  -out jellyfin.crt -days 365 -sha256 -extfile jellyfin.ext
```

Верните `jellyfin.crt` в `~/jellyfin-tls` на Ubuntu и установите сертификат и ключ для службы Caddy.

```bash
cd ~/jellyfin-tls
sudo install -d -o root -g caddy -m 0750 /etc/caddy/jellyfin
sudo install -o root -g caddy -m 0640 jellyfin.crt jellyfin.key /etc/caddy/jellyfin/
```

## 3. Добавьте Jellyfin в Caddy

В `/etc/caddy/Caddyfile` на Ubuntu добавьте этот блок после блока Immich. Для этой схемы подходит глобальная настройка `auto_https disable_redirects` из инструкции Immich. Она позволяет обойтись без HTTP-порта для автоматического перенаправления. Caddy передаёт заголовки `X-Forwarded-*` и поддерживает WebSocket через `reverse_proxy`. [Jellyfin за Caddy](https://jellyfin.org/docs/general/post-install/networking/reverse-proxy/caddy/) · [Директива `reverse_proxy`](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

```caddyfile
https://jellyfin.ocean.home.arpa {
    tls /etc/caddy/jellyfin/jellyfin.crt /etc/caddy/jellyfin/jellyfin.key
    reverse_proxy 192.168.89.204:8096
}
```

Перечитайте конфигурацию после успешной проверки.

```bash
sudo -u caddy caddy validate --config /etc/caddy/Caddyfile &&
  sudo systemctl reload caddy
```

## 4. Укажите доверенный прокси в Jellyfin

В панели администратора Jellyfin откройте **Сеть → Известные прокси (Known Proxies)**. Добавьте `192.168.89.203`, сохраните настройку и перезапустите Jellyfin. Это позволит Jellyfin использовать исходный IP клиента и схему HTTPS из заголовков Caddy. Если Jellyfin должен считать клиентов WireGuard локальными, добавьте их адресный диапазон в **Локальные сети (Local Networks)**. [Доверенные прокси Jellyfin](https://jellyfin.org/docs/general/post-install/networking/reverse-proxy/#forwarded-for-headers) · [Настройки сети Jellyfin](https://jellyfin.org/docs/general/post-install/networking/)

Встроенный HTTPS Jellyfin для этой схемы не требуется. Если ограничиваете прямой доступ к `8096/tcp`, оставьте доступ для Ubuntu с Caddy и для локальных DLNA-устройств, если они используются. DLNA обнаруживает сервер отдельно и получает медиаданные по HTTP напрямую от Jellyfin. [DLNA в Jellyfin](https://jellyfin.org/docs/general/post-install/networking/dlna/) · [HTTP-порт DLNA](https://github.com/jellyfin/jellyfin-plugin-dlna/issues/160)

## 5. Проверьте подключение

На клиентском устройстве, где есть файл `homeCA.crt`, проверьте HTTPS.

```bash
curl --fail --cacert homeCA.crt \
  https://jellyfin.ocean.home.arpa/health
```

Откройте `https://jellyfin.ocean.home.arpa`, войдите и запустите видео. Повторите проверку через WireGuard. В приложениях Jellyfin указывайте тот же адрес. Браузер или приложение должны доверять `homeCA`. Если HTTPS работает в браузере, но приложение телевизора отклоняет сертификат, проверьте, поддерживает ли устройство установку локального корневого сертификата. [HTTPS и клиенты Jellyfin](https://jellyfin.org/docs/general/post-install/networking/)

## Продление сертификата

До истечения 365 дней повторите подпись `jellyfin.csr` на Proxmox. Скопируйте обновлённый `jellyfin.crt` на Ubuntu, установите его и принудительно перечитайте конфигурацию Caddy. [Команда `caddy reload`](https://caddyserver.com/docs/command-line#caddy-reload)

```bash
cd ~/jellyfin-tls
sudo install -o root -g caddy -m 0640 jellyfin.crt /etc/caddy/jellyfin/
sudo -u caddy caddy reload --config /etc/caddy/Caddyfile --force
```
