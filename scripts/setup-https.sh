#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Использование
  setup-https.sh setup HOST UPSTREAM [CA_SSH]
  setup-https.sh request HOST WORK_DIR
  setup-https.sh sign HOST CSR CERT CA_DIR
  sudo setup-https.sh deploy HOST UPSTREAM WORK_DIR CA_CERT

setup     С Ubuntu выполняет выпуск через SSH и устанавливает сайт в Caddy.
          CA_SSH по умолчанию admin@192.168.89.201, CA на Proxmox в /root/certs.
request   На сервере Caddy создаёт ключ и CSR в WORK_DIR (например, ~/certs/picard).
sign      На сервере CA подписывает CSR. В CA_DIR нужны homeCA.crt и homeCA.key.
deploy    На сервере Caddy проверяет сертификат из WORK_DIR и подключает сайт на 443.
          UPSTREAM — HTTP-адрес в формате host:port или [IPv6]:port без схемы.
Имена файлов .key, .csr и .crt берутся из первой части HOST.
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

    if [[ ! -e $work_dir/$service.key ]]; then
        openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$temporary/$service.key"
        mv -T -- "$temporary/$service.key" "$work_dir/$service.key"
    fi
    chmod 600 -- "$work_dir/$service.key"
    openssl req -new -key "$work_dir/$service.key" -out "$temporary/$service.csr" -subj "/CN=$host"
    mv -T -- "$temporary/$service.csr" "$work_dir/$service.csr"
    printf 'Запрос на подпись: %s/%s.csr\n' "$work_dir" "$service"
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
    local upstream=$1 ssh_target=${2:-admin@192.168.89.201}
    local work_dir="$HOME/certs/$service" ca_cert="$HOME/certs/homeCA.crt"
    local temporary program csr remote_root existing_root

    validate_upstream "$upstream"
    request "$work_dir"
    temporary=$(mktemp -d -- "$work_dir/.ssh-sign.XXXXXXXX")
    trap 'rm -rf -- "$temporary"' EXIT

    csr=$(base64 -w0 -- "$work_dir/$service.csr")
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
    mv -fT -- "$temporary/server.crt" "$work_dir/$service.crt"

    if (( EUID == 0 )); then
        deploy "$upstream" "$work_dir" "$ca_cert"
    else
        sudo -- "$(realpath -- "${BASH_SOURCE[0]}")" deploy "$host" "$upstream" "$work_dir" "$ca_cert"
    fi
)

validate_upstream() {
    local endpoint='^([a-zA-Z0-9][a-zA-Z0-9.-]*|\[[0-9a-fA-F:.]+\]):([0-9]{1,5})$'
    [[ $1 =~ $endpoint ]] && (( 10#${BASH_REMATCH[2]} >= 1 && 10#${BASH_REMATCH[2]} <= 65535 )) ||
        fail 'Укажите UPSTREAM в формате host:port или [IPv6]:port.'
}

deploy() (
    local upstream=$1 work_dir=$2 ca_cert=$3
    local caddyfile=/etc/caddy/Caddyfile sites=/etc/caddy/https-services
    local cert_root=/etc/caddy/https-certs cert_dir site bundle staged_site old_site
    local public_key cert_public_key published=0
    local caddy_target staged_caddyfile= import_published=0

    [[ $EUID -eq 0 ]] || fail 'Запустите deploy через sudo на сервере Caddy.'
    validate_upstream "$upstream"
    openssl verify -purpose sslserver -verify_hostname "$host" -CAfile "$ca_cert" "$work_dir/$service.crt"
    public_key=$(openssl pkey -in "$work_dir/$service.key" -pubout)
    cert_public_key=$(openssl x509 -in "$work_dir/$service.crt" -noout -pubkey)
    [[ $public_key == "$cert_public_key" ]] || fail 'Сертификат и ключ не составляют пару.'

    exec 9>/run/lock/ocean-https.lock
    flock -x 9
    caddy_target=$(realpath -e -- "$caddyfile")
    cert_dir="$cert_root/$host"
    # With umask 077, an implicitly created parent directory blocks Caddy.
    install -d -o root -g caddy -m 0750 "$sites" "$cert_root" "$cert_dir"
    site="$sites/$host.caddy"
    bundle=$(mktemp -d -- "$cert_dir/bundle.XXXXXXXX")
    old_site="$bundle/previous.caddy"
    staged_site=
    trap '
        if (( import_published )); then
            mv -fT -- "$bundle/previous.Caddyfile" "$caddy_target"
        fi
        if [[ -n $staged_caddyfile ]]; then
            rm -f -- "$staged_caddyfile"
        fi
        if (( published )); then
            if [[ -f $old_site ]]; then
                mv -fT -- "$old_site" "$site"
            else
                rm -f -- "$site"
            fi
        fi
        if [[ -n $staged_site ]]; then
            rm -f -- "$staged_site"
        fi
        rm -rf -- "$bundle"
    ' EXIT

    chgrp caddy "$bundle"
    chmod 0750 "$bundle"
    install -o root -g caddy -m 0640 "$work_dir/$service.crt" "$work_dir/$service.key" "$bundle/"
    runuser -u caddy -- test -r "$bundle/$service.crt" &&
        runuser -u caddy -- test -r "$bundle/$service.key" ||
        fail "Служба Caddy не может прочитать сертификат или ключ в $bundle."
    if [[ -e $site ]]; then
        cp -p -- "$site" "$old_site"
    fi
    staged_site=$(mktemp -- "$sites/.site.XXXXXXXX")
    cat > "$staged_site" <<EOF
https://$host {
    tls $bundle/$service.crt $bundle/$service.key
    reverse_proxy $upstream
}
EOF
    chgrp caddy "$staged_site"
    chmod 0640 "$staged_site"
    mv -fT -- "$staged_site" "$site"
    published=1

    if ! grep -Eq '^import[[:blank:]]+(/etc/caddy/)?https-services/\*\.caddy([[:blank:]]+#.*|[[:blank:]]*)$' "$caddyfile"; then
        cp -p -- "$caddy_target" "$bundle/previous.Caddyfile"
        staged_caddyfile=$(mktemp -- "${caddy_target}.https.XXXXXXXX")
        cp -p -- "$caddy_target" "$staged_caddyfile"
        printf '\nimport %s/*.caddy\n' "$sites" >> "$staged_caddyfile"
        mv -fT -- "$staged_caddyfile" "$caddy_target"
        import_published=1
    fi

    runuser -u caddy -- caddy validate --config "$caddyfile" --adapter caddyfile
    runuser -u caddy -- caddy reload --config "$caddyfile" --adapter caddyfile --force
    trap - EXIT
    rm -f -- "$old_site" "$bundle/previous.Caddyfile"
    find "$cert_dir" -mindepth 1 -maxdepth 1 -type d -name 'bundle.*' ! -samefile "$bundle" -exec rm -rf -- {} +
    printf 'Сайт подключён: https://%s\n' "$host"
)

case ${1:-} in
    -h|--help) usage; exit 0 ;;
    setup) expected_args=${4:+4}; expected_args=${expected_args:-3} ;;
    request) expected_args=3 ;;
    sign|deploy) expected_args=5 ;;
    *) usage >&2; exit 2 ;;
esac
(( $# == expected_args )) || { usage >&2; exit 2; }

command=$1
host=$2
shift 2
label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
[[ ${#host} -le 253 && $host =~ ^$label(\.$label)+$ ]] ||
    fail 'Укажите полное DNS-имя в нижнем регистре, например app.ocean.home.arpa.'
service=${host%%.*}

umask 077
"$command" "$@"
