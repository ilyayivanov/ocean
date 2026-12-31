#!/usr/bin/env python3
import argparse
import http.client
import json
import logging
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

# Example:
# IMMICH_API_KEY=... python3 scripts/immich/export_album.py "Название альбома" /mnt/nas/archive/export --log-file /tmp/immich-export.log --dry-run
# sudo -u archive_admin IMMICH_API_KEY="$IMMICH_API_KEY" python3 scripts/immich/export_album.py "2026-10-24_Moscow_Kanikuly" /mnt/nas/archive/custom/Themes /mnt/nas/archive/custom/PhoneExport --log-dir /tmp

# Настройки по умолчанию под вашу инфраструктуру
DEFAULT_IMMICH_URL = "http://127.0.0.1:2283"
ARCHIVE_ROOT = Path("/mnt/nas/archive")

# Соответствие путей внутри контейнера Immich реальным путям на хосте
PATH_MAPPINGS = {
    "/external/": ARCHIVE_ROOT / "custom",
    "/data/": ARCHIVE_ROOT / "immich",
}

logger = logging.getLogger("immich_exporter")


class ExactLevelFilter(logging.Filter):
    """Фильтр для записи в файл строго определенного уровня логов."""
    def __init__(self, level: int):
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno == self.level


def setup_logging(log_dir: Path, log_file: Path | None) -> tuple[Path, ...]:
    logger.setLevel(logging.DEBUG)

    file_formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    console_formatter = logging.Formatter("%(message)s")

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(console_formatter)
    logger.addHandler(console_handler)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
        handler.setLevel(logging.INFO)
        handler.setFormatter(file_formatter)
        logger.addHandler(handler)
        return (log_file,)

    log_dir.mkdir(parents=True, exist_ok=True)
    success_log_path = log_dir / "export_success.log"
    error_log_path = log_dir / "export_errors.log"

    # 1. Файл только для успешных операций (уровень INFO)
    success_handler = logging.FileHandler(success_log_path, mode="a", encoding="utf-8")
    success_handler.setLevel(logging.INFO)
    success_handler.addFilter(ExactLevelFilter(logging.INFO))
    success_handler.setFormatter(file_formatter)

    # 2. Файл для неуспешных операций и предупреждений (WARNING, ERROR, CRITICAL)
    error_handler = logging.FileHandler(error_log_path, mode="a", encoding="utf-8")
    error_handler.setLevel(logging.WARNING)
    error_handler.setFormatter(file_formatter)

    logger.addHandler(success_handler)
    logger.addHandler(error_handler)

    return success_log_path, error_log_path


def api_request(base_url: str, endpoint: str, api_key: str, method: str = "GET", payload: dict | None = None):
    base_url = base_url.rstrip("/")
    if not base_url.endswith("/api"):
        base_url += "/api"
    url = f"{base_url}/{endpoint}"
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    req.add_unredirected_header("x-api-key", api_key)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read()
            return json.loads(body) if body else None
    except urllib.error.HTTPError as e:
        e.close()
        raise RuntimeError(f"HTTP {e.code} при запросе {endpoint}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"Ошибка сети при запросе {endpoint}: {e.reason}") from e


def map_container_path(container_path: str) -> Path:
    """Преобразует путь внутри Docker-контейнера в путь на хост-системе."""
    for container_prefix, host_prefix in PATH_MAPPINGS.items():
        if container_path.startswith(container_prefix):
            return host_prefix / container_path[len(container_prefix):].lstrip("/")
    return Path(container_path)


def get_album_by_name(base_url: str, api_key: str, album_name: str, *, allow_ambiguous=False) -> dict:
    albums = api_request(base_url, "albums", api_key)
    matched = [a for a in albums if a.get("albumName") == album_name]
    if not matched:
        raise RuntimeError(f"Альбом с именем {album_name!r} не найден.")
    if len(matched) > 1:
        if not allow_ambiguous:
            ids = ", ".join(album["id"] for album in matched)
            raise RuntimeError(f"Несколько альбомов с именем {album_name!r} (ID: {ids}).")
        logger.warning(
            f"Найдено несколько альбомов с именем '{album_name}'. "
            f"Используется первый (ID: {matched[0]['id']})."
        )
    return matched[0]


def available_path(directory: Path, filename: str, reserved: set[Path]) -> Path:
    path = directory / filename
    stem, suffix = path.stem, path.suffix
    number = 2
    while path in reserved or os.path.lexists(path):
        path = directory / f"{stem} ({number}){suffix}"
        number += 1
    return path


def copy_original(source: Path, destination: Path) -> None:
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".immich-") as temp_dir:
        temp_path = Path(temp_dir) / "original"
        shutil.copy2(source, temp_path)
        # Публикуем готовый файл без перезаписи, даже если имя занял другой процесс.
        os.link(temp_path, destination)


