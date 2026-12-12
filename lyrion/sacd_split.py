#!/usr/bin/env python3
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

BACKUP_SUFFIX = ".iso.backup"
MAX_FILENAME_LENGTH = 120
TRACK_FILENAME_RE = re.compile(r"^\d{2}\s+-\s+.+\.dsf$", re.IGNORECASE)


def check_dependencies():
    """Проверяет наличие утилиты sacd_extract."""
    if shutil.which("sacd_extract") is None:
        print("Ошибка: не найдена обязательная системная утилита:")
        print("  - sacd_extract (установите sacd-extract и добавьте в PATH)")
        sys.exit(1)


def log_message(log_path: Path, message: str):
    """Записывает сообщение с временной меткой в указанный лог-файл."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {message}\n")


def sanitize_dsf_filename(original_name: str, fallback_num: int, max_len: int = MAX_FILENAME_LENGTH) -> str:
    """
    Приводит имя файла от sacd_extract к безопасному виду '01 - Название.dsf'
    для Linux, Windows и Samba/NAS.
    """
    stem = Path(original_name).stem.strip()

    m = re.match(r"^(\d{1,2})\s*[-._]\s*(.+)$", stem)
    if m:
        num_str = f"{int(m.group(1)):02d}"
        raw_title = m.group(2)
    else:
        num_str = f"{fallback_num:02d}"
        raw_title = stem or f"Track {num_str}"

    clean_title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", raw_title)
    clean_title = re.sub(r"\s+", " ", clean_title).rstrip(" .")

    if len(clean_title) > max_len:
        clean_title = clean_title[:max_len].rstrip(" .") + "..."

    return f"{num_str} - {clean_title}.dsf"


def has_split_tracks(directory: Path) -> bool:
    """Проверяет наличие в директории нарезанных треков формата '01 - Название.dsf'."""
    for entry in directory.iterdir():
        if entry.is_file() and TRACK_FILENAME_RE.match(entry.name):
            return True
    return False


def is_sacd_iso(iso_path: Path) -> bool:
    """Быстрая проверка сигнатуры SACD ('SACDMTOC') внутри ISO-образа."""
    try:
        with open(iso_path, "rb") as f:
            f.seek(510 * 2048)
            header = f.read(8)
            return header == b"SACDMTOC"
    except Exception:
        return False


def clean_backups(target_dir: Path, success_log: Path, error_log: Path, dry_run: bool = False):
    """Рекурсивно удаляет бэкапы .iso.backup только если в папке есть нарезанные .dsf треки."""
    dirs_with_backups: dict[Path, list[Path]] = {}
    for root, _, files in os.walk(target_dir):
        root_path = Path(root)
        backups = [
            root_path / f for f in files
            if f.lower().endswith(BACKUP_SUFFIX)
        ]
        if backups:
            dirs_with_backups[root_path] = sorted(backups)

    if not dirs_with_backups:
        print(f"Файлы бэкапов (*{BACKUP_SUFFIX}) не найдены.")
        return

    deleted_count = 0
    skipped_count = 0
    error_count = 0

    for directory in sorted(dirs_with_backups.keys()):
        backups = dirs_with_backups[directory]

        if not has_split_tracks(directory):
            msg = (
                f"{directory} | Пропущено удаление бэкапов ({len(backups)} шт.): "
                f"в папке не найдены нарезанные треки ('01 - *.dsf')."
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
    iso_files: list[Path],
    success_log: Path,
    error_log: Path,
    multichannel: bool = False,
    dry_run: bool = False,
):
    """Обрабатывает или симулирует обработку одной директории с SACD .iso файлами."""
    sacd_isos = [f for f in iso_files if is_sacd_iso(f)]

    if not sacd_isos:
        msg = f"{directory} | Пропущено: найденные .iso не являются образами SACD."
        if dry_run:
            print(f"[DRY-RUN][ПРОПУСК] {msg}")
        else:
            log_message(error_log, msg)
        return

    if len(sacd_isos) != 1:
        names = ", ".join(f.name for f in sacd_isos)
        msg = (
            f"{directory} | Пропущено: найдено {len(sacd_isos)} SACD ISO ({names}), "
            f"ожидался ровно 1."
        )
        if dry_run:
            print(f"[DRY-RUN][ПРОПУСК] {msg}")
        else:
            log_message(error_log, msg)
        return

    iso_file = sacd_isos[0]
    area_flag = "-m" if multichannel else "-2"
    area_label = "Multi-Channel" if multichannel else "2ch Stereo"

    if dry_run:
        print(
            f"[DRY-RUN][ГОТОВО К НАРЕЗКЕ] {directory} | "
            f"ISO: {iso_file.name} | Слой: {area_label}"
        )
        return

    print(f"Обработка: {directory} ({iso_file.name}, {area_label})")
    created_files: list[Path] = []

    try:
        with tempfile.TemporaryDirectory(prefix=".sacd_tmp_", dir=directory) as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)

            cmd = [
                "sacd_extract",
                area_flag,
                "-s",
                "-c",
                "-i", str(iso_file),
            ]

            subprocess.run(
                cmd,
                cwd=tmp_dir,
                check=True,
                capture_output=True,
                text=True,
            )

            extracted_dsfs = sorted(tmp_dir.rglob("*.dsf"))
            if not extracted_dsfs:
                raise RuntimeError(
                    f"sacd_extract не извлек ни одного .dsf файла (возможно, в образе отсутствует слой {area_label})."
                )

            for idx, dsf_path in enumerate(extracted_dsfs, start=1):
                out_name = sanitize_dsf_filename(dsf_path.name, fallback_num=idx)
                out_path = directory / out_name
                if out_path.exists():
                    out_path.unlink()
                shutil.move(str(dsf_path), str(out_path))
                created_files.append(out_path)

        iso_file.rename(iso_file.with_name(iso_file.name + ".backup"))

        msg = (
            f"{directory} | Успешно нарезано треков: {len(created_files)} | "
            f"Формат: DSF ({area_label}) | Источник: {iso_file.name}"
        )
        print(f"  -> {msg}")
        log_message(success_log, msg)

    except subprocess.CalledProcessError as e:
        for f in created_files:
            f.unlink(missing_ok=True)
        err_details = (e.stderr or e.stdout or "").strip().replace("\n", " ")
        msg = f"{directory} | Ошибка выполнения sacd_extract: {err_details}"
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
        description="Рекурсивная нарезка DSD (.dsf) треков из SACD .iso образов через sacd_extract."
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
        "--mch",
        action="store_true",
        help="Извлекать многоканальный слой (Multi-Channel) вместо стерео (2ch)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Пробный запуск: проверка без изменения или удаления файлов",
    )
    parser.add_argument(
        "--clean-backups",
        action="store_true",
        help="Режим очистки: удаление бэкапов (*.iso.backup) при наличии нарезанных .dsf треков",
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

    success_log = log_dir / "sacd_split_success.log"
    error_log = log_dir / "sacd_split_error.log"

    if args.clean_backups:
        if args.dry_run:
            print("=== РЕЖИМ ПРОБНОЙ ОЧИСТКИ БЭКАПОВ (DRY-RUN) ===")
            print(f"Сканируемая директория: {target_dir}\n")
        else:
            print(f"Старт очистки бэкапов (*{BACKUP_SUFFIX}): {target_dir}")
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

    dirs_with_iso: dict[Path, list[Path]] = {}
    for root, _, files in os.walk(target_dir):
        root_path = Path(root)
        isos = [
            root_path / f for f in files
            if f.lower().endswith(".iso")
        ]
        if isos:
            dirs_with_iso[root_path] = sorted(isos)

    if not dirs_with_iso:
        print("Файлы .iso не найдены.")
        return

    for directory in sorted(dirs_with_iso.keys()):
        process_directory(
            directory=directory,
            iso_files=dirs_with_iso[directory],
            success_log=success_log,
            error_log=error_log,
            multichannel=args.mch,
            dry_run=args.dry_run,
        )

    print("\nПроверка завершена." if args.dry_run else "\nОбработка завершена.")


if __name__ == "__main__":
    main()
