#!/usr/bin/env python3

# Зависимость (нужна только при использовании флага --use-exif):
# pip install Pillow

import argparse
import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

VALID_PATTERN = re.compile(r"^\d{8}(?:_\d{8})?_[a-zA-Zа-яА-ЯёЁ0-9_-]+$")
DEFAULT_IGNORE = {"Print", "Relex"}


def setup_logger(log_path: str | None) -> logging.Logger:
    """Настраивает вывод логов в консоль и (опционально) в файл."""
    logger = logging.getLogger("FolderNormalizer")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    if log_path:
        log_file = Path(log_path)
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


def get_exif_date(file_path: Path) -> datetime | None:
    """Извлекает дату съёмки из EXIF, если это изображение."""
    if not HAS_PIL:
        return None
    try:
        with Image.open(file_path) as img:
            exif = img.getexif()
            if not exif:
                return None
            for tag_id in (36867, 306):
                date_str = exif.get(tag_id)
                if date_str:
                    return datetime.strptime(date_str[:19], "%Y:%m:%d %H:%M:%S")
    except Exception:
        pass
    return None


def get_earliest_date(folder_path: Path, use_exif: bool = False) -> tuple[datetime | None, str]:
    """
    Находит самую раннюю дату среди всех файлов внутри директории (рекурсивно).
    Возвращает кортеж (дата, источник_даты).
    """
    earliest = None
    source = "unknown"

    for root, _, files in os.walk(folder_path):
        for file in files:
            file_path = Path(root) / file
            try:
                dt = None
                current_source = "FS_STAT"

                if use_exif:
                    dt = get_exif_date(file_path)
                    if dt is not None:
                        current_source = "EXIF"

                if dt is None:
                    stat = file_path.stat()
                    timestamps = [stat.st_mtime, stat.st_ctime]
                    if hasattr(stat, "st_birthtime"):
                        timestamps.append(stat.st_birthtime)
                    dt = datetime.fromtimestamp(min(timestamps))
                    current_source = "FS_STAT"

                if earliest is None or dt < earliest:
                    earliest = dt
                    source = current_source
            except OSError:
                continue

    return earliest, source


def to_camel_case(name: str, keep_digits: bool = False) -> str:
    """
    Удаляет спецсимволы, знаки пунктуации, скобки и пробелы,
    оставляя только буквы, нижние подчеркивания и дефисы (и цифры при keep_digits=True),
    и делает заглавной первую букву каждого слова, в том числе после _ и -.
    """
    pattern = r"[^a-zA-Zа-яА-ЯёЁ0-9_-]+" if keep_digits else r"[^a-zA-Zа-яА-ЯёЁ_-]+"
    cleaned = re.sub(pattern, " ", name)
    words = cleaned.split()

    result_words = []
    for word in words:
        if not word:
            continue
        parts = re.split(r"([_-])", word)
        capitalized_parts = [
            part[0].upper() + part[1:] if part and part not in ("_", "-") else part
            for part in parts
        ]
        result_words.append("".join(capitalized_parts))

    result = "".join(result_words)
    result = re.sub(r"_{2,}", "_", result)
    result = re.sub(r"-{2,}", "-", result)
    return result.strip("_-")


def clean_old_dates_from_name(name: str) -> str:
    """Убирает старые нестандартизированные даты из начала или конца названия."""
    name = re.sub(r"^\d{4}-\d{2}_", "", name)
    name = re.sub(r"^\d{8}(?:_\d{8})?_", "", name)
    name = re.sub(r"^\d{8}_\d{2}_", "", name)
    name = re.sub(r"[\s_]\d{2}\.\d{2}\.\d{2,4}$", "", name)
    name = re.sub(r"[\s_]\d{6,8}$", "", name)
    return name.strip(" _-")


