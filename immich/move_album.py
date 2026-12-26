#!/usr/bin/env python3
import argparse
import filecmp
import http.client
import json
import logging
import os
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DEFAULT_IMMICH_URL = "http://127.0.0.1:2283"
ARCHIVE_ROOT = Path("/mnt/nas/archive")
PATH_MAPPINGS = {
    "/external/": ARCHIVE_ROOT / "custom",
    "/data/": ARCHIVE_ROOT / "immich",
}
BATCH_SIZE = 100
POLL_INTERVAL = 5
logger = logging.getLogger("immich_mover")


@dataclass(frozen=True)
class PlannedCopy:
    asset_id: str
    source: Path
    destination: Path
    source_stamp: tuple
    external: bool


def setup_logging(log_file: Path) -> None:
    logger.setLevel(logging.INFO)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(console)

    log_file.parent.mkdir(parents=True, exist_ok=True)
    journal = logging.FileHandler(log_file, mode="a", encoding="utf-8")
    journal.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(journal)


def api_request(base_url: str, endpoint: str, api_key: str, method: str = "GET", payload: dict | None = None):
    base_url = base_url.rstrip("/")
    if not base_url.endswith("/api"):
        base_url += "/api"

    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(f"{base_url}/{endpoint}", data=data, headers=headers, method=method)
    request.add_unredirected_header("x-api-key", api_key)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read()
            return json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        exc.close()
        raise RuntimeError(f"HTTP {exc.code} при запросе {method} {endpoint}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Ошибка сети при запросе {endpoint}: {exc.reason}") from exc


def get_album_by_name(albums: list, album_name: str, *, role: str) -> dict:
    matched = [album for album in albums if album.get("albumName") == album_name]
    if not matched:
        raise RuntimeError(f"Имя {role} альбома {album_name!r} не найдено.")
    if len(matched) > 1:
        ids = ", ".join(album["id"] for album in matched)
        raise RuntimeError(f"Имя {role} альбома {album_name!r} не уникально (ID: {ids}).")
    return matched[0]


def search_assets(base_url: str, api_key: str, filters: dict):
    page = 1
    while True:
        payload = {**filters, "page": page, "size": 250}
        result = api_request(base_url, "search/metadata", api_key, "POST", payload)["assets"]
        yield from result["items"]
        if not result.get("nextPage"):
            return
        page += 1


def get_album_assets(base_url: str, api_key: str, album_id: str) -> list:
    return list(search_assets(base_url, api_key, {"albumIds": [album_id]}))


def map_container_path(container_path: str) -> Path:
    for container_prefix, host_prefix in PATH_MAPPINGS.items():
        if container_path.startswith(container_prefix):
            return host_prefix / container_path[len(container_prefix):].lstrip("/")
    return Path(container_path)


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


