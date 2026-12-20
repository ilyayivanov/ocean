#!/usr/bin/env python3
import argparse
import json
import os
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Настройки по умолчанию под вашу инфраструктуру
DEFAULT_IMMICH_URL = "http://192.168.89.203:2283"

# Соответствие путей внутри контейнера Immich реальным путям на хосте
PATH_MAPPINGS = {
    "/external/": "/mnt/nas/archive/custom/",
    "/data/": "/mnt/nas/archive/immich/",
}


def api_request(base_url: str, endpoint: str, api_key: str, method: str = "GET", payload: dict = None):
    url = f"{base_url.rstrip('/')}/api/{endpoint.lstrip('/')}"
    headers = {
        "x-api-key": api_key,
        "Accept": "application/json",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"[Ошибка API] HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as e:
        print(f"[Ошибка сети] Не удалось подключиться к {url}: {e.reason}", file=sys.stderr)
        sys.exit(1)


def map_container_path(container_path: str) -> Path:
    """Преобразует путь внутри Docker-контейнера в путь на хост-системе."""
    for container_prefix, host_prefix in PATH_MAPPINGS.items():
        if container_path.startswith(container_prefix):
            return Path(container_path.replace(container_prefix, host_prefix, 1))
    return Path(container_path)


def get_album_by_name(base_url: str, api_key: str, album_name: str) -> dict:
    albums = api_request(base_url, "albums", api_key)
    matched = [a for a in albums if a.get("albumName") == album_name]
    if not matched:
        print(f"Альбом с именем '{album_name}' не найден.", file=sys.stderr)
        sys.exit(1)
    if len(matched) > 1:
        print(f"Внимание: найдено несколько альбомов с именем '{album_name}'. Используется первый (ID: {matched[0]['id']}).")
    return matched[0]


def get_album_assets(base_url: str, api_key: str, album_id: str) -> list:
    """Получает список всех медиафайлов альбома с учетом пагинации."""
    assets = []
    page = 1
    while True:
        payload = {"albumIds": [album_id], "page": page, "size": 250}
        res = api_request(base_url, "search/metadata", api_key, method="POST", payload=payload)
        items = res.get("assets", {}).get("items", [])
        assets.extend(items)
        if not res.get("assets", {}).get("nextPage"):
            break
        page += 1
    return assets


def index_directory(search_dir: Path) -> dict[str, list[Path]]:
    """Рекурсивно сканирует директорию и собирает карту {имя_файла: [список_путей]}."""
    file_index = {}
    if not search_dir.exists():
        print(f"[Внимание] Директория для поиска дубликатов не существует: {search_dir}", file=sys.stderr)
        return file_index

    for root, _, files in os.walk(search_dir):
        for fname in files:
            full_path = Path(root) / fname
            file_index.setdefault(fname, []).append(full_path)
    return file_index


def main():
    parser = argparse.ArgumentParser(
        description="Экспорт файлов альбома Immich с рекурсивным поиском дубликатов в отдельной директории."
    )
    parser.add_argument("album", help="Точное название альбома в Immich")
    parser.add_argument("target_dir", help="Директория назначения (внутри неё будет создана папка альбома)")
    parser.add_argument("search_dir", help="Директория для рекурсивного поиска дубликатов по имени файла")
    parser.add_argument(
        "--api-key",
        default=os.environ.get("IMMICH_API_KEY"),
        help="API-ключ Immich (или задайте через переменную окружения IMMICH_API_KEY)",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("IMMICH_URL", DEFAULT_IMMICH_URL),
        help=f"URL сервера Immich (по умолчанию: {DEFAULT_IMMICH_URL})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Тестовый прогон без создания папок и копирования файлов",
    )

    args = parser.parse_args()

    if not args.api_key:
        print("Ошибка: не указан API-ключ. Передайте --api-key или задайте IMMICH_API_KEY.", file=sys.stderr)
        sys.exit(1)

    target_root = Path(args.target_dir).resolve()
    search_root = Path(args.search_dir).resolve()
    album_dest_dir = target_root / args.album

    if args.dry_run:
        print("=== РЕЖИМ DRY-RUN (изменения на диск записываться не будут) ===\n")

    print(f"Поиск альбома '{args.album}' в Immich ({args.url})...")
    album_info = get_album_by_name(args.url, args.api_key, args.album)
    assets = get_album_assets(args.url, args.api_key, album_info["id"])
    print(f"Найдено элементов в альбоме: {len(assets)}\n")

    if not assets:
        print("Альбом пуст. Завершение работы.")
        return

    print(f"Рекурсивное сканирование '{search_root}' на наличие дубликатов по имени...")
    indexed_files = index_directory(search_root)

    if not args.dry_run:
        album_dest_dir.mkdir(parents=True, exist_ok=True)
    else:
        print(f"[DRY-RUN] Создание директории: {album_dest_dir}")

    duplicates_found = []
    copied_count = 0
    missing_sources = 0

    print("\nОбработка файлов:")
    for asset in assets:
        container_src = asset.get("originalPath")
        if not container_src:
            continue

        src_path = map_container_path(container_src)
        file_name = src_path.name
        dest_path = album_dest_dir / file_name

        # Поиск дубликатов по имени в указанной директории search_root
        if file_name in indexed_files:
            duplicates_found.append((file_name, indexed_files[file_name]))

        if not src_path.exists():
            print(f"  [ПРОПУСК] Исходный файл не найден на диске: {src_path}")
            missing_sources += 1
            continue

        if args.dry_run:
            print(f"  [DRY-RUN] Копирование: {src_path} -> {dest_path}")
            copied_count += 1
        else:
            try:
                shutil.copy2(src_path, dest_path)
                print(f"  [OK] Скопирован: {file_name}")
                copied_count += 1
            except OSError as e:
                print(f"  [ОШИБКА] Не удалось скопировать {src_path}: {e}", file=sys.stderr)

    # Итоговый отчет
    print("\n" + "=" * 60)
    print(f"Итого обработано: {copied_count} | Отсутствует исходников: {missing_sources}")

    if duplicates_found:
        print(f"\nНайдены дубликаты по имени в '{search_root}' ({len(duplicates_found)} шт.):")
        for fname, paths in duplicates_found:
            print(f"  * {fname}:")
            for p in paths:
                print(f"      - {p}")
    else:
        print(f"\nДубликатов по имени в '{search_root}' не обнаружено.")


if __name__ == "__main__":
    main()
