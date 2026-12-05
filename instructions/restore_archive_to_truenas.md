# Руководство по восстановлению данных из образа `.img.zst` в ZFS-датасет TrueNAS (`safe/archive`)

Данная инструкция описывает процесс переноса данных со внешнего USB-накопителя, содержащего сжатый образ диска (`.img.zst`), в новый ZFS-датасет `/mnt/safe/archive` на сервере TrueNAS (`VM 100`) через виртуальную машину Ubuntu Server (`VM 101`).

Все перенесённые директории и файлы автоматически получают владельца **`arhive_admin` (`UID=1100`)**, группу **`archive_reader` (`GID=1101`)** и права доступа **`750`** (папки `rwxr-x---`, файлы `rw-r-----`).

---

## Шаг 1. Настройка NFS-шары в TrueNAS (`VM 100`)

1. Откройте веб-интерфейс TrueNAS (`https://192.168.89.202`).
2. Перейдите в **Shares** -> **UNIX (NFS) Shares** -> **Add**.
3. Укажите параметры общей папки:
   * **Path:** `/mnt/safe/archive`
   * **Networks:** `192.168.89.0/24`
4. Нажмите **Save**.

---

## Шаг 2. Проброс внешнего USB-диска в Ubuntu Server (`VM 101`)

1. Подключите внешний USB-диск в свободный порт USB 3.0 материнской платы сервера.
2. В веб-интерфейсе Proxmox (`https://192.168.89.201:8006`) выберите виртуальную машину **101 (`ubuntu-docker`)** -> **Hardware**.
3. Нажмите **Add** -> **USB Device**.
4. Выберите **Use USB Vendor/Device ID**, найдите в списке ваш внешний накопитель, установите галочку **Use USB3** и нажмите **Add**.

---

## Шаг 3. Подготовка окружения и монтирование разделов в Ubuntu (`VM 101`)

Подключитесь к виртуальной машине Ubuntu по SSH:
```bash
ssh имя_пользователя@192.168.89.203
```

1. **Установите необходимые утилиты (`zstd`, `pv`, `rsync`, `tmux`):**
   ```bash
   sudo apt update && sudo apt install -y zstd pv rsync tmux
   ```
   *(Утилита `tmux` защитит длительную распаковку от прерывания при случайном разрыве SSH-соединения или переходе ПК в спящий режим).*

2. **Создайте локального пользователя и группу для корректного отображения прав:**
   ```bash
   sudo groupadd -g 1101 archive_reader
   sudo useradd -u 1100 -g 1101 -s /usr/sbin/nologin -M arhive_admin
   ```

3. **Смонтируйте датасет `safe/archive` из TrueNAS по NFS:**
   ```bash
   sudo mkdir -p /mnt/nas/archive
   sudo mount -t nfs 192.168.89.202:/mnt/safe/archive /mnt/nas/archive
   ```
   *(Примечание: если датасет нужен в Ubuntu постоянно, добавьте строку `192.168.89.202:/mnt/safe/archive /mnt/nas/archive nfs defaults,_netdev,x-systemd.automount,x-systemd.idle-timeout=60 0 0` в `/etc/fstab`).*

4. **Определите имя устройства внешнего USB-диска:**
   ```bash
   lsblk -f
   ```
   Найдите раздел вашего внешнего диска (например, `/dev/sdb1` с файловой системой `ntfs`).

5. **Смонтируйте внешний USB-диск с использованием ядерного драйвера `ntfs3` (для максимальной скорости чтения):**
   ```bash
   sudo mkdir -p /mnt/usb
   sudo mount -t ntfs3 -o ro,noatime /dev/sdb1 /mnt/usb
   ```
   Убедитесь, что задействован именно быстрый драйвер ядра `ntfs3` (а не FUSE `ntfs-3g`):
   ```bash
   findmnt -n -o FSTYPE /mnt/usb
   ```
   *(Вывод должен показать `ntfs3`).*

---

## Шаг 4. Распаковка `.img.zst` в фоновой сессии `tmux` и монтирование образа

