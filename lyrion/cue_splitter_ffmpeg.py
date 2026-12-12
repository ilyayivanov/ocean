#!/usr/bin/env python3
import argparse
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

SUPPORTED_AUDIO_EXTS = {".flac", ".ape", ".wv", ".wav"}
BACKUP_SUFFIXES = tuple(f"{ext}.backup" for ext in (*SUPPORTED_AUDIO_EXTS, ".cue"))
MAX_FILENAME_LENGTH = 120
TRACK_FILENAME_RE = re.compile(r"^\d{2}\s+-\s+.+\.flac$", re.IGNORECASE)


@dataclass
class TrackInfo:
    number: int
    title: str = ""
    performer: str = ""
    index01: float | None = None
    index00: float | None = None


@dataclass
class CueSheet:
    album: str = ""
    performer: str = ""
    date: str = ""
    genre: str = ""
    tracks: list[TrackInfo] = field(default_factory=list)


def check_dependencies():
    """Проверяет наличие ffmpeg и ffprobe."""
    required_tools = ["ffmpeg", "ffprobe"]
    missing = [tool for tool in required_tools if shutil.which(tool) is None]

    if missing:
        print("Ошибка: не найдены обязательные системные утилиты:")
        for item in missing:
            print(f"  - {item} (установите пакет ffmpeg)")
        sys.exit(1)


