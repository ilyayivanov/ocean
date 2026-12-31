#!/usr/bin/env python3
"""Возобновляемый перенос альбома Immich в локально смонтированный архив."""
import argparse
from contextlib import closing, contextmanager
import fcntl
import http.client
import json
import logging
import os
from pathlib import Path
import select
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

NAS_MOUNT = Path("/mnt/nas/archive")
ARCHIVE_ROOT = NAS_MOUNT
DEFAULT_URL = "http://127.0.0.1:2283"
LOCK_PATH = Path("/tmp/immich-move-album.lock")
JOURNAL_VERSION = 1
BATCH_SIZE = 50
POLL_INTERVAL = 3
LOG = logging.getLogger("immich.move_album")


class MoveError(RuntimeError):
    pass


class WaitTimeout(MoveError):
    pass


def check_folder_album_creator_stopped():
    command = ["docker", "ps", "--format", "{{.Names}}\t{{.Image}}"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MoveError(f"Не удалось проверить запущенные контейнеры Docker: {error}") from None
    if result.returncode:
        detail = result.stderr.strip() or f"код выхода {result.returncode}"
        raise MoveError(f"Не удалось проверить запущенные контейнеры Docker: {detail}")

    creator = "immich-folder-album-creator"
    running = []
    for line in result.stdout.splitlines():
        name, separator, image = line.partition("\t")
        if not separator or not name or not image:
            raise MoveError("Не удалось прочитать список запущенных контейнеров Docker")
        repository = image.rsplit("/", 1)[-1].partition("@")[0].partition(":")[0]
        if creator in name.replace("_", "-").lower() or creator == repository.replace("_", "-").lower():
            running.append(f"{name} ({image})")
    if running:
        raise MoveError(f"Остановите запущенные контейнеры {creator} перед переносом: {', '.join(running)}")


class ApiError(MoveError):
    def __init__(self, status, endpoint, message=None):
        super().__init__(f"HTTP {status} при запросе {endpoint}")
        self.status = status
        self.message = message


def normalize_url(url):
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.query or parsed.fragment):
        raise MoveError("Укажите URL Immich без учётных данных, параметров и фрагмента")
    url = url.rstrip("/")
    return url if url.endswith("/api") else url + "/api"


class Immich:
    # Клиент HTTP и постраничное чтение основаны на move_album.py из 2270bdc.
    def __init__(self, url, key, timeout):
        self.url = url
        self.key = key
        self.timeout = timeout
        self.deadline = None

    def request(self, endpoint, method="GET", payload=None):
        headers = {"Accept": "application/json"}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"{self.url}/{endpoint}", data=data, headers=headers, method=method
        )
        request.add_unredirected_header("x-api-key", self.key)
        timeout = min(60, self.timeout)
        if self.deadline is not None:
            timeout = min(timeout, self.deadline - time.monotonic())
            if timeout <= 0:
                raise TimeoutError("истёк лимит ожидания ответа Immich")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as error:
            message = None
            with error:
                if error.code == 400:
                    try:
                        message = json.loads(error.read()).get("message")
                    except (ValueError, AttributeError):
                        pass
            raise ApiError(error.code, f"{method} {endpoint}", message) from None
        except (urllib.error.URLError, http.client.HTTPException):
            raise MoveError(f"Ошибка связи с Immich при запросе {method} {endpoint}") from None

    def optional(self, resource, object_id):
        try:
            return self.request(f"{resource}/{object_id}")
        except ApiError as error:
            # Immich 4 возвращает 400 при отсутствии записи или прав на неё.
            if error.status == 404 or (
                error.status == 400
                and error.message == f"Not found or no {resource[:-1]}.read access"
            ):
                return None
            raise

    def search(self, filters):
        page = 1
        while True:
            result = self.request(
                "search/metadata", "POST", {**filters, "page": page, "size": 250}
            )["assets"]
            yield from result["items"]
            next_page = result.get("nextPage")
            if not next_page:
                return
            if int(next_page) != page + 1:
                raise MoveError("Immich вернул неожиданную страницу результатов")
            page += 1

    def wait(self, description, ready):
        self.deadline = time.monotonic() + self.timeout
        try:
            while True:
                result = ready()
                if result:
                    return result
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(POLL_INTERVAL, remaining))
        except TimeoutError:
            pass
        finally:
            self.deadline = None
        raise WaitTimeout(f"Истёк лимит ожидания: {description}")