1. **Запустите фоновую терминальную сессию `tmux`:**
   ```bash
   tmux new -s restore
   ```
   *(Если связь с сервером оборвётся во время распаковки, после повторного входа по SSH вернитесь в сессию командой `tmux attach -t restore`).*

2. **Распакуйте образ `.img.zst` в многопоточном режиме (`-T0`) с чистым индикатором прогресса (`pv`):**
   * Выберите вариант в зависимости от размера распакованного образа:

   **Вариант А — распаковка на локальный SSD Ubuntu в `/tmp` (если размер `.img` помещается на системный диск):**
   ```bash
   sudo -v && pv -pterb /mnt/usb/путь_к_файлу/имя_архива.img.zst | zstd -d -T0 --no-progress -o /tmp/disk.img
   ```

   **Вариант Б — распаковка во временную папку на пуле TrueNAS (для больших образов размером в сотни гигабайт или терабайты):**
   ```bash
   sudo -u \#1100 -g \#1101 mkdir -p /mnt/nas/archive/tmp_img
   sudo -v && pv -pterb /mnt/usb/путь_к_файлу/имя_архива.img.zst | sudo -u \#1100 -g \#1101 zstd -d -T0 --no-progress -o /mnt/nas/archive/tmp_img/disk.img
   ```
   *(Примечание: команда `sudo -v` заранее обновляет сессию `sudo`, чтобы пароль запрашивался один раз, а флаг `--no-progress` у `zstd` предотвращает наложение текста поверх прогресс-бара `pv`).*

3. **Подключите распакованный образ `.img` как виртуальное блочное устройство (`loop`):**
   ```bash
   sudo losetup -fP --show /mnt/nas/archive/tmp_img/disk.img
   ```
   *(Для Варианта А укажите путь `/tmp/disk.img`).*
   Команда выведет имя созданного устройства, например `/dev/loop0`.

4. **Посмотрите разделы внутри образа и смонтируйте раздел с данными:**
   ```bash
   lsblk -f /dev/loop0
   ```
   Смонтируйте нужный раздел (например, `/dev/loop0p1` или `/dev/loop0p2`). Если внутри образа файловая система NTFS, также используйте драйвер `ntfs3`:
   ```bash
   sudo mkdir -p /mnt/old_hdd
   sudo mount -t ntfs3 -o ro,noatime /dev/loop0p2 /mnt/old_hdd
   ```
   *(Для разделов `ext4` используйте `sudo mount -o ro,noatime /dev/loop0p2 /mnt/old_hdd`).*
   Проверьте содержимое:
   ```bash
   ls -la /mnt/old_hdd
   ```

---

## Шаг 5. Копирование файлов в `archive` с назначением прав `750`

Запустите `rsync` с переопределением владельца (`--chown=1100:1101`) и прав доступа (`--chmod=Du=rwx,Dg=rx,Do=,Fu=rw,Fg=r,Fo=`, что соответствует `750` для папок и `640` для файлов):

```bash
sudo rsync -rtv --progress \
  --chown=1100:1101 \
  --chmod=Du=rwx,Dg=rx,Do=,Fu=rw,Fg=r,Fo= \
  /mnt/old_hdd/ /mnt/nas/archive/
```
*(Важно: закрывающий слэш `/` в конце `/mnt/old_hdd/` обязателен, чтобы перенести содержимое корня диска напрямую в `/mnt/nas/archive/`, а не создавать лишнюю подпапку `old_hdd`).*

---

## Шаг 6. Очистка временных файлов и отключение дисков

После завершения переноса и проверки наличия файлов в `/mnt/nas/archive` аккуратно размонтируйте все устройства и удалите временный файл `.img`:

```bash
sudo umount /mnt/old_hdd
sudo losetup -d /dev/loop0
sudo rm -rf /mnt/nas/archive/tmp_img   # Или rm -f /tmp/disk.img для Варианта А
sudo umount /mnt/usb
sudo umount /mnt/nas/archive
```

1. Завершите сессию `tmux`, введя `exit`.
2. В веб-интерфейсе Proxmox (`101 (ubuntu-docker)` -> **Hardware**) выделите добавленный **USB Device**, нажмите **Remove** и физически отключите внешний диск.