def log_message(log_path: Path, message: str):
    """Записывает сообщение с временной меткой в указанный лог-файл."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {message}\n")


def read_cue_utf8(original_cue: Path) -> tuple[str, str]:
    """Читает .cue файл, определяет кодировку (UTF-8 или Windows-1251) и возвращает текст."""
    raw_bytes = original_cue.read_bytes()
    try:
        return raw_bytes.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1251", errors="replace"), "windows-1251"


def cue_time_to_seconds(time_str: str) -> float:
    """
    Переводит таймкод CUE (MM:SS:FF) в секунды.
    Если FF >= 75 (ошибка создания CUE для Hi-Res), трактует FF как сотые доли секунды.
    """
    parts = time_str.strip().split(":")
    if len(parts) != 3:
        raise ValueError(f"Некорректный формат времени в CUE: '{time_str}'")

    minutes = int(parts[0])
    seconds = int(parts[1])
    frames = int(parts[2])

    subseconds = (frames / 100.0) if frames >= 75 else (frames / 75.0)
    return minutes * 60.0 + seconds + subseconds


def parse_cue(cue_text: str) -> CueSheet:
    """Парсит метаданные и таймкоды треков из текста CUE."""
    sheet = CueSheet()
    current_track: TrackInfo | None = None

    for raw_line in cue_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if line.upper().startswith("REM DATE "):
            sheet.date = line[9:].strip().strip('"')
        elif line.upper().startswith("REM GENRE "):
            sheet.genre = line[10:].strip().strip('"')
        elif line.upper().startswith("TRACK "):
            m = re.match(r"TRACK\s+(\d+)\s+AUDIO", line, re.IGNORECASE)
            if m:
                if current_track is not None:
                    sheet.tracks.append(current_track)
                current_track = TrackInfo(number=int(m.group(1)))
        elif line.upper().startswith("TITLE "):
            val = line[6:].strip().strip('"')
            if current_track is None:
                sheet.album = val
            else:
                current_track.title = val
        elif line.upper().startswith("PERFORMER "):
            val = line[10:].strip().strip('"')
            if current_track is None:
                sheet.performer = val
            else:
                current_track.performer = val
        elif line.upper().startswith("INDEX ") and current_track is not None:
            m = re.match(r"INDEX\s+(\d+)\s+(\d+:\d+:\d+)", line, re.IGNORECASE)
            if m:
                idx_num = m.group(1)
                sec = cue_time_to_seconds(m.group(2))
                if idx_num == "01":
                    current_track.index01 = sec
                elif idx_num == "00":
                    current_track.index00 = sec

    if current_track is not None:
        sheet.tracks.append(current_track)

    valid_tracks = [t for t in sheet.tracks if t.index01 is not None]
    if not valid_tracks:
        raise ValueError("В CUE-файле не найдены треки с метками INDEX 01.")

    sheet.tracks = valid_tracks
    return sheet


def sanitize_filename(track_num: int, title: str, max_len: int = MAX_FILENAME_LENGTH) -> str:
    """Формирует безопасное имя файла для Linux, Windows и Samba/NAS."""
    num_str = f"{track_num:02d}"
    clean_title = title.strip() or f"Track {num_str}"

    clean_title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", clean_title)
    clean_title = re.sub(r"\s+", " ", clean_title).rstrip(" .")

    if len(clean_title) > max_len:
        clean_title = clean_title[:max_len].rstrip(" .") + "..."

    return f"{num_str} - {clean_title}.flac"


def get_audio_info(audio_path: Path) -> dict:
    """Получает длительность, частоту и битность исходного файла через ffprobe."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "format=duration:stream=sample_rate,bits_per_raw_sample,bits_per_sample",
        "-of", "default=noprint_wrappers=1",
        str(audio_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    info = {}
    for line in res.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip()
    return info


def select_cue_file(cue_files: list[Path], audio_file: Path) -> Path | None:
    """Выбирает подходящий .cue файл, если в папке их несколько."""
    if len(cue_files) == 1:
        return cue_files[0]

    target_name_lower = audio_file.name.lower()
    target_ext_lower = audio_file.suffix.lower()

    exact_content_matches = []
    ext_content_matches = []

    for cue in cue_files:
        try:
            text, _ = read_cue_utf8(cue)
            referenced_files = re.findall(r'FILE\s+"([^"]+)"', text, flags=re.IGNORECASE)
            for ref in referenced_files:
                ref_lower = Path(ref).name.lower()
                if ref_lower == target_name_lower:
                    exact_content_matches.append(cue)
                    break
                if ref_lower.endswith(target_ext_lower):
                    ext_content_matches.append(cue)
                    break
        except Exception:
            continue

    if len(exact_content_matches) == 1:
        return exact_content_matches[0]
    if len(ext_content_matches) == 1:
        return ext_content_matches[0]

    suffix_pattern = f"{target_ext_lower}.cue"
    name_matches = [c for c in cue_files if c.name.lower().endswith(suffix_pattern)]
    if len(name_matches) == 1:
        return name_matches[0]

    return None


def has_split_tracks(directory: Path) -> bool:
    """Проверяет наличие в директории нарезанных треков формата '01 - Название.flac'."""
    for entry in directory.iterdir():
        if entry.is_file() and TRACK_FILENAME_RE.match(entry.name):
            return True
    return False


def clean_backups(target_dir: Path, success_log: Path, error_log: Path, dry_run: bool = False):
    """Рекурсивно удаляет бэкапы аудио и CUE только если в папке есть нарезанные треки."""
    dirs_with_backups: dict[Path, list[Path]] = {}
    for root, _, files in os.walk(target_dir):
        root_path = Path(root)
        backups = [
            root_path / f for f in files
            if f.lower().endswith(BACKUP_SUFFIXES)
        ]
        if backups:
            dirs_with_backups[root_path] = sorted(backups)

    if not dirs_with_backups:
        print(f"Файлы бэкапов ({', '.join(f'*{s}' for s in BACKUP_SUFFIXES)}) не найдены.")
        return

    deleted_count = 0
    skipped_count = 0
    error_count = 0

    for directory in sorted(dirs_with_backups.keys()):
        backups = dirs_with_backups[directory]

        if not has_split_tracks(directory):
            msg = (
                f"{directory} | Пропущено удаление бэкапов ({len(backups)} шт.): "
                f"в папке не найдены нарезанные треки ('01 - *.flac')."
            )
            if dry_run:
                print(f"[DRY-RUN][ПРОПУСК] {msg}")
            else:
                print(f"  -> ПРОПУСК: {msg}")
                log_message(error_log, msg)
            skipped_count += len(backups)
            continue

        for backup_path in backups:
            if dry_run:
                print(f"[DRY-RUN][БУДЕТ УДАЛЕНО] {backup_path}")
                deleted_count += 1
                continue

            try:
                backup_path.unlink()
                msg = f"Удален бэкап: {backup_path}"
                print(f"  -> {msg}")
                log_message(success_log, msg)
                deleted_count += 1
            except Exception as e:
                msg = f"Ошибка удаления бэкапа {backup_path}: {e}"
                print(f"  -> ОШИБКА: {msg}")
                log_message(error_log, msg)
                error_count += 1

    if dry_run:
        print(
            f"\nПроверка завершена. Будет удалено: {deleted_count}, "
            f"пропущено (нет нарезанных треков): {skipped_count}."
        )
    else:
        print(
            f"\nОчистка завершена. Удалено: {deleted_count}, "
            f"пропущено: {skipped_count}, ошибок: {error_count}."
        )


def process_directory(
    directory: Path,
    cue_files: list[Path],
    success_log: Path,
    error_log: Path,
    dry_run: bool = False,
):
    """Обрабатывает или симулирует обработку одной директории с .cue файлами."""
    audio_files = [
        f for f in directory.iterdir()
        if f.is_file() and f.suffix.lower() in SUPPORTED_AUDIO_EXTS
    ]

    if len(audio_files) != 1:
        msg = (
            f"{directory} | Пропущено: найдено {len(audio_files)} аудиофайлов "
            f"({', '.join(SUPPORTED_AUDIO_EXTS)}), ожидался ровно 1."
        )
        if dry_run:
            print(f"[DRY-RUN][ПРОПУСК] {msg}")
        else:
            log_message(error_log, msg)
        return

    audio_file = audio_files[0]
    cue_file = select_cue_file(cue_files, audio_file)

    if cue_file is None:
        cue_names = ", ".join(c.name for c in cue_files)
        msg = (
            f"{directory} | Пропущено: найдено {len(cue_files)} .cue файлов ({cue_names}), "
            f"не удалось однозначно выбрать подходящий для {audio_file.name}."
        )
        if dry_run:
            print(f"[DRY-RUN][ПРОПУСК] {msg}")
        else:
            log_message(error_log, msg)
        return

    if dry_run:
        try:
            cue_text, source_encoding = read_cue_utf8(cue_file)
            sheet = parse_cue(cue_text)
            extra_info = ""
            if len(cue_files) > 1:
                ignored = [c.name for c in cue_files if c != cue_file]
                extra_info = f" (игнорированы: {', '.join(ignored)})"

            print(
                f"[DRY-RUN][ГОТОВО К НАРЕЗКЕ] {directory} | "
                f"CUE: {cue_file.name} ({source_encoding}, треков: {len(sheet.tracks)}){extra_info} | "
                f"Аудио: {audio_file.name}"
            )
        except Exception as e:
            print(f"[DRY-RUN][ОШИБКА CUE] {directory} | {e}")
        return

    print(f"Обработка: {directory}")
    created_files: list[Path] = []

    try:
        cue_text, source_encoding = read_cue_utf8(cue_file)
        sheet = parse_cue(cue_text)
        audio_info = get_audio_info(audio_file)

        sample_rate = audio_info.get("sample_rate", "?")
        bits = audio_info.get("bits_per_raw_sample") or audio_info.get("bits_per_sample") or "?"
        total_tracks = len(sheet.tracks)

        for i, track in enumerate(sheet.tracks):
            start_sec = track.index01
            end_sec: float | None = None
            if i + 1 < total_tracks:
                next_track = sheet.tracks[i + 1]
                end_sec = (
                    next_track.index00
                    if (next_track.index00 and next_track.index00 > start_sec)
                    else next_track.index01
                )

            out_name = sanitize_filename(track.number, track.title)
            out_path = directory / out_name

            cmd = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel", "error",
                "-y",
                "-i", str(audio_file),
                "-ss", f"{start_sec:.6f}",
            ]
            if end_sec is not None:
                cmd.extend(["-to", f"{end_sec:.6f}"])

            cmd.extend([
                "-vn",
                "-c:a", "flac",
                "-compression_level", "8",
            ])

            artist = track.performer or sheet.performer
            album_artist = sheet.performer
            title = track.title or f"Track {track.number:02d}"

            metadata = {
                "TITLE": title,
                "ARTIST": artist,
                "ALBUM": sheet.album,
                "ALBUMARTIST": album_artist,
                "DATE": sheet.date,
                "GENRE": sheet.genre,
                "TRACK": f"{track.number}/{total_tracks}",
            }
            for tag_key, tag_val in metadata.items():
                if tag_val:
                    cmd.extend(["-metadata", f"{tag_key}={tag_val}"])

            cmd.append(str(out_path))

            subprocess.run(cmd, check=True, capture_output=True, text=True)
            created_files.append(out_path)

        for c in cue_files:
            c.rename(c.with_name(c.name + ".backup"))

        audio_file.rename(audio_file.with_name(audio_file.name + ".backup"))

        msg = (
            f"{directory} | Успешно нарезано треков: {len(created_files)} | "
            f"Формат: {bits}-bit/{sample_rate}Hz | "
            f"CUE: {cue_file.name} ({source_encoding})"
        )
        print(f"  -> {msg}")
        log_message(success_log, msg)

    except subprocess.CalledProcessError as e:
        for f in created_files:
            f.unlink(missing_ok=True)
        err_details = (e.stderr or e.stdout or "").strip().replace("\n", " ")
        msg = f"{directory} | Ошибка выполнения {e.cmd[0]}: {err_details}"
        print(f"  -> ОШИБКА: {msg}")
        log_message(error_log, msg)
    except Exception as e:
        for f in created_files:
            f.unlink(missing_ok=True)
        msg = f"{directory} | Ошибка: {e}"
        print(f"  -> ОШИБКА: {msg}")
        log_message(error_log, msg)