def checked_path(path):
    """Проверить компоненты пути без resolve(), который скрывает симлинки."""
    if not path.is_absolute() or path.anchor != "/" or ".." in path.parts:
        raise MoveError(f"Недопустимый путь: {path}")
    for parent in (*reversed(path.parents), path):
        if parent.is_symlink():
            raise MoveError(f"Симлинк в пути: {parent}")
    return path


def file_info(path):
    checked_path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise MoveError(f"Ожидался обычный файл: {path}")
    return info


def file_size(path):
    info = file_info(path)
    if info is None:
        raise MoveError(f"Файл недоступен: {path}")
    return info.st_size


def planned_size(file):
    if "size" in file:
        return file["size"]
    return file["fingerprint"]["size"]  # Журналы, созданные до упрощения проверки.


def verify_file(path, size):
    if file_size(path) != size:
        raise MoveError(f"Размер файла не совпадает с планом: {path}")


def archive_roots():
    roots = ARCHIVE_ROOT / "immich", ARCHIVE_ROOT / "custom"
    for path in roots:
        if not checked_path(path).is_dir() or not os.access(path, os.R_OK | os.X_OK):
            raise MoveError(f"Каталог архива недоступен: {path}")
    if ARCHIVE_ROOT == NAS_MOUNT and not any(
        mount == NAS_MOUNT and fs_type in {"nfs", "nfs4", "cifs", "smb3"}
        for mount, fs_type in mounted_filesystems()
    ):
        raise MoveError(f"NAS не смонтирован в {NAS_MOUNT}")
    return roots


def source_path(container_path):
    path = Path(container_path)
    for root, subdir in ((Path("/data"), "immich"), (Path("/external"), "custom")):
        if path != root and path.is_relative_to(root):
            return checked_path(ARCHIVE_ROOT / subdir / path.relative_to(root))
    raise MoveError(f"Оригинал вне /data и /external: {path}")


def external_path(path):
    return str(Path("/external") / path.relative_to(ARCHIVE_ROOT / "custom"))


def get_album_by_name(albums, name):
    matches = [album for album in albums if album["albumName"] == name]
    if len(matches) != 1:
        raise MoveError(f"Ожидался один альбом {name!r}, найдено: {len(matches)}")
    return matches[0]["id"]


def album_owner(album):
    if album.get("ownerId") or album.get("owner"):
        return album.get("ownerId") or album["owner"]["id"]
    owners = [entry["user"]["id"] for entry in album["albumUsers"] if entry["role"] == "owner"]
    if len(owners) != 1:
        raise MoveError(f"Не удалось определить владельца альбома {album['id']}")
    return owners[0]


def read_album(api, album_id, user):
    album = api.optional("albums", album_id)
    if album is None:
        raise MoveError(f"Альбом {album_id} недоступен")
    if album_owner(album) != user:
        raise MoveError(f"Требуется ключ владельца альбома {album['albumName']!r}")
    return {
        "id": album_id, "name": album["albumName"], "cover": album.get("albumThumbnailAssetId"),
    }


def album_assets(api, album_id):
    return {asset["id"]: asset for asset in api.search({"albumIds": [album_id]})}


def library_for(api, directory, user):
    path = Path(external_path(directory))
    matches = []
    for library in api.request("libraries"):
        roots = [Path(root) for root in library["importPaths"]]
        if any(path.is_relative_to(root) or root.is_relative_to(path) for root in roots):
            matches.append(library)
    if (len(matches) != 1 or matches[0]["ownerId"] != user
            or not any(path.is_relative_to(root) for root in matches[0]["importPaths"])):
        raise MoveError(f"Каталог {path} должен входить ровно в одну внешнюю библиотеку владельца")
    return matches[0]["id"]


