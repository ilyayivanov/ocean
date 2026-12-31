#!/usr/bin/env bash
set -euo pipefail

if (($#)); then
    printf 'Использование на Ubuntu VM 101: %s\n' "${0##*/}"
    if (($# == 1)) && [[ $1 == --help || $1 == -h ]]; then
        exit 0
    fi
    exit 2
fi
if [[ ! -t 0 ]]; then
    printf 'Запустите скрипт из терминала для запросов SSH и sudo.\n' >&2
    exit 1
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
[[ -x $script_dir/setup-jellyfin-http.sh ]] || {
    printf 'Рядом со скриптом нужен исполняемый setup-jellyfin-http.sh.\n' >&2
    exit 1
}

read -r -d '' ubuntu_script <<'UBUNTU' || true
set -euo pipefail
umask 077

owner=$1
project=$2
compose_file="$project/docker-compose.yml"
netplan_name=99-ocean-service-addresses.yaml
netplan_file="/etc/netplan/$netplan_name"
service_ips=(192.168.89.205 192.168.89.206 192.168.89.207 192.168.89.208)
caddy_file=$(realpath /etc/caddy/Caddyfile)

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

[[ -f $compose_file && ! -L $compose_file ]] || fail "Не найден обычный файл $compose_file."
[[ -f $caddy_file ]] || fail 'Не найден действующий Caddyfile.'
for extra in compose.yaml compose.yml docker-compose.yaml compose.override.yaml compose.override.yml docker-compose.override.yml docker-compose.override.yaml; do
    [[ ! -e $project/$extra ]] || fail "Найден дополнительный файл $project/$extra. Требуется проверить состав проекта Compose."
done
for command in docker netplan caddy python3 ip curl; do
    command -v "$command" >/dev/null || fail "На Ubuntu не найдена команда $command."
done
python3 -c 'import yaml' || fail 'На Ubuntu нужен установленный пакет python3-yaml.'

exec 9>/run/lock/ocean-https.lock
flock -x 9
install -d -m 0700 /var/backups/ocean-services
backup=$(mktemp -d /var/backups/ocean-services/migration.XXXXXXXX)
compose_stage=
caddy_stage=
network_changed=0
added_addresses=()
caddy_changed=0
compose_changed=0

compose() {
    runuser -u "$owner" -- docker compose --project-directory "$project" -f "$compose_file" "$@"
}

cleanup() {
    local status=$? rollback_failed=0 address
    trap - EXIT
    if (( status != 0 && (network_changed || ${#added_addresses[@]} || caddy_changed || compose_changed) )); then
        printf 'Возвращаю прежнюю конфигурацию Ubuntu.\n' >&2
        if (( compose_changed )); then
            cp -aT -- "$backup/docker-compose.yml" "$compose_file" || rollback_failed=1
            compose up -d --no-deps --pull never "${services[@]}" || rollback_failed=1
        fi
        if (( caddy_changed )); then
            cp -aT -- "$backup/Caddyfile" "$caddy_file" || rollback_failed=1
            systemctl reload caddy || rollback_failed=1
        fi
        if (( network_changed )); then
            if [[ -f $backup/netplan.yaml ]]; then
                cp -aT -- "$backup/netplan.yaml" "$netplan_file" || rollback_failed=1
            else
                rm -f -- "$netplan_file" || rollback_failed=1
            fi
        fi
        for address in "${added_addresses[@]}"; do
            ip -4 address del "$address/24" dev "$interface" || rollback_failed=1
        done
        if (( rollback_failed )); then
            printf 'Восстановление не завершилось. Резервные копии: %s\n' "$backup" >&2
        fi
    fi
    [[ -z $compose_stage ]] || rm -f -- "$compose_stage"
    [[ -z $caddy_stage ]] || rm -f -- "$caddy_stage"
    rm -rf -- "$backup/netplan-check"
    rm -f -- "$backup"/{effective-netplan.yaml,interfaces.json,formatted.caddy,compose.next,netplan.next,caddy.next,caddy.json}
    exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

compose config --quiet
cp -a -- "$compose_file" "$backup/docker-compose.yml"
cp -a -- "$caddy_file" "$backup/Caddyfile"
if [[ -e $netplan_file || -L $netplan_file ]]; then
    [[ -f $netplan_file && ! -L $netplan_file ]] || fail "Неподдерживаемый тип файла $netplan_file."
    cp -a -- "$netplan_file" "$backup/netplan.yaml"
fi
netplan get > "$backup/effective-netplan.yaml"
ip -j -4 address show > "$backup/interfaces.json"
cp -- "$caddy_file" "$backup/formatted.caddy"
caddy fmt --overwrite "$backup/formatted.caddy"

python3 - "$backup" <<'PYTHON'
import json
import re
import shlex
import sys
from pathlib import Path

import yaml


def fail(message):
    sys.exit(message)


root = Path(sys.argv[1])
document = yaml.safe_load((root / "docker-compose.yml").read_text())
services = document.get("services", {})
lyrion_names = [name for name in ("lyrion", "lms") if name in services]
if len(lyrion_names) != 1:
    fail("В Compose должен быть один сервис Lyrion, с именем lyrion или lms.")
lyrion_name = lyrion_names[0]
if not {"qbittorrent", "picard", "immich-server"}.issubset(services):
    fail("В Compose не найдены все сервисы qbittorrent, picard и immich-server.")


def get_env(service, key, fallback):
    env = service.get("environment", {})
    if isinstance(env, dict):
        return str(env.get(key, fallback))
    matches = [item.split("=", 1)[1] for item in env if item.startswith(key + "=")]
    return matches[-1] if matches else fallback


def set_env(service, key, value):
    env = service.setdefault("environment", {})
    if isinstance(env, dict):
        env[key] = value
    else:
        env[:] = [
            item for item in env if item != key and not item.startswith(key + "=")
        ]
        env.append(f"{key}={value}")


def change_port(service_name, old_target, mapping):
    service = services[service_name]
    ports = service.get("ports", [])
    matches = []
    for index, port in enumerate(ports):
        if isinstance(port, dict):
            if str(port.get("target")) == old_target and port.get("protocol", "tcp") == "tcp":
                matches.append(index)
        elif isinstance(port, (str, int)):
            target, _, protocol = str(port).rsplit(":", 1)[-1].partition("/")
            if target == old_target and protocol in ("", "tcp"):
                matches.append(index)
    if len(matches) != 1:
        fail(f"{service_name}: ожидалась одна публикация TCP-порта {old_target}.")
    ports[matches[0]] = mapping


qbt = services["qbittorrent"]
change_port("qbittorrent", get_env(qbt, "WEBUI_PORT", "8080"), "192.168.89.205:80:80")
set_env(qbt, "WEBUI_PORT", "80")
change_port("picard", "5800", "192.168.89.206:80:5800")
change_port("immich-server", "2283", "127.0.0.1:2283:2283")
lyrion = services[lyrion_name]
if lyrion.get("network_mode") != "host":
    fail("Ожидался Lyrion в режиме сети host.")
if get_env(lyrion, "HTTP_PORT", "9000") != "9000":
    fail("У Lyrion задан нестандартный HTTP-порт. Проверьте конфигурацию вручную.")
extra = get_env(lyrion, "EXTRA_ARGS", "")
args = shlex.split(extra)
for flag in ("--httpaddr", "--advertiseaddr"):
    matches = [index for index, arg in enumerate(args) if arg == flag or arg.startswith(flag + "=")]
    if not matches:
        extra = f"{extra} {flag} 192.168.89.207".strip()
    elif len(matches) != 1 or (
        args[matches[0]] != flag + "=192.168.89.207"
        and args[matches[0]:matches[0] + 2] != [flag, "192.168.89.207"]
    ):
        fail(f"В EXTRA_ARGS Lyrion уже задан другой адрес для {flag}.")
set_env(lyrion, "EXTRA_ARGS", extra)
(root / "compose.next").write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True))
(root / "lyrion-name").write_text(lyrion_name + "\n")

addresses = [f"192.168.89.{last}/24" for last in range(205, 209)]
interfaces = json.loads((root / "interfaces.json").read_text())
lan = [entry for entry in interfaces
       if any(addr["local"] == "192.168.89.203" for addr in entry.get("addr_info", []))]
if len(lan) != 1:
    fail("Не найден единственный интерфейс Ubuntu с адресом 192.168.89.203.")
interface = lan[0]["ifname"]
(root / "interface-name").write_text(interface + "\n")
network = yaml.safe_load((root / "effective-netplan.yaml").read_text())["network"]
ethernets = network.get("ethernets", {})
ids = [name for name, cfg in ethernets.items()
       if name == interface or cfg.get("set-name") == interface
       or cfg.get("match", {}).get("name") == interface
       or cfg.get("match", {}).get("macaddress", "").lower() == lan[0].get("address", "").lower()
       and "macaddress" in cfg.get("match", {})]
if len(ids) != 1:
    fail(f"Не удалось однозначно определить настройки Netplan для {interface}.")
identifier = ids[0]
existing = ethernets[identifier].get("addresses", [])
existing = {item if isinstance(item, str) else next(iter(item)) for item in existing}
previous = root / "netplan.yaml"
managed = []
if previous.exists():
    previous_data = yaml.safe_load(previous.read_text())
    managed = previous_data.get("network", {}).get("ethernets", {}).get(identifier, {}).get("addresses", [])
    if set(managed) - set(addresses) or previous_data != {
        "network": {"version": 2, "ethernets": {identifier: {"addresses": managed}}}
    }:
        fail("Существующий файл 99-ocean-service-addresses.yaml содержит другие настройки.")
missing = [addr for addr in addresses if addr not in existing or addr in managed]
if missing:
    overlay = {"network": {"version": 2, "ethernets": {identifier: {"addresses": missing}}}}
    (root / "netplan.next").write_text(yaml.safe_dump(overlay, sort_keys=False))

caddy = (root / "formatted.caddy").read_text()
site_block = re.compile(r"^(?P<header>[^\s{}][^\n]*?) \{\n(?P<body>.*?)^}[ \t]*$", re.M | re.S)
immich = "immich.ocean.home.arpa"
retired = {f"{name}.ocean.home.arpa" for name in ("qbittorrent", "picard", "lyrion", "jellyfin")}
immich_count = 0


def update_site(match):
    global immich_count
    header = match["header"]
    site = re.sub(r"^https?://", "", header)
    if site in retired:
        return ""
    if site != immich:
        return match[0]
    immich_count += 1
    body = re.sub(r"^\tbind [^\n]*\n", "", match["body"], flags=re.M)
    return f"{header} {{\n\tbind 192.168.89.208\n{body}}}"


configured = site_block.sub(update_site, caddy)
if immich_count != 1:
    fail("В Caddyfile должен быть один отдельный блок immich.ocean.home.arpa.")
(root / "caddy.next").write_text(configured)
PYTHON

read -r lyrion_name < "$backup/lyrion-name"
read -r interface < "$backup/interface-name"
services=(qbittorrent picard "$lyrion_name" immich-server)
caddy fmt --overwrite "$backup/caddy.next"

compose_stage=$(mktemp -- "$project/.ocean-compose.XXXXXXXX")
caddy_stage=$(mktemp -- "${caddy_file%/*}/.ocean-caddy.XXXXXXXX")
# Сохраняем права реальных файлов, чтобы Compose и Caddy могли прочитать проверочные файлы.
cp --preserve=mode,ownership -- "$compose_file" "$compose_stage"
cp --preserve=mode,ownership -- "$caddy_file" "$caddy_stage"
cat "$backup/compose.next" > "$compose_stage"
cat "$backup/caddy.next" > "$caddy_stage"
runuser -u "$owner" -- docker compose --project-directory "$project" -f "$compose_stage" config --quiet
runuser -u caddy -- caddy adapt --config "$caddy_stage" --adapter caddyfile --validate > "$backup/caddy.json"
python3 - "$backup/caddy.json" <<'PYTHON'
import json
import sys

with open(sys.argv[1]) as file:
    config = json.load(file)
retired = {f"{name}.ocean.home.arpa" for name in ("qbittorrent", "picard", "lyrion", "jellyfin")}
servers = config["apps"]["http"]["servers"]
if not any("192.168.89.208:443" in server.get("listen", []) for server in servers.values()):
    sys.exit("Не найден HTTPS-слушатель Immich на 192.168.89.208:443.")
allowed_http_listeners = {"192.168.89.203:80", "127.0.0.1:80", "[::1]:80"}
for server in servers.values():
    for listener in server.get("listen", []):
        if listener.endswith(":80") and listener not in allowed_http_listeners:
            sys.exit(f"Порт 80 пересекается с действующим слушателем Caddy: {listener}.")
    for route in server.get("routes", []):
        for match in route.get("match", []):
            if retired.intersection(match.get("host", [])):
                sys.exit("В Caddy остались правила для сервиса, который должен принимать запросы напрямую.")
PYTHON

printf 'Резервные копии конфигурации Ubuntu: %s\n' "$backup"
if [[ -f $backup/netplan.next ]] && ! cmp -s -- "$backup/netplan.next" "$netplan_file"; then
    netplan_check="$backup/netplan-check"
    for source_dir in /lib/netplan /etc/netplan /run/netplan; do
        install -d -- "$netplan_check$source_dir"
        for yaml_file in "$source_dir"/*.yaml; do
            [[ -f $yaml_file ]] || continue
            install -m 0600 -- "$yaml_file" "$netplan_check$source_dir/${yaml_file##*/}"
        done
    done
    install -m 0600 -- "$backup/netplan.next" "$netplan_check/etc/netplan/$netplan_name"

    # Ubuntu netplan.io 1.2-1ubuntu5.1 inherits umask for files read by networkd.
    # Generate only under the isolated root so the running network is untouched.
    (
        umask 022
        if [[ -x /usr/libexec/netplan/configure ]]; then
            /usr/libexec/netplan/configure --root-dir "$netplan_check"
        else
            netplan generate --root-dir "$netplan_check"
        fi
    )
    mapfile -t lan_configs < <(grep -lFx 'Address=192.168.89.203/24' "$netplan_check/run/systemd/network/"*.network)
    (( ${#lan_configs[@]} == 1 )) ||
        fail 'В проверочной конфигурации networkd не найден отдельный интерфейс с 192.168.89.203/24.'
    for address in "${service_ips[@]}"; do
        grep -Fxq "Address=$address/24" "${lan_configs[0]}" ||
            fail "Проверочная конфигурация Netplan не содержит $address/24 на интерфейсе Ubuntu."
    done
    mode=$(stat -c '%a' "${lan_configs[0]}")
    (( (8#$mode & 0040) != 0 )) ||
        fail 'Проверочная конфигурация Netplan недоступна на чтение группе systemd-network.'
fi

default_route=$(ip -4 route show default)
for address in "${service_ips[@]}"; do
    current=$(ip -o -4 address show to "$address/32")
    if [[ -n $current ]]; then
        ip -o -4 address show dev "$interface" to "$address/32" | grep -F " $address/24 " >/dev/null ||
            fail "Адрес $address уже назначен с другой маской или на другом интерфейсе."
    elif command -v arping >/dev/null && arping -V 2>&1 | grep -qi iputils; then
        arping -D -q -I "$interface" -c 2 -w 3 "$address" ||
            fail "Адрес $address занят или не прошёл проверку ARP."
    fi
done

for address in "${service_ips[@]}"; do
    if [[ -z $(ip -o -4 address show dev "$interface" to "$address/32") ]]; then
        ip -4 address add "$address/24" dev "$interface" noprefixroute
        added_addresses+=("$address")
    fi
done
ip -o -4 address show dev "$interface" | grep -F ' 192.168.89.203/24 ' >/dev/null ||
    fail 'Основной адрес 192.168.89.203/24 пропал с интерфейса Ubuntu.'
[[ $(ip -4 route show default) == "$default_route" ]] || fail 'Маршрут по умолчанию изменился.'

if ! cmp -s -- "$caddy_stage" "$caddy_file"; then
    caddy_changed=1
    mv -fT -- "$caddy_stage" "$caddy_file"
    systemctl reload caddy
fi
if ! cmp -s -- "$compose_stage" "$compose_file"; then
    compose_changed=1
    mv -fT -- "$compose_stage" "$compose_file"
    compose up -d --no-deps --pull never "${services[@]}"
fi

check_http() {
    local scheme=$1 host=$2 port=$3 ip=$4 path=$5
    local status
    for (( attempt = 0; attempt < 20; attempt++ )); do
        status=$(curl --noproxy '*' -ksS --max-time 3 --resolve "$host:$port:$ip" \
            -o /dev/null -w '%{http_code}' "$scheme://$host:$port$path" 2>/dev/null) || status=000
        case "$status" in
            2??|3??) return 0 ;;
            401) [[ $host == picard.ocean.home.arpa ]] && return 0 ;;
        esac
        sleep 1
    done
    fail "$host не отвечает на $ip:$port (HTTP $status)."
}

check_http http qbittorrent.ocean.home.arpa 80 192.168.89.205 /
check_http http picard.ocean.home.arpa 80 192.168.89.206 /
check_http http lyrion.ocean.home.arpa 9000 192.168.89.207 /
check_http https immich.ocean.home.arpa 443 192.168.89.208 /api/server/ping
if [[ -f $backup/netplan.next ]] && ! cmp -s -- "$backup/netplan.next" "$netplan_file"; then
    network_changed=1
    install -m 0600 -- "$backup/netplan.next" "$netplan_file"
fi
printf 'Все четыре сервиса ответили на новых адресах Ubuntu.\n'
UBUNTU

printf 'Настройка текущей Ubuntu. При необходимости sudo запросит пароль.\n'
sudo -- bash -s -- "$(id -un)" "$HOME/docker" <<< "$ubuntu_script"

"$script_dir/setup-jellyfin-http.sh"

if command -v getent >/dev/null || command -v dig >/dev/null; then
    dns_failed=0
    while read -r service expected; do
        host=$service.ocean.home.arpa
        if command -v getent >/dev/null; then
            resolved=$(getent ahostsv4 "$host" | awk '{print $1}' | sort -u) || resolved=
        else
            resolved=$(dig +short +time=2 +tries=1 "$host" A | sort -u) || resolved=
        fi
        if [[ $resolved != "$expected" ]]; then
            printf '%s: ожидался %s, получено %s.\n' "$host" "$expected" "${resolved:-нет ответа}" >&2
            dns_failed=1
        fi
    done <<'ADDRESSES'
qbittorrent 192.168.89.205
picard 192.168.89.206
lyrion 192.168.89.207
immich 192.168.89.208
jellyfin 192.168.89.204
ADDRESSES
    if (( dns_failed )); then
        printf 'Сервисы перенесены. Проверьте DNS на этом компьютере.\n' >&2
        exit 1
    fi
    printf 'DNS всех пяти сервисов проверен.\n'
fi
