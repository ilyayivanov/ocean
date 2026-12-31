#!/usr/bin/env bash
set -euo pipefail

if (($#)); then
    printf 'Использование на Ubuntu VM 101: %s\n' "${0##*/}"
    if (($# == 1)) && [[ $1 == -h || $1 == --help ]]; then
        exit 0
    fi
    exit 2
fi

if (( EUID != 0 )); then
    exec sudo -- "$(realpath -- "${BASH_SOURCE[0]}")"
fi

host=lyrion.ocean.home.arpa
address=192.168.89.207
table=ocean_lyrion_http
unit=ocean-lyrion-http.service
rules_file=/etc/ocean-lyrion-http.nft
unit_file="/etc/systemd/system/$unit"

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

for command in nft ip ss curl; do
    command -v "$command" >/dev/null || fail "На Ubuntu не найдена команда $command."
done

exec 9>/run/lock/ocean-lyrion-http.lock
flock -x 9

[[ -n $(ip -o -4 address show to "$address/32") ]] ||
    fail "На этой машине нет выделенного адреса Lyrion $address."
curl --noproxy '*' -fsS --max-time 5 --resolve "$host:9000:$address" \
    "http://$host:9000/" -o /dev/null ||
    fail 'Сначала запустите Lyrion на порту 9000 по общей инструкции Docker Compose.'
listeners=$(ss -H -ltn 'sport = :80')
blocked=$(awk '$4 ~ /^(192\.168\.89\.207|0\.0\.0\.0|\[::\]|\*):80$/ {print $4}' <<< "$listeners")
[[ -z $blocked ]] || fail "Адрес Lyrion на порту 80 пересекается с действующим слушателем: $blocked."

work=$(mktemp -d)
rules_created=0
unit_created=0
start_attempted=0
enable_attempted=0
table_loaded=0

cleanup() {
    local status=$? restore_failed=0
    trap - EXIT
    if (( status != 0 )); then
        if (( enable_attempted )); then
            systemctl disable "$unit" || restore_failed=1
        fi
        if (( start_attempted )); then
            systemctl stop "$unit" || restore_failed=1
        fi
        if (( table_loaded || start_attempted )); then
            nft destroy table ip "$table" || restore_failed=1
        fi
        if (( rules_created )); then
            rm -f -- "$rules_file" || restore_failed=1
        fi
        if (( unit_created )); then
            rm -f -- "$unit_file" || restore_failed=1
            systemctl daemon-reload || restore_failed=1
        fi
        if (( restore_failed )); then
            printf 'Откат завершился с ошибкой. Проверьте %s и таблицу nftables %s.\n' "$unit" "$table" >&2
        fi
    fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

cat > "$work/rules.nft" <<'EOF'
destroy table ip ocean_lyrion_http
table ip ocean_lyrion_http {
    chain prerouting {
        type nat hook prerouting priority -105; policy accept;
        ip daddr 192.168.89.207 tcp dport 80 dnat to 192.168.89.207:9000
    }

    chain output {
        type nat hook output priority -105; policy accept;
        ip daddr 192.168.89.207 tcp dport 80 dnat to 192.168.89.207:9000
    }
}
EOF

cat > "$work/service" <<'EOF'
[Unit]
Description=Lyrion HTTP port forwarding
After=nftables.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/ocean-lyrion-http.nft
ExecStop=/usr/sbin/nft destroy table ip ocean_lyrion_http

[Install]
WantedBy=multi-user.target
EOF

check_existing() {
    local target=$1 sample=$2
    if [[ -e $target || -L $target ]]; then
        [[ -f $target && ! -L $target ]] && cmp -s -- "$sample" "$target" ||
            fail "$target уже существует и отличается от ожидаемой конфигурации."
    fi
}

check_existing "$rules_file" "$work/rules.nft"
check_existing "$unit_file" "$work/service"
if nft list table ip "$table" >/dev/null 2>&1; then
    [[ -f $rules_file && -f $unit_file ]] && systemctl is-active --quiet "$unit" ||
        fail "Таблица $table уже существует вне действующей службы $unit."
fi
nft --check -f "$work/rules.nft"

if [[ ! -e $rules_file ]]; then
    rules_created=1
    install -m 0644 -- "$work/rules.nft" "$rules_file"
fi
if [[ ! -e $unit_file ]]; then
    unit_created=1
    install -m 0644 -- "$work/service" "$unit_file"
    systemctl daemon-reload
fi

if ! systemctl is-active --quiet "$unit"; then
    start_attempted=1
    systemctl start "$unit"
elif ! nft list table ip "$table" >/dev/null 2>&1; then
    table_loaded=1
    nft -f "$rules_file"
fi

curl --noproxy '*' -fsS --max-time 5 --resolve "$host:80:$address" \
    "http://$host/" -o /dev/null || fail 'Lyrion не ответил на порту 80.'
if ! systemctl is-enabled --quiet "$unit"; then
    enable_attempted=1
    systemctl enable "$unit"
fi
printf 'Lyrion отвечает на http://%s/ через %s:80.\n' "$host" "$address"
