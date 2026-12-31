#!/usr/bin/env bash
set -euo pipefail
readonly host=immich.ocean.home.arpa

usage() {
    cat <<'EOF'
Использование
  setup-https.sh setup [CA_SSH]
  setup-https.sh request WORK_DIR
  setup-https.sh sign CSR CERT CA_DIR
  sudo setup-https.sh deploy WORK_DIR CA_CERT

setup     Выпускает сертификат для immich.ocean.home.arpa и настраивает Caddy.
          CA_SSH по умолчанию admin@192.168.89.201, CA на Proxmox в /root/certs.
request   На Ubuntu создаёт immich.key и immich.csr в WORK_DIR.
sign      На сервере CA подписывает CSR. В CA_DIR нужны homeCA.crt и homeCA.key.
deploy    На Ubuntu устанавливает immich.crt и immich.key и применяет Caddyfile для Immich.
EOF
}

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

request() (
    local work_dir=$1 temporary
    mkdir -p -- "$work_dir"
    exec 8>"$work_dir/.lock"
    flock -x 8
    temporary=$(mktemp -d -- "$work_dir/.request.XXXXXXXX")
    trap 'rm -rf -- "$temporary"' EXIT

    if [[ ! -e $work_dir/immich.key ]]; then
        openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$temporary/immich.key"
        mv -T -- "$temporary/immich.key" "$work_dir/immich.key"
    fi
    chmod 600 -- "$work_dir/immich.key"
    openssl req -new -key "$work_dir/immich.key" -out "$temporary/immich.csr" -subj "/CN=$host"
    mv -T -- "$temporary/immich.csr" "$work_dir/immich.csr"
    printf 'Запрос на подпись: %s/immich.csr\n' "$work_dir"
)

sign() (
    local csr=$1 certificate=$2 ca_dir=$3 temporary serial
    temporary=$(mktemp -- "${certificate}.XXXXXXXX")
    trap 'rm -f -- "$temporary"' EXIT
    serial=$(openssl rand -hex 19)
    openssl x509 -req -in "$csr" -CA "$ca_dir/homeCA.crt" -CAkey "$ca_dir/homeCA.key" \
        -set_serial "0x$serial" -out "$temporary" -days 365 -sha256 -extfile /dev/stdin <<EOF
basicConstraints = CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = DNS:$host
EOF
    openssl verify -purpose sslserver -verify_hostname "$host" -CAfile "$ca_dir/homeCA.crt" "$temporary"
    mv -T -- "$temporary" "$certificate"
    printf 'Подписанный сертификат: %s\n' "$certificate"
)

setup() (
    local ssh_target=${1:-admin@192.168.89.201}
    local work_dir="$HOME/certs/immich" ca_cert="$HOME/certs/homeCA.crt"
    local temporary program csr remote_root existing_root

    request "$work_dir"
    temporary=$(mktemp -d -- "$work_dir/.ssh-sign.XXXXXXXX")
    trap 'rm -rf -- "$temporary"' EXIT

    csr=$(base64 -w0 -- "$work_dir/immich.csr")
    program=$(
        {
            printf '%s\n' 'set -euo pipefail' 'umask 077'
            declare -f sign
            cat <<'EOF'
host=$1
ca_dir=/root/certs
temporary=$(mktemp -d)
trap 'rm -rf -- "$temporary"' EXIT
printf '%s' "$2" | base64 -d > "$temporary/request.csr"
sign "$temporary/request.csr" "$temporary/server.crt" "$ca_dir"
printf '\nOCEAN-HTTPS CERT\n'
cat "$temporary/server.crt"
printf '\nOCEAN-HTTPS CA\n'
cat "$ca_dir/homeCA.crt"
printf '\nOCEAN-HTTPS END\n'
EOF
        } | base64 -w0
    )

    printf 'Подключение к %s. Введите пароль root, когда его запросит su.\n' "$ssh_target"
    ssh -t -- "$ssh_target" \
        "su --login --shell /bin/bash --command 'printf %s $program | base64 -d | bash -s -- $host $csr' root" |
        tee "$temporary/session"

    # SSH с терминалом добавляет CR и выводит служебные сообщения рядом с PEM.
    tr -d '\r' < "$temporary/session" |
        awk -v cert="$temporary/server.crt" -v ca="$temporary/homeCA.crt" '
            $0 == "OCEAN-HTTPS CERT" { output = cert; next }
            $0 == "OCEAN-HTTPS CA"   { output = ca; next }
            $0 == "OCEAN-HTTPS END"  { output = ""; next }
            output != ""             { print > output }
        '
    openssl verify -purpose sslserver -verify_hostname "$host" \
        -CAfile "$temporary/homeCA.crt" "$temporary/server.crt"

    remote_root=$(openssl x509 -in "$temporary/homeCA.crt" -noout -fingerprint -sha256)
    exec 8>"$HOME/certs/.homeCA.lock"
    flock -x 8
    if [[ -e $ca_cert ]]; then
        existing_root=$(openssl x509 -in "$ca_cert" -noout -fingerprint -sha256)
        [[ $remote_root == "$existing_root" ]] ||
            fail "Корневой сертификат Proxmox отличается от $ca_cert."
    else
        mv -T -- "$temporary/homeCA.crt" "$ca_cert"
    fi
    flock -u 8
    mv -fT -- "$temporary/server.crt" "$work_dir/immich.crt"

    if (( EUID == 0 )); then
        deploy "$work_dir" "$ca_cert"
    else
        sudo -- "$(realpath -- "${BASH_SOURCE[0]}")" deploy "$work_dir" "$ca_cert"
    fi
)