def sidecar_for(path, directory_entries):
    entries = directory_entries.get(path.parent)
    if entries is None:
        entries = list(path.parent.iterdir())
        directory_entries[path.parent] = entries
    names = {path.name.casefold() + ".xmp", path.stem.casefold() + ".xmp"}
    matches = [entry for entry in entries if entry.name.casefold() in names]
    if not matches:
        return None
    sidecar = matches[0]
    if len(matches) != 1 or (
        sidecar.name.casefold() == path.stem.casefold() + ".xmp"
        and any(entry != path and entry != sidecar and entry.stem.casefold() == path.stem.casefold()
                for entry in entries)
    ):
        raise MoveError(f"Неоднозначная связь XMP для {path}")
    return checked_path(sidecar)


def reserve_path(directory, filename, reserved, has_sidecar):
    path = directory / filename
    name = path.name.casefold()
    full_sidecar = name + ".xmp"
    stem_sidecar = path.stem.casefold() + ".xmp"
    if {name, full_sidecar, stem_sidecar} & reserved:
        raise MoveError(f"Имя назначения занято: {path}")
    reserved.add(name)
    if has_sidecar:
        reserved.add(full_sidecar)
    return path


def make_plan(api, album_name, target_name, target_dir, user):
    _, custom = archive_roots()
    directory = checked_path(custom / Path(target_dir).expanduser())
    if not directory.is_relative_to(custom) or directory == custom:
        raise MoveError(f"Укажите подкаталог внутри {custom}")
    existing_parent = directory
    while not existing_parent.exists():
        existing_parent = existing_parent.parent
    if not existing_parent.is_dir() or not os.access(existing_parent, os.W_OK | os.X_OK):
        raise MoveError(f"Каталог назначения недоступен для записи: {existing_parent}")

    albums = api.request("albums")
    source_id = get_album_by_name(albums, album_name)
    target_id = get_album_by_name(albums, target_name) if target_name is not None else None
    if source_id == target_id:
        raise MoveError("Исходный и целевой альбомы совпадают")
    source = read_album(api, source_id, user)
    target = read_album(api, target_id, user) if target_id else None
    members = album_assets(api, source_id)
    if not members:
        raise MoveError("Исходный альбом пуст")
    source["members"] = list(members)
    library_id = library_for(api, directory, user)

    assets = {}
    pending = list(members)
    parents = {}
    reserved = {path.name.casefold() for path in directory.iterdir()} if directory.exists() else set()
    seen_sources = set()
    directory_entries = {}
    for asset_id in pending:
        asset = members.get(asset_id)
        if asset is None:
            asset = api.request(f"assets/{asset_id}")
        video_id = asset.get("livePhotoVideoId")
        if video_id:
            if video_id in parents or video_id in members or asset_id in parents or video_id == asset_id:
                raise MoveError(f"Неоднозначная связь Live/Motion Photo: {asset_id}")
            parents[video_id] = asset_id
            pending.append(video_id)

        path = source_path(asset["originalPath"])
        filename = asset.get("originalFileName")
        if not filename or filename in {".", ".."} or any(char in filename for char in "/\\\0"):
            filename = path.name
        sidecar = sidecar_for(path, directory_entries)
        dest = reserve_path(directory, filename, reserved, bool(sidecar))
        files = [(path, dest)]
        if sidecar:
            files.insert(0, (sidecar, Path(str(dest) + ".xmp")))
        entries = []
        for original, copy in files:
            if original in seen_sources:
                raise MoveError(f"Несколько исходных ассетов используют файл {original}")
            seen_sources.add(original)
            entries.append({
                "source": str(original), "destination": str(copy), "size": file_size(original),
            })
        assets[asset_id] = {"files": entries, "copy_path": external_path(dest)}
        if path.is_relative_to(custom):
            if asset.get("ownerId") != user:
                raise MoveError(f"Требуется ключ владельца внешнего оригинала: {path}")
            if not os.access(path.parent, os.W_OK | os.X_OK):
                raise MoveError(f"Исходный каталог недоступен для записи: {path.parent}")
            assets[asset_id]["source_library"] = asset.get("libraryId") or library_for(api, path, user)

    return {
        "server": api.url, "user": user, "operation": uuid.uuid4().hex,
        "directory": str(directory), "library": library_id, "source": source, "target": target,
        "assets": assets, "video_parents": parents,
    }


