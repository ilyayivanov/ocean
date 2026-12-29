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

Встроенный HTTPS Jellyfin для этой схемы не требуется. Caddy подключается к HTTP-порту `8096/tcp` контейнера.

## 5. Проверьте подключение

На клиентском устройстве, где есть файл `homeCA.crt`, проверьте HTTPS.

```bash
curl --fail --cacert homeCA.crt \
  https://jellyfin.ocean.home.arpa/health
```

Откройте `https://jellyfin.ocean.home.arpa`, войдите и запустите видео. Повторите проверку через WireGuard. В приложениях Jellyfin указывайте тот же адрес. Браузер или приложение должны доверять `homeCA`. Если HTTPS работает в браузере, но приложение телевизора отклоняет сертификат, проверьте, поддерживает ли устройство установку локального корневого сертификата. [HTTPS и клиенты Jellyfin](https://jellyfin.org/docs/general/post-install/networking/)

## 6. Закройте прямой HTTP-доступ через Proxmox Firewall

После проверки HTTPS разрешите подключения к `192.168.89.204:8096` только с Ubuntu, где работает Caddy (`192.168.89.203`). Правила применяются на сетевом интерфейсе контейнера, поэтому они действуют и для клиентов в той же локальной сети.

### Подготовьте правила до включения firewall

1. При первом включении подготовьте доступ к локальной консоли Proxmox. В **ocean → Firewall → Options** установите **Firewall: No** перед включением на уровне Datacenter. В этой схеме фильтрация нужна контейнеру, и отдельный переключатель узла позволяет сохранить доступ к веб-интерфейсу Proxmox, SSH и серверу ИБП на `3493/tcp`. Проверьте, есть ли другие ВМ или контейнеры, у которых уже включён firewall: настройка Datacenter активирует и их правила. [Первое включение Proxmox Firewall](https://github.com/proxmox/pve-docs/blob/master/pve-firewall.adoc#enabling-the-firewall) · [Настройка firewall только для гостей](https://proxmox.community/32-firewall-1/)
2. В **CT 102 (jellyfin) → Firewall → Options** установите **Input Policy: ACCEPT** и **Output Policy: ACCEPT**, если firewall контейнера настраивается с нуля для ограничения только `8096/tcp`.
3. В **CT 102 → Firewall → Add** добавьте два правила с флажком **Enable**. Расположите их в порядке из таблицы, выше общих правил, которые уже могут разрешать `8096/tcp`.

| Direction | Action | Interface | Source | Protocol | Dest. port |
|---|---|---|---|---|---|
| `IN` | `ACCEPT` | `net0` | `192.168.89.203/32` | `tcp` | `8096` |
| `IN` | `DROP` | `net0` | оставить пустым | `tcp` | `8096` |

Если вы пользуетесь DLNA, добавьте отдельное правило `IN ACCEPT` на `8096/tcp` для IP каждого DLNA-устройства выше строки `DROP`. Такие устройства получают медиаданные по HTTP напрямую от Jellyfin. [DLNA в Jellyfin](https://jellyfin.org/docs/general/post-install/networking/dlna/) · [HTTP-порт DLNA](https://github.com/jellyfin/jellyfin-plugin-dlna/issues/160)

### Включите firewall и проверьте результат

1. В **CT 102 → Network** откройте свойства `net0` и включите **Firewall**.
2. В **CT 102 → Firewall → Options** установите **Firewall: Yes**.
3. В **Datacenter → Firewall → Options** установите **Firewall: Yes**. Для правил контейнера нужны все три переключателя. [Включение firewall для ВМ и контейнеров](https://github.com/proxmox/pve-docs/blob/master/pve-firewall.adoc#enabling-the-firewall-for-vms-and-containers)

С Windows в домашней сети и через WireGuard запустите новые подключения из PowerShell.

```powershell
curl.exe --connect-timeout 5 http://192.168.89.204:8096/health
curl.exe --fail --ssl-revoke-best-effort https://jellyfin.ocean.home.arpa/health
```

Для компьютера без исключения в firewall первый запрос должен завершиться по тайм-ауту, а второй — вернуть `Healthy`. Если HTTPS перестал работать, отключите правило `DROP` в **CT 102 → Firewall**, проверьте, что Caddy обращается к Jellyfin с адреса `192.168.89.203`, и исправьте разрешающее правило. Если при первом включении потерялся доступ к самому Proxmox, верните глобальный переключатель в исходное состояние из локальной консоли Proxmox.

```bash
pvesh set /cluster/firewall/options --enable 0
```

## Продление сертификата

До истечения 365 дней повторите подпись `jellyfin.csr` на Proxmox. Скопируйте обновлённый `jellyfin.crt` на Ubuntu, установите его и принудительно перечитайте конфигурацию Caddy. [Команда `caddy reload`](https://caddyserver.com/docs/command-line#caddy-reload)

```bash
cd ~/jellyfin-tls
sudo install -o root -g caddy -m 0640 jellyfin.crt /etc/caddy/jellyfin/
sudo -u caddy caddy reload --config /etc/caddy/Caddyfile --force
```