deploy() (
    local work_dir=$1 ca_cert=$2
    local caddy_dir=/etc/caddy caddyfile cert_dir stage file
    local public_key cert_public_key published=0 reload_attempted=0 rollback_failed=0
    local -a destinations

    [[ $EUID -eq 0 ]] || fail 'Запустите deploy через sudo на сервере Caddy.'
    openssl verify -purpose sslserver -verify_hostname "$host" -CAfile "$ca_cert" "$work_dir/immich.crt"
    public_key=$(openssl pkey -in "$work_dir/immich.key" -pubout)
    cert_public_key=$(openssl x509 -in "$work_dir/immich.crt" -noout -pubkey)
    [[ $public_key == "$cert_public_key" ]] || fail 'Сертификат и ключ не составляют пару.'

    exec 9>/run/lock/ocean-https.lock
    flock -x 9
    caddyfile=$(realpath -m -- "$caddy_dir/Caddyfile")
    cert_dir="$caddy_dir/immich"
    install -d -o root -g caddy -m 0750 "$cert_dir"
    destinations=("$cert_dir/immich.crt" "$cert_dir/immich.key" "$caddyfile")
    stage=$(mktemp -d -- "$caddy_dir/.immich-https.XXXXXXXX")

    cleanup() {
        local status=$?
        if (( status != 0 && published )); then
            for file in "${destinations[@]}"; do
                if [[ -e $stage/backup/${file##*/} || -L $stage/backup/${file##*/} ]]; then
                    mv -fT -- "$stage/backup/${file##*/}" "$file" || rollback_failed=1
                else
                    rm -f -- "$file" || rollback_failed=1
                fi
            done
            if (( reload_attempted )); then
                systemctl reload caddy || rollback_failed=1
            fi
        fi
        if (( rollback_failed )); then
            printf 'Не удалось полностью восстановить конфигурацию Caddy. Проверьте %s.\n' "$stage" >&2
        else
            rm -rf -- "$stage"
        fi
    }
    trap cleanup EXIT

    mkdir -- "$stage/backup"
    for file in "${destinations[@]}"; do
        if [[ -e $file || -L $file ]]; then
            cp -a -- "$file" "$stage/backup/"
        fi
    done
    install -o root -g caddy -m 0640 "$work_dir/immich.crt" "$work_dir/immich.key" "$stage/"
    cat > "$stage/${caddyfile##*/}" <<EOF
{
    auto_https disable_redirects
}

https://$host {
    tls $cert_dir/immich.crt $cert_dir/immich.key
    reverse_proxy 127.0.0.1:2283
}
EOF
    chown root:caddy "$stage/${caddyfile##*/}"
    chmod 0640 "$stage/${caddyfile##*/}"

    published=1
    for file in "${destinations[@]}"; do
        mv -fT -- "$stage/${file##*/}" "$file"
    done
    runuser -u caddy -- caddy validate --config "$caddy_dir/Caddyfile" --adapter caddyfile
    reload_attempted=1
    systemctl reload caddy
    printf 'Сайт подключён: https://%s\n' "$host"
)

case ${1:-} in
    -h|--help) usage; exit 0 ;;
    setup) min_args=1; max_args=2 ;;
    request) min_args=2; max_args=2 ;;
    sign) min_args=4; max_args=4 ;;
    deploy) min_args=3; max_args=3 ;;
    *) usage >&2; exit 2 ;;
esac
(( $# >= min_args && $# <= max_args )) || { usage >&2; exit 2; }

command=$1
shift
umask 077
"$command" "$@"
