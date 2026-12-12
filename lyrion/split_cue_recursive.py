#!/usr/bin/env python3
import argparse
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

SUPPORTED_AUDIO_EXTS = {".flac", ".ape"}


def check_dependencies():
    """Проверяет наличие необходимых системных утилит (включая mac безальтернативно)."""
    required_tools = {
        "shnsplit": "shntool",
        "cuetag": "cuetools",
        "flac": "flac",
        "mac": "monkeys-audio (mac)",
    }

    missing = [
        f"{tool} (пакет {pkg})"
        for tool, pkg in required_tools.items()
        if shutil.which(tool) is None
    ]

    if missing:
        print("Ошибка: не найдены обязательные системные утилиты:")
        for item in missing:
            print(f"  - {item}")
        print("\nУстановите недостающие компоненты перед запуском скрипта.")
        sys.exit(1)


def log_message(log_path: Path, message: str):
    """Записывает сообщение с временной меткой в указанный лог-файл."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {message}\n")


def read_cue_utf8(original_cue: Path) -> tuple[str, str]:
    """
    Читает исходный .cue файл, определяет кодировку (UTF-8 или Windows-1251)
    и возвращает текст в UTF-8 вместе с названием исходной кодировки.
    """
    raw_bytes = original_cue.read_bytes()

    try:
        text = raw_bytes.decode("utf-8-sig")
        detected_encoding = "utf-8"
    except UnicodeDecodeError:
        text = raw_bytes.decode("cp1251")
        detected_encoding = "windows-1251"

    return text, detected_encoding


def select_cue_file(cue_files: list[Path], audio_file: Path) -> Path | None:
    """
    Выбирает подходящий .cue файл, если их несколько (например, album.ape.cue и album.wav.cue).
    """
    if len(cue_files) == 1:
        return cue_files[0]

    target_name_lower = audio_file.name.lower()
    target_ext_lower = audio_file.suffix.lower()  # '.ape' или '.flac'

    # 1. Проверка содержимого CUE (директива FILE "filename.ape" WAVE)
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

    # 2. Проверка по двойному расширению в имени файла (например, Album.ape.cue)
    suffix_pattern = f"{target_ext_lower}.cue"
    name_matches = [c for c in cue_files if c.name.lower().endswith(suffix_pattern)]
    if len(name_matches) == 1:
        return name_matches[0]

    return None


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

    # В режиме dry-run проверяем читаемость/кодировку выбранного CUE без записи на диск
    if dry_run:
        try:
            _, source_encoding = read_cue_utf8(cue_file)
            extra_info = ""
            if len(cue_files) > 1:
                ignored = [c.name for c in cue_files if c != cue_file]
                extra_info = f" (игнорированы: {', '.join(ignored)})"

            print(
                f"[DRY-RUN][ГОТОВО К НАРЕЗКЕ] {directory} | "
                f"CUE: {cue_file.name} ({source_encoding}){extra_info} | "
                f"Аудио: {audio_file.name}"
            )
        except Exception as e:
            print(f"[DRY-RUN][ОШИБКА ЧТЕНИЯ CUE] {directory} | {e}")
        return

    print(f"Обработка: {directory}")
    before_files = set(directory.iterdir())
    temp_utf8_cue: Path | None = None

    try:
        # 1. Декодируем и записываем временный CUE в UTF-8, не трогая оригинал
        utf8_text, source_encoding = read_cue_utf8(cue_file)
        temp_utf8_cue = cue_file.with_name(f".tmp_utf8_{cue_file.name}")
        temp_utf8_cue.write_text(utf8_text, encoding="utf-8")

        # 2. Нарезка образа на основе временного UTF-8 CUE в формат FLAC
        split_cmd = [
            "shnsplit",
            "-f", temp_utf8_cue.name,
            "-o", "flac",
            "-t", "%n - %t",
            audio_file.name,
        ]
        subprocess.run(
            split_cmd,
            cwd=directory,
            check=True,
            capture_output=True,
            text=True,
        )

        # Определяем свежесозданные треки
        after_files = set(directory.iterdir())
        new_tracks = sorted(
            [
                f.name for f in (after_files - before_files)
                if f.suffix.lower() == ".flac"
            ]
        )

        if not new_tracks:
            raise RuntimeError("shnsplit завершился без ошибок, но новые FLAC-файлы не появились.")

        # 3. Перенос тегов из временного UTF-8 CUE
        tag_cmd = ["cuetag", temp_utf8_cue.name] + new_tracks
        subprocess.run(
            tag_cmd,
            cwd=directory,
            check=True,
            capture_output=True,
            text=True,
        )

        # 4. Удаляем временный файл и переименовываем ВСЕ .cue и исходный аудиофайл в .backup
        temp_utf8_cue.unlink(missing_ok=True)

        for c in cue_files:
            c.rename(c.with_name(c.name + ".backup"))

        audio_backup = audio_file.with_name(audio_file.name + ".backup")
        audio_file.rename(audio_backup)

        msg = (
            f"{directory} | Успешно нарезано треков: {len(new_tracks)} | "
            f"Использован CUE: {cue_file.name} ({source_encoding}) | "
            f"Исходник: {audio_file.name}"
        )
        print(f"  -> {msg}")
        log_message(success_log, msg)

    except subprocess.CalledProcessError as e:
        if temp_utf8_cue:
            temp_utf8_cue.unlink(missing_ok=True)
        err_details = (e.stderr or e.stdout or "").strip().replace("\n", " ")
        msg = f"{directory} | Ошибка выполнения {e.cmd[0]}: {err_details}"
        print(f"  -> ОШИБКА: {msg}")
        log_message(error_log, msg)
    except Exception as e:
        if temp_utf8_cue:
            temp_utf8_cue.unlink(missing_ok=True)
        msg = f"{directory} | Непредвиденная ошибка: {e}"
        print(f"  -> ОШИБКА: {msg}")
        log_message(error_log, msg)


def main():
    parser = argparse.ArgumentParser(
        description="Рекурсивная нарезка CUE+FLAC/APE с автоконвертацией в UTF-8, сохранением исходников (.backup) и логированием."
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
        help="Пробный запуск: проверка папок и кодировок без изменения файлов и записи логов",
    )
    args = parser.parse_args()

    target_dir = args.target_dir.resolve()
    log_dir = args.log_dir.resolve()

    if not target_dir.is_dir():
        print(f"Ошибка: директория '{target_dir}' не существует.")
        sys.exit(1)

    if not args.dry_run:
        check_dependencies()
        log_dir.mkdir(parents=True, exist_ok=True)

    success_log = log_dir / "cue_split_success.log"
    error_log = log_dir / "cue_split_error.log"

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
            if f.lower().endswith(".cue") and not f.startswith(".tmp_utf8_")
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