def normalize_directory(
    base_path: str,
    apply_changes: bool,
    keep_old_dates: bool,
    use_exif: bool,
    ignore_folders: set[str],
    logger: logging.Logger
):
    base = Path(base_path)
    mode_label = "APPLY (РЕАЛЬНОЕ ПЕРЕИМЕНОВАНИЕ)" if apply_changes else "DRY-RUN (ПРЕДПРОСМОТР)"
    exif_label = "ВКЛ (EXIF + ФС)" if use_exif else "ВЫКЛ (только ФС)"

    logger.info("=" * 70)
    logger.info(f"Запуск обработки | Директория: {base} | Режим: {mode_label} | EXIF: {exif_label}")
    if use_exif and not HAS_PIL:
        logger.warning("Передан флаг --use-exif, но библиотека Pillow не установлена. Даты будут браться только из ФС.")

    if not base.exists() or not base.is_dir():
        logger.error(f"[FAILED] Целевая директория не существует или не является папкой: {base}")
        return

    stats = {
        "already_valid": 0,
        "skipped_ignore": 0,
        "success": 0,
        "failed": 0,
    }
    success_log: list[str] = []
    failed_log: list[str] = []

    for item in sorted(base.iterdir()):
        if not item.is_dir():
            continue

        old_name = item.name

        if old_name in ignore_folders:
            logger.debug(f"[SKIP] Служебная папка в списке исключений: '{old_name}'")
            stats["skipped_ignore"] += 1
            continue

        if VALID_PATTERN.match(old_name):
            logger.debug(f"[OK] Уже соответствует формату: '{old_name}'")
            stats["already_valid"] += 1
            continue

        existing_date_match = re.match(r"^(\d{8}(?:_\d{8})?)_", old_name)
        if existing_date_match:
            date_prefix = existing_date_match.group(1)
            date_source = "EXISTING_NAME"
        else:
            earliest_date, date_source = get_earliest_date(item, use_exif=use_exif)
            if earliest_date is None:
                msg = f"'{old_name}' — пустая папка или нет доступных файлов для определения даты"
                logger.error(f"[FAILED] {msg}")
                stats["failed"] += 1
                failed_log.append(msg)
                continue
            date_prefix = earliest_date.strftime("%Y%m%d")

        raw_title = old_name if keep_old_dates else clean_old_dates_from_name(old_name)
        camel_title = to_camel_case(raw_title, keep_digits=keep_old_dates)

        new_name = f"{date_prefix}_{camel_title}" if camel_title else date_prefix
        new_path = base / new_name

        counter = 1
        while new_path.exists() and new_path != item:
            new_name_counted = f"{new_name}_{counter}"
            new_path = base / new_name_counted
            counter += 1

        final_new_name = new_path.name

        if not apply_changes:
            msg = f"'{old_name}' -> '{final_new_name}' (дата из {date_source})"
            logger.info(f"[SUCCESS | DRY-RUN] {msg}")
            stats["success"] += 1
            success_log.append(msg)
        else:
            try:
                item.rename(new_path)
                msg = f"'{old_name}' -> '{final_new_name}' (дата из {date_source})"
                logger.info(f"[SUCCESS | RENAMED] {msg}")
                stats["success"] += 1
                success_log.append(msg)
            except Exception as exc:
                msg = f"'{old_name}' -> '{final_new_name}' | Ошибка ОС: {exc}"
                logger.error(f"[FAILED] {msg}")
                stats["failed"] += 1
                failed_log.append(msg)

    # Итоговая сводка с четким разделением успешных и неуспешных операций
    logger.info("-" * 70)
    logger.info("ИТОГИ ОБРАБОТКИ:")
    logger.info(f"  Уже в правильном формате : {stats['already_valid']}")
    logger.info(f"  Пропущено (исключения)   : {stats['skipped_ignore']}")
    logger.info(f"  Успешно обработано       : {stats['success']}")
    logger.info(f"  Неуспешно (ошибки)       : {stats['failed']}")

    if success_log:
        logger.info("-" * 70)
        logger.info(f"СПИСОК УСПЕШНЫХ ОПЕРАЦИЙ ({len(success_log)}):")
        for entry in success_log:
            logger.info(f"  + {entry}")

    if failed_log:
        logger.error("-" * 70)
        logger.error(f"СПИСОК НЕУСПЕШНЫХ ОПЕРАЦИЙ ({len(failed_log)}):")
        for entry in failed_log:
            logger.error(f"  - {entry}")

    logger.info("=" * 70)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Нормализация имён папок фотоархива к формату YYYYMMDD_CamelCaseName."
    )
    parser.add_argument(
        "-p", "--path",
        default="/home/ubuntu_admin/archive/custom/Themes",
        help="Путь к директории с папками архива (по умолчанию: %(default)s)"
    )
    parser.add_argument(
        "-l", "--log-file",
        default=None,
        help="Путь к файлу для записи подробного лога (например: ./rename.log)"
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Применить переименование на диске. Без этого флага скрипт работает в режиме предпросмотра (dry-run)."
    )
    parser.add_argument(
        "--keep-old-dates",
        action="store_true",
        help="Не удалять старые цифры дат из исходного названия папки."
    )
    parser.add_argument(
        "--use-exif",
        action="store_true",
        help="Извлекать дату съёмки из EXIF-метаданных изображений (требуется Pillow). По умолчанию используются только даты файловой системы."
    )
    parser.add_argument(
        "--ignore",
        nargs="*",
        default=list(DEFAULT_IGNORE),
        help="Список имён папок-исключений через пробел (по умолчанию: Print Relex)"
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    app_logger = setup_logger(args.log_file)
    normalize_directory(
        base_path=args.path,
        apply_changes=args.apply,
        keep_old_dates=args.keep_old_dates,
        use_exif=args.use_exif,
        ignore_folders=set(args.ignore),
        logger=app_logger
    )
