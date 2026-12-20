#!/usr/bin/env python3
import argparse
import json
import logging
import os
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Example:
# sudo -u archive_admin IMMICH_API_KEY="$IMMICH_API_KEY" export_album.py "2026-10-24_Moscow_Kanikuly" /mnt/nas/archive/custom/Themes /mnt/nas/archive/custom/PhoneExport --log-dir /tmp

# Настройки по умолчанию под вашу инфраструктуру
DEFAULT_IMMICH_URL = "http://192.168.89.203:2283"

# Соответствие путей внутри контейнера Immich реальным путям на хосте
PATH_MAPPINGS = {
    "/external/": "/mnt/nas/archive/custom/",
    "/data/": "/mnt/nas/archive/immich/",
}

logger = logging.getLogger("immich_exporter")


class ExactLevelFilter(logging.Filter):
    """Фильтр для записи в файл строго определенного уровня логов."""
    def __init__(self, level: int):
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno == self.level


def setup_logging(log_dir: Path) -> tuple[Path, Path]:
    """Настраивает вывод логов в консоль и раздельные файлы для успехов и ошибок."""
    log_dir.mkdir(parents=True, exist_ok=True)
    success_log_path = log_dir / "export_success.log"
    error_log_path = log_dir / "export_errors.log"

    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()

    file_formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    console_formatter = logging.Formatter("%(message)s")

    # 1. Файл только для успешных операций (уровень INFO)
    success_handler = logging.FileHandler(success_log_path, mode="a", encoding="utf-8")
    success_handler.setLevel(logging.INFO)
    success_handler.addFilter(ExactLevelFilter(logging.INFO))
    success_handler.setFormatter(file_formatter)

    # 2. Файл для неуспешных операций и предупреждений (WARNING, ERROR, CRITICAL)
    error_handler = logging.FileHandler(error_log_path, mode="a", encoding="utf-8")
    error_handler.setLevel(logging.WARNING)
    error_handler.setFormatter(file_formatter)

    # 3. Вывод в консоль (все события от INFO и выше)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(console_formatter)

    logger.addHandler(success_handler)
    logger.addHandler(error_handler)
    logger.addHandler(console_handler)

    return success_log_path, error_log_path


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
        err_body = e.read().decode("utf-8", errors="ignore")
        logger.error(f"[Ошибка API] HTTP {e.code} при запросе {url}: {err_body}")
        sys.exit(1)
    except urllib.error.URLError as e:
        logger.error(f"[Ошибка сети] Не удалось подключиться к {url}: {e.reason}")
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
        logger.error(f"Альбом с именем '{album_name}' не найден.")
        sys.exit(1)
    if len(matched) > 1:
        logger.warning(
            f"Найдено несколько альбомов с именем '{album_name}'. "
            f"Используется первый (ID: {matched[0]['id']})."
        )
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
        logger.warning(f"[Внимание] Директория для поиска дубликатов не существует: {search_dir}")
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
        "--log-dir",
        default=".",
        help="Директория для сохранения лог-файлов (по умолчанию: текущая папка)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Тестовый прогон без создания папок и копирования файлов",
    )

    args = parser.parse_args()

    log_dir = Path(args.log_dir).resolve()
    success_log, error_log = setup_logging(log_dir)

    logger.info("=" * 60)
    logger.info(f"Запуск экспорта альбома: '{args.album}'")

    if not args.api_key:
        logger.error("Ошибка: не указан API-ключ. Передайте --api-key или задайте IMMICH_API_KEY.")
        sys.exit(1)

    target_root = Path(args.target_dir).resolve()
    search_root = Path(args.search_dir).resolve()
    album_dest_dir = target_root / args.album

    if args.dry_run:
        logger.info("=== РЕЖИМ DRY-RUN (изменения на диск записываться не будут) ===")

    logger.info(f"Поиск альбома '{args.album}' в Immich ({args.url})...")
    album_info = get_album_by_name(args.url, args.api_key, args.album)
    assets = get_album_assets(args.url, args.api_key, album_info["id"])
    logger.info(f"Найдено элементов в альбоме: {len(assets)}")

    if not assets:
        logger.info("Альбом пуст. Завершение работы.")
        return

    logger.info(f"Рекурсивное сканирование '{search_root}' на наличие дубликатов по имени...")
    indexed_files = index_directory(search_root)

    if not args.dry_run:
        try:
            album_dest_dir.mkdir(parents=True, exist_ok=True)
            logger.info(f"Целевая директория готова: {album_dest_dir}")
        except OSError as e:
            logger.error(f"Критическая ошибка при создании директории {album_dest_dir}: {e}")
            sys.exit(1)
    else:
        logger.info(f"[DRY-RUN] Создание директории: {album_dest_dir}")

    duplicates_found = []
    copied_count = 0
    missing_sources = 0
    error_count = 0

    logger.info("Обработка файлов:")
    for asset in assets:
        asset_id = asset.get("id", "unknown_id")
        container_src = asset.get("originalPath")
        if not container_src:
            logger.warning(f"  [ПРОПУСК] У элемента ID {asset_id} отсутствует поле originalPath.")
            missing_sources += 1
            continue

        src_path = map_container_path(container_src)
        file_name = src_path.name
        dest_path = album_dest_dir / file_name

        # Поиск дубликатов по имени в указанной директории search_root
        if file_name in indexed_files:
            duplicates_found.append((file_name, indexed_files[file_name]))
            dup_list = ", ".join(str(p) for p in indexed_files[file_name])
            logger.info(f"  [ДУБЛИКАТ] Файл '{file_name}' найден в search_dir: {dup_list}")

        if not src_path.exists():
            logger.warning(f"  [ПРОПУСК] Исходный файл не найден на диске: {src_path} (ID: {asset_id})")
            missing_sources += 1
            continue

        if args.dry_run:
            logger.info(f"  [DRY-RUN] Копирование: {src_path} -> {dest_path}")
            copied_count += 1
        else:
            try:
                shutil.copy2(src_path, dest_path)
                logger.info(f"  [OK] Скопирован: {src_path} -> {dest_path}")
                copied_count += 1
            except OSError as e:
                logger.error(f"  [ОШИБКА] Не удалось скопировать {src_path} -> {dest_path}: {e}")
                error_count += 1

    # Итоговый отчет
    logger.info("=" * 60)
    summary_msg = (
        f"Итого обработано: {copied_count} | "
        f"Отсутствует исходников: {missing_sources} | "
        f"Ошибок копирования: {error_count}"
    )
    logger.info(summary_msg)
    if missing_sources > 0 or error_count > 0:
        logger.warning(f"Завершено с проблемами. {summary_msg}")

    if duplicates_found:
        logger.info(f"Найдены дубликаты по имени в '{search_root}' ({len(duplicates_found)} шт.):")
        for fname, paths in duplicates_found:
            logger.info(f"  * {fname}:")
            for p in paths:
                logger.info(f"      - {p}")
    else:
        logger.info(f"Дубликатов по имени в '{search_root}' не обнаружено.")

    logger.info(f"Лог успешных операций: {success_log}")
    logger.info(f"Лог ошибок и пропусков: {error_log}")


if __name__ == "__main__":
    main()
