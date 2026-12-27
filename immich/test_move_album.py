"""Проверки переноса на временном архиве с управляемыми сбоями API."""
from copy import deepcopy
from io import StringIO
import os
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

import move_album as mover


class DockerGuardTest(unittest.TestCase):
    def test_detects_creator_by_container_name_or_image_repository(self):
        examples = (
            ("immich_folder_album_creator", "local/custom-image:latest"),
            ("stack-immich-folder-album-creator-1", "local/custom-image:latest"),
            ("weekly-job", "salvoxia/immich-folder-album-creator:v1"),
            ("weekly-job", "registry.example:5000/mirror/immich-folder-album-creator@sha256:0123"),
        )
        for name, image in examples:
            with self.subTest(name=name, image=image):
                result = CompletedProcess([], 0, stdout=f"{name}\t{image}\n", stderr="")
                with patch.object(mover.subprocess, "run", return_value=result):
                    with self.assertRaisesRegex(mover.MoveError, f"Остановите.*{name}"):
                        mover.check_folder_album_creator_stopped()

    def test_unrelated_containers_pass_and_stopped_containers_are_not_listed(self):
        result = CompletedProcess([], 0, stdout="immich_server\timmich-app/immich-server:release\n", stderr="")
        with patch.object(mover.subprocess, "run", return_value=result) as docker:
            mover.check_folder_album_creator_stopped()
        self.assertEqual(docker.call_args.args[0], ["docker", "ps", "--format", "{{.Names}}\t{{.Image}}"])

    def test_docker_failure_blocks_transfer(self):
        result = CompletedProcess([], 1, stdout="", stderr="permission denied")
        with patch.object(mover.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(mover.MoveError, "Docker: permission denied"):
                mover.check_folder_album_creator_stopped()


class FakeImmich(mover.Immich):
    def __init__(self, root):
        super().__init__("http://fixture/api", "fixture-key", 0.02)
        self.root = root
        self.assets = {}
        self.albums = {}
        self.fail_after = None
        self.indexing = True
        self.partial_delete = False
        self.mutations = []
        self.embedded = {}

    def add_asset(self, asset_id, path, data, *, filename=None, owner="user", kind="IMAGE",
                  live=None, visibility="timeline"):
        file = self.disk(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        self.assets[asset_id] = {
            "id": asset_id, "originalPath": path, "originalFileName": filename or file.name,
            "ownerId": owner, "libraryId": "library" if path.startswith("/external/") else None,
            "type": kind, "livePhotoVideoId": live, "visibility": visibility,
            "exifInfo": {"fileSizeInByte": len(data)},
        }

    def disk(self, path):
        if path.startswith("/external/"):
            return self.root / "custom" / path.removeprefix("/external/")
        return self.root / "immich" / path.removeprefix("/data/")

    def add_album(self, album_id, name, members, cover=None, owner="user"):
        self.albums[album_id] = {
            "id": album_id, "albumName": name, "albumUsers": [{"role": "owner", "user": {"id": owner}}],
            "albumThumbnailAssetId": cover, "members": list(members),
        }

    def optional(self, resource, object_id):
        return deepcopy(self._optional(resource, object_id))

    def _optional(self, resource, object_id):
        if resource == "assets":
            return self.assets.get(object_id)
        album = self.albums.get(object_id)
        if album is not None:
            return dict(album, assetCount=len(album["members"]))

    def search(self, filters):
        if "albumIds" in filters:
            album_id, = filters["albumIds"]
            for asset_id in self.albums[album_id]["members"]:
                yield self.optional("assets", asset_id)
        else:
            for asset in list(self.assets.values()):
                if filters.get("visibility") != asset["visibility"]:
                    continue
                if filters.get("isMotion") and not asset["livePhotoVideoId"]:
                    continue
                prefix = filters.get("originalPath")
                if prefix and not asset["originalPath"].startswith(prefix):
                    continue
                yield deepcopy(asset)

    def request(self, endpoint, method="GET", payload=None):
        if method == "GET":
            if endpoint == "users/me":
                return {"id": "user"}
            if endpoint == "libraries":
                return [{"id": "library", "ownerId": "user", "importPaths": ["/external"]}]
            if endpoint == "albums":
                return deepcopy(list(self.albums.values()))
            if endpoint.startswith("albums?assetId="):
                asset_id = endpoint.split("=")[1]
                return [album for album in self.albums.values() if asset_id in album["members"]]
            resource, object_id = endpoint.split("/")
            return self.optional(resource, object_id)

        self.mutations.append((method, endpoint, payload))
        if endpoint == "libraries/library/scan":
            if self.indexing:
                self.scan()
        elif endpoint.startswith("albums/") and endpoint.endswith("/assets"):
            album_id = endpoint.split("/")[1]
            members = self.albums[album_id]["members"]
            if method == "DELETE":
                result = []
                for asset_id in payload["ids"]:
                    present = asset_id in members
                    if present:
                        members.remove(asset_id)
                    result.append({"id": asset_id, "success": present})
            else:
                members.extend(asset_id for asset_id in payload["ids"] if asset_id not in members)
        elif method == "PATCH":
            self.albums[endpoint.split("/")[1]].update(payload)
        elif endpoint.startswith("assets/") and method == "PUT":
            self.assets[endpoint.split("/")[1]].update(payload)
            self.assets[payload["livePhotoVideoId"]]["visibility"] = "hidden"
        elif endpoint == "assets" and method == "DELETE":
            assert payload["force"] is True
            ids = payload["ids"]
            if self.partial_delete:
                ids = ids[:1]
                self.partial_delete = False
            for asset_id in ids:
                self.delete_asset(asset_id)
        elif endpoint.startswith("albums/") and method == "DELETE":
            removed = self.albums.pop(endpoint.split("/")[1])
            assert not removed["members"]
        else:
            raise AssertionError((method, endpoint))

        if self.fail_after == (method, endpoint):
            self.fail_after = None
            raise mover.MoveError("потерян ответ после выполнения запроса")
        if method == "DELETE" and endpoint.endswith("/assets"):
            return result

    def scan(self):
        for file in sorted((self.root / "custom" / "destination").iterdir()):
            if file.suffix == ".xmp" or not file.is_file():
                continue
            path = "/external/destination/" + file.name
            asset_id = "copy:" + file.name
            if asset_id not in self.assets:
                kind = "VIDEO" if file.suffix == ".mov" else "IMAGE"
                live = None
                if file.name in self.embedded:
                    live = "extracted"
                    self.add_asset(live, f"/data/encoded-video/{live}-MP.mp4",
                                   self.embedded[file.name], kind="VIDEO", visibility="hidden")
                    self.assets[live]["libraryId"] = "library"
                self.add_asset(asset_id, path, file.read_bytes(), kind=kind, live=live)

    def delete_asset(self, asset_id):
        asset = self.assets.pop(asset_id)
        path = self.disk(asset["originalPath"])
        assert path.is_relative_to(self.root / "immich")
        path.unlink()
        Path(str(path) + ".xmp").unlink(missing_ok=True)
        for album in self.albums.values():
            if asset_id in album["members"]:
                album["members"].remove(asset_id)
        if asset["livePhotoVideoId"]:
            self.delete_asset(asset["livePhotoVideoId"])


class MoveTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "archive"
        self.path = Path(temp.name) / "move.sqlite3"
        self.dest = self.root / "custom" / "destination"
        self.dest.mkdir(parents=True)
        self.api = FakeImmich(self.root)
        self.api.add_asset("one", "/data/library/one.jpg", b"one", filename="photo.jpg")
        self.api.add_asset("two", "/data/library/two.jpg", b"two", filename="second.jpg")
        self.api.add_album("source", "С телефона", ["one", "two"], "one")
        self.api.add_asset("existing", "/external/previous.jpg", b"existing")
        self.api.add_album("target", "Семейный архив", ["existing"], "existing")
        for context in (
            patch.object(mover, "ARCHIVE_ROOT", self.root),
            patch.object(mover, "POLL_INTERVAL", 0.001),
        ):
            context.start()
            self.addCleanup(context.stop)
        docker = patch.object(mover.subprocess, "run", return_value=CompletedProcess([], 0, stdout="", stderr=""))
        self.docker = docker.start()
        self.addCleanup(docker.stop)

    def new(self, *, merge=False):
        target = "Семейный архив" if merge else None
        return mover.make_plan(self.api, "С телефона", target, "destination", "user")

    def run_move(self, plan=None, confirm=True):
        with patch.object(mover, "confirm", side_effect=confirm if callable(confirm) else None,
                          return_value=confirm), mover.Journal.open(self.path, plan) as journal:
            if not journal.done("complete"):
                mover.Move(self.api, journal).run()
            return journal.data("complete")

    def deletes(self):
        return [payload["ids"] for method, endpoint, payload in self.api.mutations
                if (method, endpoint) == ("DELETE", "assets")]

    def test_move_preserves_album_id_name_cover_and_filenames(self):
        result = self.run_move(self.new())
        self.assertEqual(result["album"], "source")
        album = self.api.albums["source"]
        self.assertEqual(album["albumName"], "С телефона")
        self.assertEqual(set(album["members"]), {"copy:photo.jpg", "copy:second.jpg"})
        self.assertEqual(album["albumThumbnailAssetId"], "copy:photo.jpg")
        self.assertEqual((self.dest / "photo.jpg").read_bytes(), b"one")
        self.assertEqual((self.dest / "second.jpg").read_bytes(), b"two")
        mutations = self.api.mutations[:]
        self.assertEqual(self.run_move(), result)
        self.assertEqual(mutations, self.api.mutations)

    def test_filename_collision_stops_without_renaming(self):
        path = self.dest / "photo.jpg"
        path.write_bytes(b"existing destination")
        with self.assertRaisesRegex(mover.MoveError, "Имя назначения занято"):
            self.new()
        self.assertEqual(list(self.dest.iterdir()), [path])
        self.assertEqual(self.api.mutations, [])

    def test_move_within_external_library_copies_xmp_and_rescans(self):
        self.api.add_asset("archived", "/external/previous/photo.jpg", b"archived")
        self.api.add_album("source", "С телефона", ["archived"], "archived")
        xmp = self.api.disk("/external/previous/photo.jpg.xmp")
        xmp.write_bytes(b"xmp")
        plan = self.new()
        self.assertTrue(xmp.exists())
        self.assertEqual(self.api.mutations, [])

        self.run_move(plan)

        self.assertEqual((self.dest / "photo.jpg").read_bytes(), b"archived")
        self.assertEqual((self.dest / "photo.jpg.xmp").read_bytes(), b"xmp")
        self.assertFalse(self.api.disk("/external/previous/photo.jpg").exists())
        self.assertFalse(xmp.exists())
        self.assertEqual(self.api.albums["source"]["members"], ["copy:photo.jpg"])
        self.assertEqual(self.api.albums["source"]["albumThumbnailAssetId"], "copy:photo.jpg")
        self.assertEqual(self.deletes(), [])
        self.assertEqual(self.api.mutations[-1], ("POST", "libraries/library/scan", None))

    def test_resume_external_move_after_lost_album_update_response(self):
        self.api.add_asset("archived", "/external/previous/old.jpg", b"archived")
        self.api.albums["source"]["members"].append("archived")
        self.api.fail_after = ("DELETE", "albums/source/assets")
        with self.assertRaisesRegex(mover.MoveError, "потерян ответ"):
            self.run_move(self.new(merge=True))
        self.assertFalse(self.api.disk("/external/previous/old.jpg").exists())
        self.assertEqual(self.run_move()["album"], "target")
        self.assertNotIn("source", self.api.albums)
        self.assertIn("copy:old.jpg", self.api.albums["target"]["members"])
        self.assertEqual(self.deletes(), [["one", "two"]])

    def test_merge_and_recover_lost_album_removal_response(self):
        self.api.fail_after = ("DELETE", "albums/source")
        with self.assertRaisesRegex(mover.MoveError, "потерян ответ"):
            self.run_move(self.new(merge=True))
        self.assertEqual(self.run_move(confirm=False)["album"], "target")
        self.assertNotIn("source", self.api.albums)
        self.assertEqual(set(self.api.albums["target"]["members"]), {"existing", "copy:photo.jpg", "copy:second.jpg"})
        self.assertEqual(self.api.albums["target"]["albumThumbnailAssetId"], "existing")

    def test_copy_with_same_name_and_size_passes_without_reading_content(self):
        with self.assertRaisesRegex(mover.MoveError, "Подтверждение"):
            self.run_move(self.new(), confirm=False)
        path = self.dest / "photo.jpg"
        path.write_bytes(b"ONE")
        with patch.object(Path, "open", side_effect=AssertionError("файл открыт для проверки")):
            self.run_move()
        self.assertEqual(path.read_bytes(), b"ONE")

    def test_copy_with_wrong_size_or_name_blocks_deletion(self):
        with self.assertRaisesRegex(mover.MoveError, "Подтверждение"):
            self.run_move(self.new(), confirm=False)
        path = self.dest / "photo.jpg"
        path.write_bytes(b"wrong size")
        with self.assertRaisesRegex(mover.MoveError, "Размер файла"):
            self.run_move()
        path.write_bytes(b"one")
        path.rename(self.dest / "renamed.jpg")
        with self.assertRaisesRegex(mover.MoveError, "Файл недоступен"):
            self.run_move()
        self.assertEqual(self.deletes(), [])

    def test_original_membership_and_copy_metadata_do_not_block_deletion(self):
        scan = self.api.scan

        def scan_with_different_metadata():
            scan()
            self.api.assets["copy:photo.jpg"].update(
                ownerId="someone else", type="VIDEO", exifInfo={"fileSizeInByte": 0}
            )

        self.api.add_album("other", "Общий альбом", ["one"], owner="someone else")
        with patch.object(self.api, "scan", side_effect=scan_with_different_metadata):
            self.run_move(self.new())
        self.assertEqual(self.deletes(), [["one", "two"]])

    def test_index_timeout_does_not_block_completed_file_copy(self):
        self.api.indexing = False
        result = self.run_move(self.new())
        self.assertEqual(result["copied_assets"], 0)
        self.assertEqual(self.deletes(), [["one", "two"]])
        self.assertEqual((self.dest / "photo.jpg").read_bytes(), b"one")

    def test_resume_after_partial_staging_copy(self):
        def partial(_, outgoing):
            outgoing.write(b"x")
            raise OSError("сбой записи")

        with patch.object(mover.shutil, "copyfileobj", side_effect=partial):
            with self.assertRaisesRegex(OSError, "сбой записи"):
                self.run_move(self.new())
        self.assertEqual(self.deletes(), [])
        self.run_move()
        self.assertEqual((self.dest / "photo.jpg").read_bytes(), b"one")

    def test_resume_after_publication_before_journal_commit(self):
        link = mover.os.link

        def publish_then_fail(*args, **kwargs):
            link(*args, **kwargs)
            if Path(args[1]).parent == self.dest:
                raise OSError("сбой после публикации")

        with patch.object(mover.os, "link", side_effect=publish_then_fail):
            with self.assertRaisesRegex(OSError, "сбой после публикации"):
                self.run_move(self.new())
        saved_inode = (self.dest / "photo.jpg").stat().st_ino
        self.run_move()
        self.assertEqual((self.dest / "photo.jpg").stat().st_ino, saved_inode)
        self.assertEqual(len(list(self.dest.iterdir())), 2)

    def test_resume_after_lost_add_response(self):
        self.api.fail_after = ("PUT", "albums/source/assets")
        with self.assertRaisesRegex(mover.MoveError, "потерян ответ"):
            self.run_move(self.new())
        self.assertEqual(self.deletes(), [])
        self.run_move(confirm=False)
        adds = [operation for operation in self.api.mutations if operation[:2] == ("PUT", "albums/source/assets")]
        self.assertEqual(len(adds), 1)

    def test_resume_after_partial_delete_and_lost_response(self):
        self.api.partial_delete = True
        self.api.fail_after = ("DELETE", "assets")
        with self.assertRaisesRegex(mover.MoveError, "потерян ответ"):
            self.run_move(self.new())
        self.assertFalse(self.api.disk("/data/library/one.jpg").exists())
        self.assertTrue(self.api.disk("/data/library/two.jpg").exists())
        self.run_move(confirm=False)
        self.assertEqual(self.deletes(), [["one", "two"], ["two"]])

    def test_xmp_separate_live_video_and_embedded_motion(self):
        self.api.add_asset("live", "/data/library/live.mov", b"video", kind="VIDEO", visibility="hidden")
        self.api.assets["one"]["livePhotoVideoId"] = "live"
        self.api.add_asset("motion", "/data/encoded-video/motion-MP.mp4", b"motion",
                           kind="VIDEO", visibility="hidden")
        self.api.assets["two"]["livePhotoVideoId"] = "motion"
        self.api.embedded["second.jpg"] = b"motion"
        self.api.disk("/data/library/one.jpg.xmp").write_bytes(b"xmp")
        self.run_move(self.new())
        self.assertEqual((self.dest / "photo.jpg.xmp").read_bytes(), b"xmp")
        self.assertEqual(self.api.assets["copy:photo.jpg"]["livePhotoVideoId"], "copy:live.mov")
        self.assertEqual(self.api.assets["copy:second.jpg"]["livePhotoVideoId"], "extracted")
        self.assertEqual((self.dest / "motion-MP.mp4").read_bytes(), b"motion")
        self.assertEqual(self.deletes(), [["one", "two"]])
        self.assertFalse(self.api.disk("/data/library/one.jpg.xmp").exists())

    def test_ambiguous_xmp_stops_before_copying(self):
        self.api.disk("/data/library/one.jpg.xmp").write_bytes(b"xmp")
        self.api.disk("/data/library/one.xmp").write_bytes(b"ambiguous")
        with self.assertRaisesRegex(mover.MoveError, "Неоднозначная связь XMP"):
            self.new()
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.api.mutations, [])

    def test_completed_asset_deletion_with_lost_response_is_not_repeated(self):
        self.api.fail_after = ("DELETE", "assets")
        with self.assertRaisesRegex(mover.MoveError, "потерян ответ"):
            self.run_move(self.new())
        self.run_move(confirm=False)
        self.assertEqual(self.deletes(), [["one", "two"]])

    def test_completed_scan_with_lost_response_is_not_repeated(self):
        self.api.fail_after = ("POST", "libraries/library/scan")
        with self.assertRaisesRegex(mover.MoveError, "потерян ответ"):
            self.run_move(self.new())
        self.run_move()
        scans = [operation for operation in self.api.mutations if operation[:2] == ("POST", "libraries/library/scan")]
        self.assertEqual(len(scans), 1)

    def test_default_and_explicit_dry_run_leave_archive_and_api_unchanged(self):
        self.docker.return_value.stdout = "auto-album\tsalvoxia/immich-folder-album-creator:latest\n"
        args = ["move_album.py", "С телефона", "--target-dir", "destination",
                "--journal", str(self.path)]
        for mode in ([], ["--dry-run"]):
            with self.subTest(mode=mode), patch.object(mover, "Immich", return_value=self.api), \
                    patch.object(mover.sys, "argv", args + mode), patch.object(mover.logging, "basicConfig"), \
                    patch.dict(os.environ, {"IMMICH_API_KEY": "fixture"}), self.assertLogs(mover.LOG) as output:
                self.assertEqual(mover.main(), 0)
            self.assertIn("second.jpg", "\n".join(output.output))
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.api.mutations, [])
        self.assertFalse(self.path.exists())
        self.assertFalse(self.path.with_name(self.path.name + ".log").exists())
        self.docker.assert_not_called()

    def test_resume_requires_exact_apply_flag(self):
        args = ["move_album.py", "--resume", str(self.path)]
        for invalid in ([], ["--appl"], ["--aply"], ["--dry-run"], ["--apply", "--dry-run"]):
            with self.subTest(flags=invalid), patch.object(mover.sys, "argv", args + invalid), \
                    patch.object(mover.sys, "stderr", StringIO()), patch.object(mover, "host_lock") as lock:
                with self.assertRaises(SystemExit) as error:
                    mover.main()
                self.assertEqual(error.exception.code, 2)
                lock.assert_not_called()

    def test_running_creator_blocks_new_cli_operation_before_api_or_journal(self):
        self.docker.return_value.stdout = "auto-album\tsalvoxia/immich-folder-album-creator:latest\n"
        args = ["move_album.py", "С телефона", "--target-dir", "destination", "--journal", str(self.path), "--apply"]
        with patch.object(mover, "Immich") as api, patch.object(mover.sys, "argv", args), \
                patch.object(mover.logging, "basicConfig"), patch.object(mover, "LOCK_PATH", self.path.with_suffix(".lock")), \
                patch.dict(os.environ, {"IMMICH_API_KEY": "fixture"}), self.assertLogs(mover.LOG) as output:
            self.assertEqual(mover.main(), 1)
        api.assert_not_called()
        self.assertIn("auto-album", "\n".join(output.output))
        self.assertFalse(self.path.exists())

    def test_creator_start_between_batches_blocks_next_delete_and_allows_resume(self):
        delete = self.api.delete_asset

        def delete_then_start_creator(asset_id):
            delete(asset_id)
            self.docker.return_value.stdout = "auto-album\tsalvoxia/immich-folder-album-creator:latest\n"

        with patch.object(mover, "BATCH_SIZE", 1):
            with patch.object(self.api, "delete_asset", side_effect=delete_then_start_creator):
                with self.assertRaisesRegex(mover.MoveError, "Остановите.*auto-album"):
                    self.run_move(self.new())
            self.assertEqual(self.deletes(), [["one"]])
            with self.assertRaisesRegex(mover.MoveError, "Остановите.*auto-album"):
                self.run_move(confirm=False)
            self.docker.return_value.stdout = ""
            self.run_move(confirm=False)
        self.assertEqual(self.deletes(), [["one"], ["two"]])

    def test_confirmation_only_accepts_exact_input_before_timeout(self):
        for data, accepted in (("ДА\n", True), ("да\n", False), ("ДА \n", False), ("", False)):
            with self.subTest(data=data), tempfile.TemporaryFile() as stream:
                stream.write(data.encode())
                stream.seek(0)
                with patch.object(mover.sys, "stdin", stream), patch.object(mover.sys, "stdout", StringIO()):
                    self.assertIs(mover.confirm(0.01), accepted)
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd) as stream, os.fdopen(write_fd, "w"):
            with patch.object(mover.sys, "stdin", stream), patch.object(mover.sys, "stdout", StringIO()):
                self.assertFalse(mover.confirm(0.01))

    def test_resume_old_journal_uses_saved_size(self):
        plan = self.new()
        for asset in plan["assets"].values():
            for file in asset["files"]:
                file["fingerprint"] = {"size": file.pop("size"), "sha256": "unused"}
        with mover.Journal.open(self.path, plan):
            pass
        self.run_move()
        self.assertEqual(self.deletes(), [["one", "two"]])


if __name__ == "__main__":
    unittest.main()