def main():
    parser = argparse.ArgumentParser(
        description="Рекурсивная нарезка CUE+FLAC/APE/WV через ffmpeg с исправлением таймкодов, тегами и безопасными именами."
    )
    parser.add_argument(
        "target_dir",
        type=Path,
        help="Путь к корневой директории с музыкой",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=Path.cwd(),
        help="Директория для сохранения лог-файлов (по умолчанию — текущая папка)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Пробный запуск: проверка без изменения или удаления файлов",
    )
    parser.add_argument(
        "--clean-backups",
        action="store_true",
        help="Режим очистки: удаление бэкапов (*.flac.backup, *.cue.backup и т.д.) при наличии нарезанных треков",
    )
    args = parser.parse_args()

    target_dir = args.target_dir.resolve()
    log_dir = args.log_dir.resolve()

    if not target_dir.is_dir():
        print(f"Ошибка: директория '{target_dir}' не существует.")
        sys.exit(1)

    if not args.dry_run:
        if not args.clean_backups:
            check_dependencies()
        log_dir.mkdir(parents=True, exist_ok=True)

    success_log = log_dir / "cue_split_success.log"
    error_log = log_dir / "cue_split_error.log"

    if args.clean_backups:
        if args.dry_run:
            print("=== РЕЖИМ ПРОБНОЙ ОЧИСТКИ БЭКАПОВ (DRY-RUN) ===")
            print(f"Сканируемая директория: {target_dir}\n")
        else:
            print(f"Старт очистки бэкапов ({', '.join(f'*{s}' for s in BACKUP_SUFFIXES)}): {target_dir}")
            print(f"Лог успехов: {success_log}")
            print(f"Лог ошибок:  {error_log}\n")

        clean_backups(
            target_dir=target_dir,
            success_log=success_log,
            error_log=error_log,
            dry_run=args.dry_run,
        )
        return

    if args.dry_run:
        print("=== РЕЖИМ ПРОБНОГО ЗАПУСКА (DRY-RUN) ===")
        print(f"Сканируемая директория: {target_dir}\n")
    else:
        print(f"Старт сканирования: {target_dir}")
        print(f"Лог успехов: {success_log}")
        print(f"Лог ошибок:  {error_log}\n")

    dirs_with_cue: dict[Path, list[Path]] = {}
    for root, _, files in os.walk(target_dir):
        root_path = Path(root)
        cues = [
            root_path / f for f in files
            if f.lower().endswith(".cue")
        ]
        if cues:
            dirs_with_cue[root_path] = cues

    if not dirs_with_cue:
        print("Файлы .cue не найдены.")
        return

    for directory in sorted(dirs_with_cue.keys()):
        process_directory(
            directory=directory,
            cue_files=dirs_with_cue[directory],
            success_log=success_log,
            error_log=error_log,
            dry_run=args.dry_run,
        )

    print("\nПроверка завершена." if args.dry_run else "\nОбработка завершена.")


if __name__ == "__main__":
    main()