def mounted_filesystems():
    with open("/proc/self/mountinfo", encoding="utf-8") as stream:
        for line in stream:
            left, right = line.split(" - ", 1)
            mount = Path(left.split()[4].replace(r"\040", " ").replace(r"\134", "\\"))
            yield mount, right.split()[0]


def local_journal(path):
    path = checked_path(path.expanduser().absolute())
    if not path.parent.is_dir():
        raise MoveError(f"Создайте локальный каталог журнала: {path.parent}")
    mounts = [(len(mount.parts), fs_type) for mount, fs_type in mounted_filesystems()
              if path.parent.is_relative_to(mount)]
    local_types = {
        "bcachefs", "btrfs", "ext2", "ext3", "ext4", "f2fs", "overlay", "ramfs",
        "tmpfs", "xfs", "zfs",
    }
    if path.is_relative_to(ARCHIVE_ROOT) or not mounts or max(mounts, key=lambda mount: mount[0])[1] not in local_types:
        raise MoveError("Журнал SQLite должен находиться на локальной файловой системе")
    return path


@contextmanager
def host_lock():
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(LOCK_PATH, flags)
    except FileNotFoundError:
        try:
            fd = os.open(LOCK_PATH, flags | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            fd = os.open(LOCK_PATH, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise MoveError(f"Недопустимый файл блокировки: {LOCK_PATH}")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MoveError("На хосте уже выполняется перенос альбома") from None
        yield
    finally:
        os.close(fd)


class Journal:
    @classmethod
    @contextmanager
    def open(cls, path, plan):
        if plan is not None:
            # Публикуем готовую БД, чтобы сбой при создании не оставил пустой журнал.
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".immich-journal-") as temp:
                with closing(sqlite3.connect(temp.name)) as db, db:
                    db.execute("PRAGMA synchronous=FULL")
                    db.execute("BEGIN")
                    db.execute("CREATE TABLE plan (version INTEGER, data TEXT)")
                    db.execute("CREATE TABLE steps (name TEXT PRIMARY KEY, done INTEGER, data TEXT)")
                    db.execute("INSERT INTO plan VALUES (?, ?)", (JOURNAL_VERSION, json.dumps(plan)))
                os.link(temp.name, path)
                sync_directory(path.parent)
        elif file_info(path) is None:
            raise MoveError(f"Журнал не найден: {path}")
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db:
            db.execute("PRAGMA synchronous=FULL")
            row = db.execute("SELECT version, data FROM plan").fetchone()
            if row is None or row[0] != JOURNAL_VERSION:
                raise MoveError("Неподдерживаемая версия журнала")
            yield cls(db, json.loads(row[1]))

    def __init__(self, db, plan):
        self.db = db
        self.plan = plan
        self.steps = {
            name: (bool(done), json.loads(data))
            for name, done, data in db.execute("SELECT name, done, data FROM steps")
        }

    def started(self, name):
        return name in self.steps

    def done(self, name):
        return name in self.steps and self.steps[name][0]

    def data(self, name):
        return self.steps[name][1]

    def write(self, name, done, data):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO steps VALUES (?, ?, ?)", (name, int(done), json.dumps(data))
            )
        self.steps[name] = (done, data)

    def start(self, name, data=None):
        if not self.started(name):
            self.write(name, False, data)
            LOG.info("Начат этап %s", name)

    def finish(self, name, data=None):
        self.write(name, True, data)
        LOG.info("Проверен этап %s", name)


