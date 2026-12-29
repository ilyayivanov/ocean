# HTTPS для Immich на порту 443

Адрес Immich в домашней сети и через WireGuard — `https://immich.ocean.home.arpa`. Caddy на Ubuntu (`192.168.89.203`) принимает HTTPS на стандартном порту `443` и передаёт запросы Immich на `127.0.0.1:2283`. Тот же Caddy может обслуживать Jellyfin на порту `443` по другому имени. [Настройка HTTPS для Jellyfin](../jellyfin/jellyfin-https-guide.md)

Инструкция предполагает, что Immich уже развёрнут через Docker Compose, а на Proxmox есть локальный центр сертификации `homeCA`. [Установка Immich](immich-setup-guide.md) · [Настройка `homeCA`](../instructions/proxmox-truenas-ubuntu-nas-guide.md#этап-5-настройка-единого-локального-центра-сертификации-root-ca-и-доверенного-https-для-proxmox-и-truenas)

## 1. Настройте DNS и доступ по сети

На дачном MikroTik добавьте статическую DNS-запись:

```routeros
/ip dns static add name=immich.ocean.home.arpa type=A address=192.168.89.203
```

Устройства в домашней сети и через WireGuard должны получать для этого имени адрес `192.168.89.203`. Если на Ubuntu или MikroTik действует фильтрация между этими сетями, разрешите им подключаться к `192.168.89.203` по `443/tcp`. Проброс портов из интернета для этой схемы не требуется. [DNS в RouterOS](https://manual.mikrotik.com/docs/network-management/dns/) · [Настройка DNS через WireGuard](../instructions/mikrotik_wireguard_dns_guide.md)

## 2. Выпустите сертификат для Immich

На Ubuntu создайте ключ и запрос на подпись:

```bash
mkdir -p ~/immich-tls
cd ~/immich-tls
umask 077
openssl req -new -newkey rsa:2048 -nodes \
  -keyout immich.key -out immich.csr \
  -subj '/CN=immich.ocean.home.arpa'
```

Скопируйте `immich.csr` в `/root/certs` на Proxmox. В консоли Proxmox подпишите запрос существующим `homeCA`:

```bash
cd /root/certs
cat > immich.ext <<'EOF'
basicConstraints = CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = DNS:immich.ocean.home.arpa
EOF

openssl x509 -req -in immich.csr \
  -CA homeCA.crt -CAkey homeCA.key -CAcreateserial \
  -out immich.crt -days 365 -sha256 -extfile immich.ext
```

Скопируйте `immich.crt` обратно в `~/immich-tls` на Ubuntu. Храните `homeCA.key` на Proxmox и `immich.key` на Ubuntu. Сертификат действует 365 дней и привязан к имени `immich.ocean.home.arpa`.

## 3. Настройте Caddy

Установите Caddy на Ubuntu как системную службу. Если Caddy уже установлен, используйте существующую службу. [Установка Caddy на Ubuntu](https://caddyserver.com/docs/install#debian-ubuntu-raspbian)

Установите сертификат и ключ с правами на чтение для службы:

```bash
cd ~/immich-tls
sudo install -d -o root -g caddy -m 0750 /etc/caddy/immich
sudo install -o root -g caddy -m 0640 immich.crt immich.key /etc/caddy/immich/
```

Если Caddy выделен под Immich, замените стандартную конфигурацию `/etc/caddy/Caddyfile` следующим содержимым. HTTPS использует порт `443` по умолчанию. Параметр `disable_redirects` отключает автоматическое перенаправление с HTTP. Если Caddy уже обслуживает другие сайты, добавьте только блок Immich. Чтобы отключить перенаправления для всех сайтов, добавьте `auto_https disable_redirects` в существующий глобальный блок. [Конфигурация TLS](https://caddyserver.com/docs/caddyfile/directives/tls) · [Параметр `auto_https`](https://caddyserver.com/docs/caddyfile/options#auto-https)

```caddyfile
{
    auto_https disable_redirects
}

https://immich.ocean.home.arpa {
    tls /etc/caddy/immich/immich.crt /etc/caddy/immich/immich.key
    reverse_proxy 127.0.0.1:2283
}
```

Проверьте конфигурацию и перечитайте её:

```bash
sudo -u caddy caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Если служба остановлена, после успешной проверки запустите её командой `sudo systemctl enable --now caddy`.

## 4. Проверьте HTTPS и ограничьте прямой доступ к Immich

На клиентском устройстве, где есть `homeCA.crt`, выполните:

```bash
curl --fail --cacert homeCA.crt \
  https://immich.ocean.home.arpa/api/server/ping
```

Ожидаемый ответ — `{"res":"pong"}`. Откройте веб-интерфейс по адресу `https://immich.ocean.home.arpa`. Если браузер ещё не доверяет `homeCA`, импортируйте `homeCA.crt` в доверенные корневые сертификаты. В мобильном приложении укажите тот же адрес и проверьте вход. На Android приложение может отклонить локальный CA даже после успешной проверки в браузере. [Доверие к локальному CA в Immich для Android](https://github.com/immich-app/immich/issues/29041)

После проверки измените публикацию порта сервиса `immich-server` в `~/docker/docker-compose.yml`:

```yaml
    ports:
      - "127.0.0.1:2283:2283"
```

Примените изменение и повторите проверку HTTPS. Контейнер Immich кратковременно перезапустится. [Рекомендации Immich по публикации порта](https://docs.immich.app/administration/reverse-proxy/)

```bash
cd ~/docker
docker compose up -d --no-deps immich-server
```

## Продление сертификата

До истечения 365 дней снова подпишите `immich.csr` на Proxmox, установите обновлённый `immich.crt` на Ubuntu и перечитайте конфигурацию с принудительной перезагрузкой сертификата:

```bash
sudo -u caddy caddy reload --config /etc/caddy/Caddyfile --force
```
