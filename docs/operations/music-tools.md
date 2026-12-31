# Подготовка аудиотеки для Lyrion

Утилиты запускаются из корня репозитория на Ubuntu VM 101 с Python 3 от имени пользователя с правом записи в медиатеку. Сверьте регистр каталога музыки на NAS и сначала запустите предпросмотр на одном альбоме.

| Утилита | Форматы и зависимости | Пример предпросмотра |
| --- | --- | --- |
| [cue_splitter_ffmpeg.py](../../scripts/music/cue_splitter_ffmpeg.py) | Образы CUE с FLAC, APE или WV. Нужны `ffmpeg` и `ffprobe` | `python3 scripts/music/cue_splitter_ffmpeg.py "/mnt/nas/media/music/Альбом" --dry-run` |
| [sacd_split.py](../../scripts/music/sacd_split.py) | SACD ISO в DSF. Нужен `sacd_extract`. Для многоканального слоя используйте `--mch` | `python3 scripts/music/sacd_split.py "/mnt/nas/media/music/Альбом" --dry-run` |

Для нарезки уберите `--dry-run`. Проверьте созданные треки и теги перед отдельным запуском очистки `--clean-backups`. Для предварительного просмотра очистки совместите этот флаг с `--dry-run`. Затем [заполните теги в Picard](../services/picard.md) и пересканируйте библиотеку в Lyrion.