def sync_directory(path):
    fd = os.open(checked_path(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish_file(journal, stage, index, file):
    source, dest = Path(file["source"]), Path(file["destination"])
    temp = stage / str(index)
    copy_step = f"copy:{index}"
    publish_step = f"publish:{index}"
    expected = planned_size(file)
    if not journal.done(publish_step):
        copy_done = journal.done(copy_step)
        if not copy_done:
            verify_file(source, expected)
            if file_info(dest) is not None:
                raise MoveError(f"Имя назначения занято: {dest}")
            journal.start(copy_step, str(temp))
            if file_info(temp) is not None:
                temp.unlink()  # Остаток незавершённой записи внутри каталога операции.
            with source.open("rb") as incoming, temp.open("xb") as outgoing:
                shutil.copyfileobj(incoming, outgoing)
                shutil.copystat(source, temp)
                outgoing.flush()
                os.fsync(outgoing.fileno())
            verify_file(source, expected)
            verify_file(temp, expected)
            sync_directory(stage)
            journal.finish(copy_step)
        if file_info(dest) is None:
            if copy_done:
                verify_file(temp, expected)
            journal.start(publish_step, str(dest))
            os.link(temp, dest, follow_symlinks=False)
        elif (not journal.started(publish_step) or file_info(temp) is None
              or not temp.samefile(dest)):
            raise MoveError(f"Нельзя подтвердить публикацию файла: {dest}")
        verify_file(dest, expected)
        sync_directory(dest.parent)
        journal.finish(publish_step)
    else:
        verify_file(dest, expected)


def copy_files(journal):
    directory = checked_path(Path(journal.plan["directory"]))
    stage = directory / (".immich-move-" + journal.plan["operation"])
    entries = [
        file for asset in journal.plan["assets"].values()
        for file in asset["files"] if file["destination"] is not None
    ]
    if journal.done("files"):
        return
    journal.start("files", str(stage))
    directory.mkdir(parents=True, exist_ok=True)
    if not journal.started("cleanup"):
        checked_path(stage).mkdir(mode=0o700, exist_ok=True)
        for index, file in enumerate(entries):
            publish_file(journal, stage, index, file)
        journal.start("cleanup")
    if checked_path(stage).exists():
        for index in range(len(entries)):
            temp = stage / str(index)
            if file_info(temp) is not None:
                temp.unlink()
        stage.rmdir()
    sync_directory(directory)
    journal.finish("files")


def batches(ids):
    ids = list(ids)
    for start in range(0, len(ids), BATCH_SIZE):
        yield ids[start:start + BATCH_SIZE]


class Move:
    def __init__(self, api, journal):
        self.api = api
        self.journal = journal
        self.plan = journal.plan
        self.source = self.plan["source"]
        self.target = self.plan["target"] or self.source
        self.merge = self.plan["target"] is not None
        self.assets = self.plan["assets"]
        self.parents = self.plan["video_parents"]
        self.directory = Path(self.plan["directory"])
        self.delete_batches = list(batches(asset_id for asset_id in self.assets if asset_id not in self.parents))

    def verify_copy_files(self, ids, mapping):
        names = set(os.listdir(checked_path(self.directory)))
        for asset_id in ids:
            for file in self.assets[asset_id]["files"]:
                dest = file["destination"]
                if dest is None:
                    # Старый план мог полагаться на извлечение видео из фото в Immich.
                    copy = mapping.get(asset_id)
                    video = self.api.optional("assets", copy["id"]) if copy else None
                    if video is None:
                        raise MoveError(f"Недоступна копия ролика из старого плана: {file['source']}")
                    path = source_path(video["originalPath"])
                else:
                    path = Path(dest)
                    if path.name not in names:
                        raise MoveError(f"Файл недоступен: {path}")
                verify_file(path, planned_size(file))

    def find_indexed(self):
        expected = {entry["copy_path"]: asset_id for asset_id, entry in self.assets.items() if entry["copy_path"]}
        found = {}
        prefix = external_path(self.directory) + "/"
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        filters = {"originalPath": escaped, "libraryId": self.plan["library"]}
        for visibility in ("timeline", "archive", "hidden"):
            for asset in self.api.search({**filters, "visibility": visibility}):
                old_id = expected.get(asset.get("originalPath"))
                if old_id is not None:
                    found.setdefault(old_id, asset)
        if found.keys() == set(expected.values()):
            return found
        return None

    def index(self):
        if self.journal.done("index"):
            return self.journal.data("index")

        def indexed_with_motion():
            copies = self.find_indexed()
            if copies is None:
                return None
            for video_id, parent_id in self.parents.items():
                photo = copies[parent_id]
                linked_id = photo.get("livePhotoVideoId")
                if video_id not in copies:
                    if not linked_id:
                        return None
                    video = self.api.optional("assets", linked_id)
                    if video is None:
                        return None
                    copies[video_id] = video
                elif linked_id is None:
                    video = copies[video_id]
                    step = f"link:{parent_id}"
                    self.journal.start(step, [photo["id"], video["id"]])
                    self.api.request(f"assets/{photo['id']}", "PUT", {"livePhotoVideoId": video["id"]})
                    self.journal.finish(step, [photo["id"], video["id"]])
            return copies

        library_id = self.plan["library"]
        copies = indexed_with_motion() if self.journal.started("scan") else None
        if copies is None:
            self.journal.start("scan", library_id)
            self.api.request(f"libraries/{library_id}/scan", "POST")
            copies = self.api.wait("индексация копий", indexed_with_motion)
        self.journal.finish("scan", library_id)
        mapping = {old_id: {"id": asset["id"]} for old_id, asset in copies.items()}
        self.journal.finish("index", mapping)
        return mapping

    def add_to_album(self, mapping):
        for index, batch in enumerate(batches(self.source["members"])):
            step = f"add:{index}"
            if self.journal.done(step):
                continue
            ids = [mapping[asset_id]["id"] for asset_id in batch]
            missing = ids
            if self.journal.started(step):
                current = album_assets(self.api, self.target["id"])
                missing = [asset_id for asset_id in ids if asset_id not in current]
            self.journal.start(step, ids)
            if missing:
                self.api.request(f"albums/{self.target['id']}/assets", "PUT", {"ids": missing})
            self.journal.finish(step, ids)

    def update_cover(self, mapping):
        original = self.source["cover"]
        if self.merge or original not in mapping or self.journal.done("cover"):
            return
        expected = mapping[original]["id"]
        self.journal.start("cover", expected)
        self.api.request(f"albums/{self.source['id']}", "PATCH", {"albumThumbnailAssetId": expected})
        self.journal.finish("cover", expected)

    def delete_originals(self, mapping):
        for index, batch in enumerate(self.delete_batches):
            step = f"delete:{index}"
            if self.journal.done(step):
                continue
            group = batch + [video for video, parent in self.parents.items() if parent in batch]
            external = {asset_id for asset_id in group if self.assets[asset_id].get("source_library")}
            self.verify_copy_files(group, mapping)
            resumed = self.journal.started(step)
            for asset_id in group:
                for file in self.assets[asset_id]["files"]:
                    path = Path(file["source"])
                    if not resumed or file_info(path) is not None:
                        verify_file(path, planned_size(file))

            remaining = [
                asset_id for asset_id in group if asset_id not in external
                and (asset_id not in self.parents or self.parents[asset_id] in external)
            ]
            if resumed:
                remaining = [asset_id for asset_id in remaining if self.api.optional("assets", asset_id) is not None]
                remaining.extend(
                    video for video in group if video in self.parents
                    and video not in external and self.parents[video] not in external
                    and self.parents[video] not in remaining
                    and self.api.optional("assets", video) is not None
                )
            if remaining or external:
                check_folder_album_creator_stopped()
            self.journal.start(step, group)
            source_directories = set()
            for asset_id in group:
                if asset_id in external:
                    for file in self.assets[asset_id]["files"]:
                        path = checked_path(Path(file["source"]))
                        path.unlink(missing_ok=True)
                        source_directories.add(path.parent)
            for directory in sorted(source_directories):
                if directory.is_dir():
                    sync_directory(directory)
            if remaining:
                self.api.request("assets", "DELETE", {"ids": remaining, "force": True})

            def originals_gone():
                return all(
                    file_info(Path(file["source"])) is None
                    for asset_id in group for file in self.assets[asset_id]["files"]
                )

            self.api.wait(f"исчезновение файлов оригиналов партии {index + 1}", originals_gone)
            external_members = [asset_id for asset_id in batch if asset_id in external]
            if external_members:
                album_id = self.source["id"]
                result = self.api.request(f"albums/{album_id}/assets", "DELETE", {"ids": external_members})
                failed = {item["id"] for item in result if not item["success"]}
                if failed and failed.intersection(album_assets(self.api, album_id)):
                    raise MoveError("Не удалось убрать внешние оригиналы из исходного альбома")
            self.journal.finish(step, group)

    def rescan_source_libraries(self):
        libraries = {asset["source_library"] for asset in self.assets.values() if "source_library" in asset}
        for library_id in sorted(libraries):
            step = f"rescan-source:{library_id}"
            if not self.journal.done(step):
                self.journal.start(step, library_id)
                self.api.request(f"libraries/{library_id}/scan", "POST")
                self.journal.finish(step, library_id)

    def remove_empty_album(self):
        if self.journal.done("remove-album"):
            return
        album_id = self.source["id"]
        source = self.api.optional("albums", album_id)
        if source is not None:
            if source["assetCount"]:
                LOG.warning("Исходный альбом содержит другие ассеты и сохранён")
                return
            check_folder_album_creator_stopped()
            self.journal.start("remove-album", album_id)
            self.api.request(f"albums/{album_id}", "DELETE")
        self.journal.finish("remove-album", album_id)

    def run(self):
        journal = self.journal
        check_folder_album_creator_stopped()
        archive_roots()
        copy_files(journal)

        try:
            mapping = self.index()
        except WaitTimeout as error:
            mapping = {}
            LOG.warning("%s. Копии можно проиндексировать позже и восстановить альбом.", error)

        self.verify_copy_files(self.assets, mapping)
        if not journal.done("index"):
            journal.finish("index", mapping)
        if not journal.done("confirmed"):
            show_plan(self.plan)
            if not confirm(self.api.timeout):
                raise MoveError("Удаление отложено. Подтверждение «ДА» не получено")
            journal.finish("confirmed", "ДА")

        if mapping:
            check_folder_album_creator_stopped()
            self.add_to_album(mapping)
            self.update_cover(mapping)
        self.delete_originals(mapping)
        self.rescan_source_libraries()
        if self.merge:
            self.remove_empty_album()
        journal.finish("complete", {"album": self.target["id"], "copied_assets": len(mapping)})


def show_plan(plan, *, details=False):
    source = plan["source"]
    target = plan["target"] or source
    count = sum(len(entry["files"]) for entry in plan["assets"].values())
    LOG.info("Исходный альбом %r (%s)", source["name"], source["id"])
    LOG.info("Целевой альбом %r (%s)", target["name"], target["id"])
    LOG.info("Каталог назначения %s", plan["directory"])
    LOG.info("Исходных файлов к удалению после копирования: %d", count)
    if details:
        for entry in plan["assets"].values():
            for file in entry["files"]:
                LOG.info("%s → %s", file["source"], file["destination"] or "извлечение Immich")


def confirm(timeout):
    print("Для удаления оригиналов введите ДА и нажмите Enter.", flush=True)
    deadline = time.monotonic() + timeout
    fd = sys.stdin.fileno()
    line = bytearray()
    while len(line) <= 16:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            return False
        chunk = os.read(fd, 16)
        if not chunk:
            return False
        line.extend(chunk)
        if b"\n" in line:
            return line.split(b"\n", 1)[0] == "ДА".encode()
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("album", nargs="?", help="Точное имя исходного альбома")
    parser.add_argument("--target-album", help="Точное имя существующего целевого альбома")
    parser.add_argument("--target-dir", help="Каталог внутри /mnt/nas/archive/custom")
    journal_flags = parser.add_mutually_exclusive_group()
    journal_flags.add_argument("--journal", type=Path, help="Путь нового журнала SQLite (по умолчанию в /var/tmp)")
    journal_flags.add_argument("--resume", type=Path, help="Путь журнала прерванной операции")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Показать план переноса (по умолчанию)")
    mode.add_argument("--apply", action="store_true", help="Выполнить перенос")
    parser.add_argument("--url", help="URL Immich (иначе IMMICH_URL или http://127.0.0.1:2283)")
    parser.add_argument("--timeout", type=int, default=900, help="Лимит ожидания этапа в секундах")
    args = parser.parse_args()
    if args.resume:
        if args.album is not None or args.target_album is not None or args.target_dir is not None:
            parser.error("--resume использует сохранённый план")
        if not args.apply:
            parser.error("--resume требует --apply")
    else:
        if args.album is None or not args.target_dir:
            parser.error("укажите исходный альбом и --target-dir")
    if args.timeout <= 0:
        parser.error("--timeout должен быть положительным")
    key = os.environ.get("IMMICH_API_KEY")
    if not key:
        parser.error("задайте IMMICH_API_KEY")

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    path = None
    try:
        url = args.url or os.environ.get("IMMICH_URL")
        if not args.apply:
            api = Immich(normalize_url(url or DEFAULT_URL), key, args.timeout)
            user = api.request("users/me")["id"]
            plan = make_plan(api, args.album, args.target_album, args.target_dir, user)
            show_plan(plan, details=True)
            return 0

        path = local_journal(args.resume or args.journal or Path(f"/var/tmp/immich-move-{uuid.uuid4().hex}.sqlite3"))
        with host_lock():
            if not args.resume:
                check_folder_album_creator_stopped()
            log_path = checked_path(path.with_name(path.name + ".log"))
            if file_info(log_path) is None:
                fd = os.open(log_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                os.close(fd)
            if file_info(log_path).st_nlink != 1:
                raise MoveError(f"Файл лога имеет несколько жёстких ссылок: {log_path}")
            handler = logging.FileHandler(log_path, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
            LOG.addHandler(handler)
            LOG.info("Журнал %s", path)
            plan = None
            if not args.resume:
                if file_info(path) is not None:
                    raise MoveError(f"Журнал уже существует: {path}")
                api = Immich(normalize_url(url or DEFAULT_URL), key, args.timeout)
                user = api.request("users/me")["id"]
                plan = make_plan(api, args.album, args.target_album, args.target_dir, user)
            with Journal.open(path, plan) as journal:
                saved = journal.plan
                if url and normalize_url(url) != saved["server"]:
                    raise MoveError("URL Immich отличается от сохранённого в журнале")
                api = Immich(saved["server"], key, args.timeout)
                if api.request("users/me")["id"] != saved["user"]:
                    raise MoveError("Ключ принадлежит другому пользователю Immich")
                if not journal.done("complete"):
                    show_plan(saved, details=True)
                    Move(api, journal).run()
                result = journal.data("complete")
                LOG.info("Перенос завершён. Альбом %s, проиндексировано ассетов: %d",
                         result["album"], result["copied_assets"])
        return 0
    except (MoveError, OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        # Не выводим тело HTTP-ответа и не записываем ключ в журнал.
        LOG.error("%s", str(error).replace(key, "[ключ скрыт]"))
    except KeyboardInterrupt:
        LOG.warning("Перенос прерван")
    if path is not None and path.is_file():
        LOG.info("Продолжение: python3 %s --apply --resume %s",
                 shlex.quote(str(Path(__file__).resolve())), shlex.quote(str(path)))
    return 1


if __name__ == "__main__":
    sys.exit(main())
