#!/bin/sh

case "$#:${1-}" in
    0:|1:--apply) ;;
    *)
        printf 'Использование: %s [--apply]\n' "$0" >&2
        exit 2
        ;;
esac

exec sudo "IMMICH_API_KEY=${IMMICH_API_KEY}" -u archive_admin \
    move_album.py \
    "$@" \
    --target-dir /mnt/nas/archive/custom/Themes/20260920_PodlesnyAutumn \
    --journal /tmp/20260920_PodlesnyAutumn \
    20260920_PodlesnyAutumn
