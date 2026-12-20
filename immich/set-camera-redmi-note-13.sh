#!/bin/bash

if ! command -v exiftool &> /dev/null; then
  echo "Ошибка: утилита 'exiftool' не установлена."
  echo "Установите её командой: sudo apt update && sudo apt install -y libimage-exiftool-perl"
  exit 1
fi

if [ -z "$1" ]; then
  echo "Ошибка: не указана целевая директория."
  echo "Использование: $0 <путь_к_папке>"
  exit 1
fi

TARGET_DIR="$1"

if [ ! -d "$TARGET_DIR" ]; then
  echo "Ошибка: директория '$TARGET_DIR' не существует."
  exit 1
fi

sudo -u archive_admin exiftool \
  -ext mp4 -ext mov \
  -Keys:Make="Xiaomi" \
  -QuickTime:Make="Xiaomi" \
  -AndroidMake="Xiaomi" \
  -Keys:Model="23090RA98G" \
  -QuickTime:Model="23090RA98G" \
  -AndroidModel="23090RA98G" \
  -overwrite_original \
  "$TARGET_DIR"