def file_stamp(path: Path) -> tuple:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.resolve() != path:
        raise ValueError(f"Ожидался обычный файл по пути {path}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def album_snapshot(assets: list) -> dict:
    return {asset["id"]: (asset["originalPath"], asset.get("livePhotoVideoId")) for asset in assets}


def plan_copies(api, assets: list, directory: Path, user_id: str) -> list[PlannedCopy]:
    originals = {asset["id"]: asset for asset in assets}
    for asset in assets:
        motion_id = asset.get("livePhotoVideoId")
        if motion_id and motion_id not in originals:
            originals[motion_id] = api(f"assets/{motion_id}")

    reserved = set()
    source_paths = set()
    plan = []
    for asset_id, asset in originals.items():
        if asset["ownerId"] != user_id:
            raise RuntimeError(f"Исходный ассет {asset_id} принадлежит другому пользователю Immich")
        source = map_container_path(asset["originalPath"])
        external = source.is_relative_to(PATH_MAPPINGS["/external/"])
        if not external and not source.is_relative_to(PATH_MAPPINGS["/data/"]):
            raise ValueError(f"Файл {asset_id} вне каталогов Immich: {source}")
        if source.parent == directory or source in source_paths:
            raise ValueError(f"Исходный путь совпадает с каталогом назначения или другим исходником: {source}")
        stamp = file_stamp(source)
        if external and not os.access(source.parent, os.W_OK | os.X_OK):
            raise PermissionError(f"Нет доступа на удаление файлов из {source.parent}")

        filename = asset.get("originalFileName")
        if not filename or filename in {".", ".."} or any(char in filename for char in "/\\\0"):
            filename = source.name
        destination = available_path(directory, filename, reserved)
        reserved.add(destination)
        source_paths.add(source)
        plan.append(PlannedCopy(asset_id, source, destination, stamp, external))
    return plan


def library_for_path(libraries: list, path: str) -> dict:
    matches = [
        library for library in libraries
        if any(Path(path).is_relative_to(root) for root in library["importPaths"])
    ]
    if len(matches) != 1:
        raise RuntimeError(f"Путь {path} должен входить ровно в одну внешнюю библиотеку Immich")
    return matches[0]


def wait_for_copies(url, api_key, plan, container_directory, library_id, timeout) -> dict:
    prefix = container_directory.rstrip("/") + "/"
    expected_sizes = {prefix + item.destination.name: item.source_stamp[2] for item in plan}
    originals = {item.asset_id for item in plan}
    # Поиск Immich использует LIKE. Точный путь дополнительно проверяется в ответе.
    escaped_prefix = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    filters = {"originalPath": escaped_prefix, "libraryId": library_id, "isOffline": False, "withExif": True}
    deadline = time.monotonic() + timeout
    while True:
        found = {}
        pending_metadata = set()
        for asset in search_assets(url, api_key, filters):
            path = asset.get("originalPath")
            if path in expected_sizes:
                asset_id = asset["id"]
                if asset_id in originals or (path in found and found[path] != asset_id):
                    raise RuntimeError(f"Immich неоднозначно сопоставил копию {path}")
                found[path] = asset_id
                indexed_size = (asset.get("exifInfo") or {}).get("fileSizeInByte")
                if indexed_size != expected_sizes[path]:
                    pending_metadata.add(path)
        if len(set(found.values())) != len(found):
            raise RuntimeError("Immich сопоставил несколько путей одному ассету")
        if found.keys() == expected_sizes.keys() and not pending_metadata:
            return found
        if time.monotonic() >= deadline:
            missing = sorted(expected_sizes.keys() - found.keys())
            raise RuntimeError(
                f"Immich не завершил проверку копий. Отсутствуют в индексе: {missing}. "
                f"Нет метаданных или размер отличается: {sorted(pending_metadata)}."
            )
        time.sleep(POLL_INTERVAL)


def add_copies(api, album_id: str, copies: dict) -> None:
    ids = list(copies.values())
    for start in range(0, len(ids), BATCH_SIZE):
        batch = ids[start:start + BATCH_SIZE]
        results = api(f"albums/{album_id}/assets", "PUT", {"ids": batch})
        present = {
            result.get("id", result.get("assetId"))
            for result in results
            if result["success"] or result.get("error") == "duplicate"
        }
        if len(results) != len(batch) or present != set(batch):
            failures = [result for result in results if not result["success"] and result.get("error") != "duplicate"]
            raise RuntimeError(f"Immich подтвердил наличие {len(present)} из {len(batch)} копий в альбоме: {failures}")


def verify_destination(url, api_key, album_id: str, copies: dict, existing_ids: set[str] | None) -> None:
    assets = get_album_assets(url, api_key, album_id)
    paths_by_id = {asset["id"]: asset["originalPath"] for asset in assets}
    if any(paths_by_id.get(asset_id) != path for path, asset_id in copies.items()):
        raise RuntimeError(f"В альбоме {album_id} отсутствуют некоторые проверенные копии")
    if existing_ids is None and len(assets) != len(copies):
        raise RuntimeError(f"Состав нового альбома {album_id} не совпадает с полным набором копий")
    if existing_ids is not None and not existing_ids.issubset(paths_by_id):
        raise RuntimeError(f"В целевом альбоме {album_id} отсутствуют некоторые из его прежних ассетов")


def rename_album(api, album_id: str, name: str) -> None:
    updated = api(f"albums/{album_id}", "PATCH", {"albumName": name})
    if updated["albumName"] != name:
        raise RuntimeError(f"Immich не подтвердил имя альбома ID {album_id}: {name!r}")


def remove_originals(api, plan: list[PlannedCopy], source_libraries: set[str], timeout: int) -> None:
    managed = [item for item in plan if not item.external]
    for start in range(0, len(managed), BATCH_SIZE):
        batch = managed[start:start + BATCH_SIZE]
        api("assets", "DELETE", {"ids": [item.asset_id for item in batch], "force": True})

    deadline = time.monotonic() + timeout
    while remaining := [item.source for item in managed if os.path.lexists(item.source)]:
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Immich ещё не удалил управляемые оригиналы: {remaining}")
        time.sleep(POLL_INTERVAL)
    for item in plan:
        if item.external:
            if file_stamp(item.source) != item.source_stamp:
                raise RuntimeError(f"Исходник изменился: {item.source}")
            item.source.unlink()
        logger.info("Удалён оригинал %s", item.source)

    for library_id in sorted(source_libraries):
        api(f"libraries/{library_id}/scan", "POST")


def move_album(args) -> None:
    def api(endpoint, method="GET", payload=None):
        return api_request(args.url, endpoint, args.api_key, method, payload)

    albums = api("albums")
    album = get_album_by_name(albums, args.album, role="исходного")
    album_id = album["id"]

    existing_ids = None
    if args.target_album is None:
        target = args.target_dir.expanduser().resolve()
        destination_name = None
        if args.create_album:
            destination_name = f"[MOVED_{datetime.now():%Y%m%d-%H%M}] {args.album}"
        destination_id = None
    else:
        destination = get_album_by_name(albums, args.target_album, role="целевого")
        destination_id = destination["id"]
        destination_name = destination["albumName"]
        if destination_id == album_id:
            raise RuntimeError("Исходный и целевой альбомы совпадают")
        destination_assets = get_album_assets(args.url, args.api_key, destination_id)
        existing_ids = {asset["id"] for asset in destination_assets}
        if (len(existing_ids) != len(destination_assets)
                or destination.get("assetCount", len(destination_assets)) != len(destination_assets)):
            raise RuntimeError(f"Immich вернул неполный или неоднозначный список ассетов альбома {destination_name!r}")
        if not destination_assets:
            raise RuntimeError(f"Целевой альбом {destination_name!r} пуст. Невозможно определить каталог.")

        directories = set()
        for asset in destination_assets:
            original_path = asset.get("originalPath")
            if not original_path or not (path := map_container_path(original_path)).is_absolute():
                raise RuntimeError(f"Не удалось определить путь ассета {asset['id']} в целевом альбоме")
            directories.add(path.parent.resolve())
        if len(directories) != 1:
            paths = ", ".join(str(path) for path in sorted(directories))
            raise RuntimeError(f"Целевой альбом {destination_name!r} содержит файлы из нескольких каталогов: {paths}")
        target = directories.pop()

    external_root = PATH_MAPPINGS["/external/"]
    if not target.is_relative_to(external_root) or target == external_root:
        raise ValueError(f"Каталог назначения должен находиться внутри {external_root}")
    if target.exists() and not target.is_dir():
        raise ValueError(f"Путь назначения не является каталогом: {target}")
    container_directory = "/external/" + target.relative_to(external_root).as_posix()

    setup_logging(args.log_file.expanduser().absolute())
    user_id = api("users/me")["id"]
    album_owner = album.get("ownerId") or album["albumUsers"][0]["user"]["id"]
    if album_owner != user_id:
        raise RuntimeError("Удаление исходного альбома требует ключа его владельца")
    assets = get_album_assets(args.url, args.api_key, album_id)
    snapshot = album_snapshot(assets)
    if len(snapshot) != len(assets) or album.get("assetCount", len(assets)) != len(assets):
        raise RuntimeError("Immich вернул неполный или неоднозначный список исходных ассетов")

    plan = plan_copies(api, assets, target, user_id)
    needs_library = bool(plan) or destination_name is not None
    libraries = api("libraries") if needs_library else []
    target_library_id = (
        library_for_path(libraries, container_directory)["id"] if needs_library else None
    )
    source_libraries = {
        library_for_path(libraries, "/external/" + item.source.relative_to(external_root).as_posix())["id"]
        for item in plan if item.external
    }

    logger.info("Исходный альбом %r (ID %s).", args.album, album_id)
    if args.create_album:
        logger.info("Будет создан новый альбом %r.", destination_name)
    elif destination_id is not None:
        logger.info("Целевой альбом %r (ID %s).", destination_name, destination_id)
    logger.info("Файлов к копированию: %d. Каталог: %s.", len(plan), target)
    if target_library_id is not None:
        logger.info("Библиотека назначения: %s.", target_library_id)
    if args.dry_run:
        for item in plan:
            logger.info("[DRY-RUN] %s -> %s", item.source, item.destination)
        return

    if args.create_album:
        destination_id = api("albums", "POST", {"albumName": destination_name})["id"]
        logger.info("Создан клон %r (ID %s)", destination_name, destination_id)
    target.mkdir(parents=True, exist_ok=True)
    copied_stamps = {}
    for item in plan:
        copy_original(item.source, item.destination)
        stamp = file_stamp(item.destination)
        if stamp[2] != item.source_stamp[2] or file_stamp(item.source) != item.source_stamp:
            raise RuntimeError(f"Исходник изменился при копировании: {item.source}")
        if destination_id is None:
            if not filecmp.cmp(item.source, item.destination, shallow=False):
                raise RuntimeError(f"Копия отличается от исходника: {item.source} -> {item.destination}")
            if file_stamp(item.source) != item.source_stamp or file_stamp(item.destination) != stamp:
                raise RuntimeError(f"Файл изменился при проверке копии: {item.source} -> {item.destination}")
        copied_stamps[item.destination] = stamp
        logger.info("Скопирован %s -> %s", item.source, item.destination)

    copies = {}
    if plan:
        api(f"libraries/{target_library_id}/scan", "POST")
        logger.info("Ожидание индексации копий и извлечения метаданных в Immich")
        copies = wait_for_copies(args.url, args.api_key, plan, container_directory, target_library_id, args.timeout)
        logger.info("Immich проиндексировал и обновил метаданные для %d копий.", len(copies))
    if destination_id is not None:
        add_copies(api, destination_id, copies)
        verify_destination(args.url, args.api_key, destination_id, copies, existing_ids)
        logger.info("В целевом альбоме %r проверено копий: %d.", destination_name, len(copies))
    else:
        logger.info("В каталоге %s побайтово проверено копий: %d.", target, len(plan))
    logger.info("Подтверждение удалит старый альбом и %d исходных файлов. "
                "Старые ассеты также исчезнут из других альбомов, где они использовались.", len(plan))
    try:
        confirmed = input("Для удаления введите ДА: ").strip() == "ДА"
    except EOFError:
        confirmed = False
    if not confirmed:
        logger.info("Удаление отменено. Копии сохранены в каталоге %s.", target)
        return

    current = api(f"albums/{album_id}")
    current_assets = get_album_assets(args.url, args.api_key, album_id)
    if current["albumName"] != args.album or current.get("assetCount", len(current_assets)) != len(snapshot):
        raise RuntimeError("Исходный альбом изменился после начала перемещения")
    if album_snapshot(current_assets) != snapshot:
        raise RuntimeError("Состав исходного альбома изменился после начала перемещения")
    if destination_id is not None:
        verify_destination(args.url, args.api_key, destination_id, copies, existing_ids)
    for item in plan:
        source_changed = file_stamp(item.source) != item.source_stamp
        copy_changed = file_stamp(item.destination) != copied_stamps[item.destination]
        if source_changed or copy_changed:
            raise RuntimeError(f"Файл изменился после копирования: {item.source} -> {item.destination}")

    logger.info("Удаление подтверждено. Исходный альбом ID %s.", album_id)
    if args.create_album:
        # Проверяем право обновления имени нового альбома до удаления оригиналов.
        rename_album(api, destination_id, destination_name)
    remove_originals(api, plan, source_libraries, args.timeout)
    api(f"albums/{album_id}", "DELETE")
    logger.info("Удалён исходный альбом ID %s", album_id)
    if args.create_album:
        rename_album(api, destination_id, args.album)
        destination_name = args.album
    elif destination_id is not None:
        removed_ids = {item.asset_id for item in plan}
        verify_destination(args.url, args.api_key, destination_id, copies, existing_ids - removed_ids)
    if destination_id is None:
        logger.info("Перемещение завершено. Файлы в каталоге %s.", target)
    else:
        logger.info("Перемещение завершено. Альбом %r (ID %s).", destination_name, destination_id)


def main() -> int:
    parser = argparse.ArgumentParser(description="Переместить альбом Immich внутри датасета archive.")
    parser.add_argument("album", help="Точное название исходного альбома")
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--target-dir", type=Path, help="Каталог назначения для переноса файлов")
    destination.add_argument("--target-album", help="Точное имя существующего альбома с файлами из одного каталога")
    parser.add_argument("--create-album", action="store_true", help="Создать альбом при переносе с --target-dir")
    parser.add_argument("--log-file", required=True, type=Path, help="Путь к журналу перемещения")
    parser.add_argument(
        "--url",
        default=os.environ.get("IMMICH_URL", DEFAULT_IMMICH_URL),
        help=f"URL сервера Immich (по умолчанию: {DEFAULT_IMMICH_URL})",
    )
    parser.add_argument("--api-key", help="API-ключ Immich, если IMMICH_API_KEY не задана или пуста")
    parser.add_argument("--timeout", type=int, default=900, help="Лимит ожидания фоновой операции в секундах")
    parser.add_argument("--dry-run", action="store_true", help="Записать план без копирования и изменений в Immich")
    args = parser.parse_args()
    if args.create_album and args.target_dir is None:
        parser.error("--create-album используется только вместе с --target-dir")
    args.api_key = os.environ.get("IMMICH_API_KEY") or args.api_key
    if not args.api_key or args.timeout <= 0:
        parser.error("нужны API-ключ (--api-key или IMMICH_API_KEY) и положительный --timeout")

    try:
        move_album(args)
    except KeyboardInterrupt:
        logger.warning("Перемещение прервано. Проверьте последние операции в журнале.")
        return 130
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
        if logger.handlers:
            logger.error("Ошибка перемещения: %s", exc)
        else:
            print(f"Ошибка перемещения: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