def export_originals(assets: list, directory: Path, *, dry_run: bool) -> int:
    logger.info("Оригиналов к экспорту: %d", len(assets))
    if directory.exists() and not directory.is_dir():
        raise RuntimeError(f"Путь назначения не является каталогом: {directory}")
    if not dry_run:
        directory.mkdir(parents=True, exist_ok=True)

    archive_root = ARCHIVE_ROOT.resolve()
    reserved = set()
    errors = 0
    for asset in assets:
        asset_id = asset.get("id", "?")
        original_path = asset.get("originalPath")
        try:
            if not original_path:
                raise ValueError("Immich не вернул originalPath")
            source = map_container_path(original_path).resolve()
            if not source.is_relative_to(archive_root):
                raise ValueError(f"Путь {original_path!r} не соответствует файлу в {archive_root}")
            if not source.is_file():
                raise FileNotFoundError(f"Исходный файл недоступен: {source}")

            filename = asset.get("originalFileName")
            if not filename or filename in {".", ".."} or any(char in filename for char in "/\\\0"):
                filename = source.name
            destination = available_path(directory, filename, reserved)
            reserved.add(destination)
            if dry_run:
                logger.info("[DRY-RUN] %s -> %s", source, destination)
            else:
                copy_original(source, destination)
                logger.info("Скопирован: %s -> %s", source, destination)
        except (OSError, ValueError) as exc:
            logger.error("Файл %s: %s", asset_id, exc)
            errors += 1

    action = "Запланировано" if dry_run else "Скопировано"
    logger.info("%s: %d из %d. Ошибок: %d.", action, len(assets) - errors, len(assets), errors)
    return int(errors > 0)


def search_assets(base_url: str, api_key: str, filters: dict):
    """Перебирает страницы результатов поиска Immich."""
    page = 1
    while True:
        payload = {**filters, "page": page, "size": 250}
        res = api_request(base_url, "search/metadata", api_key, method="POST", payload=payload)["assets"]
        yield from res["items"]
        if not res.get("nextPage"):
            return
        page += 1


def get_album_assets(base_url: str, api_key: str, album_id: str) -> list:
    return list(search_assets(base_url, api_key, {"albumIds": [album_id]}))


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
        description="Локальное копирование оригиналов альбома Immich из датасета archive."
    )
    parser.add_argument("album", help="Точное название альбома в Immich")
    parser.add_argument("target_dir", help="Каталог назначения (с search_dir создаётся подпапка альбома)")
    parser.add_argument("search_dir", nargs="?", help="Дополнительный каталог для рекурсивного поиска дубликатов")
    parser.add_argument(
        "--api-key",
        help="API-ключ Immich, если IMMICH_API_KEY не задана или пуста",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("IMMICH_URL", DEFAULT_IMMICH_URL),
        help=f"URL сервера Immich (по умолчанию: {DEFAULT_IMMICH_URL})",
    )
    logs = parser.add_mutually_exclusive_group()
    logs.add_argument(
        "--log-dir",
        default=".",
        help="Каталог раздельных журналов при запуске с search_dir",
    )
    logs.add_argument("--log-file", type=Path, help="Путь единого журнала, обязательный при запуске без search_dir")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Записать план экспорта в журнал без копирования медиафайлов",
    )

    args = parser.parse_args()
    args.api_key = os.environ.get("IMMICH_API_KEY") or args.api_key
    if args.search_dir is None and args.log_file is None:
        parser.error("укажите путь журнала через --log-file")

    log_dir = Path(args.log_dir).resolve()
    log_file = args.log_file.expanduser().absolute() if args.log_file is not None else None
    log_paths = setup_logging(log_dir, log_file)

    logger.info("=" * 60)
    logger.info(f"Запуск экспорта альбома: '{args.album}'")

    if not args.api_key:
        logger.error("Ошибка: не указан API-ключ. Передайте --api-key или задайте IMMICH_API_KEY.")
        sys.exit(1)

    target_root = Path(args.target_dir).expanduser().resolve()
    logger.info("Поиск альбома %r в Immich...", args.album)
    album_info = get_album_by_name(
        args.url, args.api_key, args.album, allow_ambiguous=args.search_dir is not None
    )
    assets = get_album_assets(args.url, args.api_key, album_info["id"])
    if args.search_dir is None:
        return export_originals(assets, target_root, dry_run=args.dry_run)

    search_root = Path(args.search_dir).resolve()
    album_dest_dir = target_root / args.album

    if args.dry_run:
        logger.info("=== РЕЖИМ DRY-RUN ===")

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

    for log_path in log_paths:
        logger.info("Журнал: %s", log_path)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
        if logger.handlers:
            logger.error("Ошибка экспорта: %s", exc)
        else:
            print(f"Ошибка экспорта: {exc}", file=sys.stderr)
        sys.exit(1)
