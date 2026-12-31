#!/usr/bin/env bash
set -euo pipefail

if (($# > 1)) || [[ ${1:-} == -h || ${1:-} == --help ]]; then
    printf 'Использование: %s [пользователь@proxmox]\n' "${0##*/}"
    if (($# > 1)); then
        exit 2
    fi
    exit 0
fi

if [[ ! -t 0 ]]; then
    printf 'Запустите скрипт из терминала, чтобы SSH мог запросить пароль.\n' >&2
    exit 1
fi

proxmox_ssh=${1:-admin@192.168.89.201}
read -r -d '' lxc_script <<'REMOTE' || true
set -euo pipefail

unit=jellyfin.service
config=/etc/jellyfin/network.xml
drop_in=/etc/systemd/system/jellyfin.service.d/20-http-port.conf
ping_url=http://192.168.89.204/System/Ping

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

jellyfin_on_port_80() {
    local pid sockets response
    pid=$(systemctl show --property=MainPID --value "$unit") || return 1
    [[ $pid =~ ^[1-9][0-9]*$ ]] || return 1
    sockets=$(ss -H -ltnp 'sport = :80') || return 1
    [[ $sockets == *"pid=$pid,"* ]] || return 1
    response=$(curl --noproxy '*' -fsS --max-time 2 "$ping_url" 2>/dev/null) || return 1
    [[ $response == '"Jellyfin Server"' ]]
}

[[ $EUID -eq 0 ]] || fail 'Для настройки нужны права root в LXC 102.'
[[ -n $(ip -o -4 address show to 192.168.89.204/32) ]] ||
    fail 'Адрес 192.168.89.204 не найден внутри LXC 102.'
exec 9>/run/lock/ocean-jellyfin-http.lock
flock -x 9
[[ -f $config && ! -L $config ]] || fail "Не найден обычный файл $config."
systemctl is-active --quiet "$unit" || fail 'Служба Jellyfin должна быть запущена перед переносом.'

port_pattern='^[[:blank:]]*<InternalHttpPort>([0-9]+)</InternalHttpPort>[[:space:]]*$'
mapfile -t ports < <(sed -nE "s|$port_pattern|\\1|p" "$config")
(("${#ports[@]}" == 1)) || fail "Не удалось однозначно определить порт в $config."
if [[ ${ports[0]} == 80 ]] && jellyfin_on_port_80; then
    printf 'Jellyfin уже отвечает на порту 80.\n'
    exit 0
fi

listeners=$(ss -H -ltnp 'sport = :80')
[[ -z $listeners ]] || fail "Порт 80 уже занят: $listeners"
[[ ! -L $drop_in && ( ! -e $drop_in || -f $drop_in ) ]] ||
    fail "Неподдерживаемый тип файла $drop_in."

install -d -- "${drop_in%/*}"
work=$(mktemp -d -- "${config%/*}/.http-port.XXXXXXXX")
drop_stage=
changed=0

cleanup() {
    local status=$? restore_failed=0
    if (( status != 0 && changed )); then
        printf 'Возвращаю прежний порт и настройки службы.\n' >&2
        mv -fT -- "$work/network.xml.backup" "$config" || restore_failed=1
        if [[ -f $work/drop-in.backup ]]; then
            cp -aT -- "$work/drop-in.backup" "$drop_in" || restore_failed=1
        else
            rm -f -- "$drop_in" || restore_failed=1
        fi
        systemctl daemon-reload || restore_failed=1
        systemctl restart "$unit" || restore_failed=1
    fi
    if [[ -n $drop_stage ]]; then
        rm -f -- "$drop_stage"
    fi
    if (( restore_failed )); then
        printf 'Восстановление не завершено. Проверьте %s и журнал Jellyfin.\n' "$work" >&2
    else
        rm -rf -- "$work"
    fi
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

cp -a -- "$config" "$work/network.xml.backup"
cp -a -- "$config" "$work/network.xml"
sed -E "s|$port_pattern|  <InternalHttpPort>80</InternalHttpPort>|" "$config" > "$work/network.xml"
if [[ -f $drop_in ]]; then
    cp -a -- "$drop_in" "$work/drop-in.backup"
fi
drop_stage=$(mktemp -- "${drop_in%/*}/.http-port.XXXXXXXX")
printf '%s\n' '[Service]' 'AmbientCapabilities=CAP_NET_BIND_SERVICE' > "$drop_stage"
chmod 0644 "$drop_stage"

changed=1
systemctl stop "$unit"
mv -fT -- "$work/network.xml" "$config"
mv -fT -- "$drop_stage" "$drop_in"
systemctl daemon-reload
systemctl start "$unit"

for (( attempt = 0; attempt < 20; attempt++ )); do
    if jellyfin_on_port_80; then
        printf 'Jellyfin отвечает на http://192.168.89.204/.\n'
        exit 0
    fi
    sleep 1
done

journalctl -u "$unit" -n 20 --no-pager >&2 || true
fail 'Jellyfin не начал отвечать на порту 80.'
REMOTE

payload=$(printf '%s' "$lxc_script" | base64 | tr -d '\r\n')
printf 'Подключение к %s. По запросу su введите пароль root на Proxmox.\n' "$proxmox_ssh"
ssh -t -o BatchMode=no -o ConnectTimeout=10 -- "$proxmox_ssh" \
    "su --login --shell /bin/bash --command 'exec /usr/sbin/pct exec 102 -- /bin/bash -c \"\$(printf %s $payload | base64 -d)\"' root"

site=http://jellyfin.ocean.home.arpa
if command -v curl >/dev/null; then
    if response=$(curl --noproxy '*' -fsS --max-time 5 "$site/System/Ping") &&
        [[ $response == '"Jellyfin Server"' ]]; then
        printf 'Проверен доступ по адресу %s/\n' "$site"
    else
        printf 'Порт 80 настроен. С этого компьютера проверка %s/ не прошла.\n' "$site" >&2
        exit 1
    fi
else
    printf 'Откройте %s/ в браузере для проверки доступа.\n' "$site"
fi
