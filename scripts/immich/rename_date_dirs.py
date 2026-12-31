#!/usr/bin/env python3
"""
Скрипт для поиска поддиректорий, содержащих дату в формате YYYY-MM-DD,
и переименования их в формат YYYYMMDD с поддержкой логирования и режима dry-run.
"""

import argparse
import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path


DATE_PATTERN = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def is_valid_date(year: str, month: str, day: str) -> bool:
    """Проверяет, является ли найденная последовательность корректной календарной датой."""
    try:
        datetime.strptime(f"{year}-{month}-{day}", "%Y-%m-%d")
        return True
    except ValueError:
        return False


def replace_date_format(name: str) -> str:
    """Заменяет все валидные даты формата YYYY-MM-DD в строке на YYYYMMDD."""
    def _replacer(match: re.Match) -> str:
        year, month, day = match.groups()
        if is_valid_date(year, month, day):
            return f"{year}{month}{day}"
        return match.group(0)

    return DATE_PATTERN.sub(_replacer, name)


def setup_logger(log_file: str) -> logging.Logger:
    """Настраивает вывод подробных логов в файл и консоль с разделением уровней."""
    logger = logging.getLogger("rename_dirs")
    logger.setLevel(logging.DEBUG)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger


def process_directories(target_dir: Path, dry_run: bool, recursive: bool, logger: logging.Logger) -> None:
    """Обходит поддиректории и выполняет переименование."""
    mode_label = "[DRY-RUN] " if dry_run else ""
    logger.info(f"{mode_label}Запуск обработки директории: {target_dir}")

    success_count = 0
    error_count = 0
    skipped_count = 0

    # При рекурсивном обходе используем topdown=False, чтобы сначала переименовывать
    # глубоко вложенные папки, не ломая пути к ним при подъёме вверх.
    if recursive:
        dir_paths = []
        for root, dirs, _ in os.walk(target_dir, topdown=False):
            for d in dirs:
                dir_paths.append(Path(root) / d)
    else:
        try:
            dir_paths = [p for p in target_dir.iterdir() if p.is_dir()]
        except PermissionError as exc:
            logger.error(f"STATUS=ERROR | Нет прав на чтение директории {target_dir}: {exc}")
            return

    for current_path in dir_paths:
        old_name = current_path.name
        new_name = replace_date_format(old_name)

        if old_name == new_name:
            skipped_count += 1
            logger.debug(f"STATUS=SKIPPED | Без изменений: '{current_path}'")
            continue

        new_path = current_path.with_name(new_name)

        if new_path.exists():
            error_count += 1
            logger.error(
                f"STATUS=ERROR | Целевая директория уже существует: "
                f"'{current_path}' -> '{new_path}'"
            )
            continue

        if dry_run:
            success_count += 1
            logger.info(
                f"STATUS=SUCCESS (DRY-RUN) | Будет переименовано: "
                f"'{current_path}' -> '{new_path}'"
            )
        else:
            try:
                current_path.rename(new_path)
                success_count += 1
                logger.info(
                    f"STATUS=SUCCESS | Переименовано: "
                    f"'{current_path}' -> '{new_path}'"
                )
            except PermissionError as exc:
                error_count += 1
                logger.error(
                    f"STATUS=ERROR | Ошибка доступа при переименовании "
                    f"'{current_path}' -> '{new_path}': {exc}"
                )
            except OSError as exc:
                error_count += 1
                logger.error(
                    f"STATUS=ERROR | Системная ошибка при переименовании "
                    f"'{current_path}' -> '{new_path}': {exc}"
                )

    logger.info(
        f"{mode_label}Завершено. Успешно: {success_count}, Ошибок: {error_count}, Пропущено: {skipped_count}"
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Переименование поддиректорий с заменой формата даты YYYY-MM-DD на YYYYMMDD."
    )
    parser.add_argument(
        "directory",
        type=str,
        help="Путь к целевой директории на сервере."
    )
    parser.add_argument(
        "-l", "--log-file",
        type=str,
        default="rename_dirs.log",
        help="Путь к файлу логов (по умолчанию: rename_dirs.log)."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Тестовый запуск без реального переименования директорий."
    )
    parser.add_argument(
        "-r", "--recursive",
        action="store_true",
        help="Рекурсивный поиск по всем вложенным поддиректориям."
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    target_dir = Path(args.directory).resolve()

    if not target_dir.exists():
        print(f"Ошибка: директория '{target_dir}' не существует.", file=sys.stderr)
        sys.exit(1)

    if not target_dir.is_dir():
        print(f"Ошибка: путь '{target_dir}' не является директорией.", file=sys.stderr)
        sys.exit(1)

    logger = setup_logger(args.log_file)
    process_directories(
        target_dir=target_dir,
        dry_run=args.dry_run,
        recursive=args.recursive,
        logger=logger
    )


if __name__ == "__main__":
    main()
