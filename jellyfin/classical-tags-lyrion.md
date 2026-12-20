# Схема тегов для классической музыки в Lyrion Music Server

| Тег | Что писать (правильно) | Почему так нужно для Lyrion |
|---|---|---|
| **Composer** | `Ludwig van Beethoven` | Выводит автора в заголовке произведения (например: *Ludwig van Beethoven • Symphony no. 1...*). |
| **Conductor** | `Otmar Suitner` | Создает отдельную роль «Дирижер» в поиске и в карточке трека. |
| **Band / Ensemble** *(или Orchestra)* | `Staatskapelle Berlin` | Создает отдельную роль «Оркестр / Ансамбль». В MusicBrainz Picard это поле `ensemble` или `performer:orchestra`. |
| **Artist** *(Track Artist)* | **Только солисты** *(если есть)*, либо **оставить оркестр** `Staatskapelle Berlin` *(если убрать его из Band)* | **Главная причина дубля:** когда оркестр и дирижер записаны одновременно *и* в `Artist`, *и* в `Conductor`/`Ensemble`, Lyrion склеивает их дважды. |
| **Album Artist** | `Otmar Suitner; Staatskapelle Berlin` *(или только дирижер / оркестр)* | Используется только для группировки всего бокс-сета в списке альбомов. |
