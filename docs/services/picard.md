# Настройка MusicBrainz Picard и Lyrion Music Server для классической музыки (Docker / Ubuntu Server)

Данная инструкция дополняет основную конфигурацию домашнего сервера (`VM 101 — Ubuntu Server 192.168.89.203`) и обеспечивает развертывание теггера **MusicBrainz Picard** и медиасервера **Lyrion Music Server (LMS 9.0+)** с корректным разграничением прав доступа (`media_admin` для записи и `media_reader` для чтения).

---

## 1. Развертывание контейнеров в Docker

Выделите IP-адреса и запустите контейнеры по [инструкции Docker Compose](compose.md). После настройки DNS откройте `http://picard.ocean.home.arpa/`. Серверные настройки описаны в [инструкции Lyrion](lyrion.md).

---

## 2. Настройка MusicBrainz Picard под Lyrion 9.0+

Начиная с версии 9.0, Lyrion имеет нативную поддержку классической музыки и использует следующие теги:
* `COMPOSER` — композитор (группировка в разделе *Композиторы*).
* `WORK` — название крупного произведения целиком (объединяет все части в единый блок внутри альбома).
* `TITLE` — название конкретной части (например, *I. Allegro con brio*).
* `CONDUCTOR` — дирижер.
* `ARTIST` / `ALBUMARTIST` — солисты и оркестр (сохраняются без подмены на композитора).

### Шаг 1. Плагины и обложки
1. Откройте **Options -> Options... -> Plugins**, установите и включите плагин **Classical Extras**. В его настройках активируйте заполнение тегов произведения и частей (*Populate Work & Movement tags*).
2. Перейдите в **Options -> Options... -> Cover Art**:
   * Включите **Save cover images as separate files** и укажите имя файла `cover` (сохраняет `cover.jpg` рядом с треками — стандартный формат для Lyrion).

### Шаг 2. Скрипт переименования файлов (File Naming Script)
Откройте **Options -> Options... -> File Naming**:
1. Включите **Move files when saving** и укажите целевой каталог: `/storage/Music`.
2. Включите **Rename files when saving**.
3. Нажмите **Edit file naming script...** и вставьте скрипт:

```text
$noop(--- Корневая папка: Композитор, иначе Исполнитель альбома ---)
$set(_root_artist,$if2(%composer%,%albumartist%,%artist%,Unknown Composer))
$set(_root_artist,$rreplace(%_root_artist%,[\\/:*?"<>|],_))

$noop(--- Папка альбома: Альбом [Дирижер/Исполнитель] (Год) ---)
$set(_album_folder,$if2(%album%,Unknown Album))
$set(_performer,$if(%conductor%,%conductor%,%albumartist%))
$if($and(%_performer%,$ne(%_performer%,%_root_artist%)),
    $set(_album_folder,%_album_folder% [%_performer%])
)
$if(%date%,$set(_album_folder,%_album_folder% \($left(%date%,4)\)))
$set(_album_folder,$rreplace(%_album_folder%,[\\/:*?"<>|],_))

$noop(--- Имя файла: Диск-Трек. Произведение - Часть ---)
$set(_disc_track,$if($gt(%totaldiscs%,1),$num(%discnumber%,2)-,)$num(%tracknumber%,2))
$set(_track_title,$if($and(%work%,$ne(%work%,%title%)),%work% - %title%,%title%))
$set(_track_title,$rreplace(%_track_title%,[\\/:*?"<>|],_))

%_root_artist%/%_album_folder%/%_disc_track%. %_track_title%
```

### Шаг 3. Скрипт нормализации тегов (Tagging Script)
Откройте **Options -> Options... -> Scripting**, нажмите **Add new script**, назовите его `Classical for Lyrion` и вставьте скрипт (очищает `TITLE` от дублирования названия произведения, если оно уже записано в тег `WORK`):

```text
$noop(--- Если заполнено поле WORK и TITLE начинается с него, оставляем в TITLE только название части ---)
$if($and(%work%,%title%,$startswith(%title%,%work%)),
    $set(_part,$substr(%title%,$len(%work%)))
    $set(title,$rreplace(%_part%,^[:\\s\\-–—]+,))
)

$noop(--- Передаем сортировку композитора и дирижера для корректного алфавитного списка в LMS ---)
$if(%composersort%,$set(composersort,%composersort%))
$if(%conductorsort%,$set(conductorsort,%conductorsort%))
```

---

## 3. Базовая настройка Lyrion Music Server (`http://lyrion.ocean.home.arpa`)

1. **Основные настройки (Settings -> Basic Settings):**
   * Папка медиатеки (*Media Folders*): `/music`
   * Папка плейлистов (*Playlists Folder*): `/playlist`
2. **Настройки классики (Settings -> My Music):**
   * Включите группировку произведений по тегу `WORK` (*Group Classical Works*).
   * Отметьте отображение ролей **Композиторы (Composers)** и **Дирижеры (Conductors)** в главном меню.
3. **Современный интерфейс (Settings -> Manage Plugins):**
   * Установите плагин **Material Skin** и перезапустите сервер по запросу. После активации современный адаптивный интерфейс (включая мобильную версию) станет доступен по адресу `http://lyrion.ocean.home.arpa/material`.

## Теги классической музыки

| Тег | Что писать (правильно) | Почему так нужно для Lyrion |
|---|---|---|
| **Composer** | `Ludwig van Beethoven` | Выводит автора в заголовке произведения (например: *Ludwig van Beethoven • Symphony no. 1...*). |
| **Conductor** | `Otmar Suitner` | Создает отдельную роль «Дирижер» в поиске и в карточке трека. |
| **Band / Ensemble** *(или Orchestra)* | `Staatskapelle Berlin` | Создает отдельную роль «Оркестр / Ансамбль». В MusicBrainz Picard это поле `ensemble` или `performer:orchestra`. |
| **Artist** *(Track Artist)* | **Только солисты** *(если есть)*, либо **оставить оркестр** `Staatskapelle Berlin` *(если убрать его из Band)* | **Главная причина дубля:** когда оркестр и дирижер записаны одновременно *и* в `Artist`, *и* в `Conductor`/`Ensemble`, Lyrion склеивает их дважды. |
| **Album Artist** | `Otmar Suitner; Staatskapelle Berlin` *(или только дирижер / оркестр)* | Используется только для группировки всего бокс-сета в списке альбомов. |

## Проверка после тегирования

В Picard включите **Use track relationships** и **Use release relationships**. Если используете плагин **Simple Classical**, проверьте его пресет `Portable (default)`. Перед сохранением проверьте поля `composer`, `work`, `movement`, `movementnumber` и `genre`. После сохранения пересканируйте библиотеку Lyrion.

[Пример проекта Picard для полного собрания симфоний Шостаковича](../../picard/Shostakovich%20-%20Complete%20Symphonies.mbps.gz).
