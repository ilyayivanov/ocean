# Руководство по восстановлению данных из образа `.img.zst` в ZFS-датасет TrueNAS (`safe/archive`)

Данная инструкция описывает процесс переноса данных со внешнего USB-накопителя, содержащего сжатый образ диска (`.img.zst`), в новый ZFS-датасет `/mnt/safe/archive` на сервере TrueNAS (`VM 100`) через виртуальную машину Ubuntu Server (`VM 101`).

Все перенесённые директории и файлы автоматически получают владельца **`arhive_admin` (`UID=1100`)**, группу **`archive_reader` (`GID=1101`)** и права доступа **`750`** (папки `rwxr-x---`, файлы `rw-r-----`).

> **Архитектурный принцип:** на NFS-шаре сохраняется строгая изоляция прав (`750` и стандартный `root_squash` без `Maproot`). Для постоянного чтения файлов из датасета рабочие пользователи Ubuntu включаются в группу `archive_reader` (`GID=1101`), а монтирование распакованных образов `.img` выполняется без повышения прав до `root` (через `udisksctl` поверх NFS или через iSCSI для больших образов).

---

## Шаг 1. Настройка NFS-шары в TrueNAS (`VM 100`)

1. Откройте веб-интерфейс TrueNAS (`https://192.168.89.202`).
2. Перейдите в **Shares** -> **UNIX (NFS) Shares** -> **Add**.
3. Укажите параметры общей папки:
   * **Path:** `/mnt/safe/archive`
   * **Networks:** `192.168.89.0/24`
   * *(Поля `Maproot User` и `Maproot Group` оставляйте пустыми для сохранения безопасности).*
4. Нажмите **Save**.

---

## Шаг 2. Проброс внешнего USB-диска в Ubuntu Server (`VM 101`)

1. Подключите внешний USB-диск в свободный порт USB 3.0 материнской платы сервера.
2. В веб-интерфейсе Proxmox (`https://192.168.89.201:8006`) выберите виртуальную машину **101 (`ubuntu-docker`)** -> **Hardware**.
3. Нажмите **Add** -> **USB Device**.
4. Выберите **Use USB Vendor/Device ID**, найдите в списке ваш внешний накопитель, установите галочку **Use USB3** и нажмите **Add**.

---

## Шаг 3. Подготовка окружения, прав и монтирование разделов в Ubuntu (`VM 101`)

Подключитесь к виртуальной машине Ubuntu по SSH:
```bash
ssh имя_пользователя@192.168.89.203
```

1. **Установите необходимые утилиты (`zstd`, `pv`, `rsync`, `tmux`, `udisks2`):**
   ```bash
   sudo apt update && sudo apt install -y zstd pv rsync tmux udisks2
   ```
   *(Утилита `tmux` защитит длительную распаковку от прерывания при разрыве SSH-соединения, а `udisks2` позволит штатно монтировать образы `.img` от имени обычного пользователя без обхода `root_squash`).*

2. **Создайте локального пользователя, группу и добавьте в неё вашего рабочего пользователя:**
   ```bash
   sudo groupadd -g 1101 archive_reader
   sudo useradd -u 1100 -g 1101 -s /usr/sbin/nologin -M arhive_admin
   sudo usermod -aG archive_reader $USER
   ```
   Примените новую группу в текущей сессии (или переподключитесь по SSH):
   ```bash
   newgrp archive_reader
   ```
   *(Теперь ваш пользователь имеет постоянный доступ на чтение ко всем папкам и файлам внутри `/mnt/nas/archive` в рамках прав `750`).*

3. **Смонтируйте датасет `safe/archive` из TrueNAS по NFS:**
   ```bash
   sudo mkdir -p /mnt/nas/archive
   sudo mount -t nfs 192.168.89.202:/mnt/safe/archive /mnt/nas/archive
   ```
   *(Для постоянного монтирования добавьте в `/etc/fstab` строку: `192.168.89.202:/mnt/safe/archive /mnt/nas/archive nfs defaults,_netdev,x-systemd.automount,x-systemd.idle-timeout=60 0 0`).*

4. **Определите имя устройства внешнего USB-диска:**
   ```bash
   lsblk -f
   ```
   Найдите раздел вашего внешнего диска (например, `/dev/sdb1` с файловой системой `ntfs`).

5. **Смонтируйте внешний USB-диск с использованием ядерного драйвера `ntfs3`:**
   ```bash
   sudo mkdir -p /mnt/usb
   sudo mount -t ntfs3 -o ro,noatime /dev/sdb1 /mnt/usb
   ```
   Убедитесь, что задействован быстрый драйвер ядра `ntfs3`:
   ```bash
   findmnt -n -o FSTYPE /mnt/usb
   ```

---

## Шаг 4. Распаковка `.img.zst` в фоновой сессии `tmux`

1. **Запустите фоновую терминальную сессию `tmux`:**
   ```bash
   tmux new -s restore
   ```
   *(При обрыве связи вернитесь в сессию командой `tmux attach -t restore`).*

2. **Распакуйте образ `.img.zst` в многопоточном режиме (`-T0`):**
   * Выберите вариант в зависимости от размера распакованного образа:

   **Вариант А — распаковка на локальный SSD Ubuntu в `/tmp` (для небольших образов):**
   ```bash
   pv -pterb /mnt/usb/путь_к_файлу/имя_архива.img.zst | zstd -d -T0 --no-progress -o /tmp/disk.img
   ```

   **Вариант Б — распаковка во временную папку на пуле TrueNAS (для образов в сотни гигабайт и терабайты):**
   ```bash
   sudo -u \#1100 -g \#1101 mkdir -p /mnt/nas/archive/tmp_img
   sudo -v && pv -pterb /mnt/usb/путь_к_файлу/имя_архива.img.zst | sudo -u \#1100 -g \#1101 zstd -d -T0 --no-progress -o /mnt/nas/archive/tmp_img/disk.img
   ```

---

## Шаг 5. Подключение образа `.img` и монтирование раздела с данными

Выберите способ подключения в зависимости от сценария использования:

### Способ 1. Штатное подключение через `udisksctl` поверх NFS (рекомендуемый без изменения настроек TrueNAS)

Утилита `udisksctl` открывает файл от имени вашего пользователя (состоящего в группе `archive_reader` с `GID=1101`) и передаёт файловый дескриптор ядру. Это штатно решает проблему `Permission denied` при включённом `root_squash`.

1. **Подключите образ как loop-устройство в режиме «только для чтения» (выполнять без `sudo`):**
   ```bash
   udisksctl loop-setup -r -f /mnt/nas/archive/tmp_img/disk.img
   ```
   *(Для Варианта А укажите путь `/tmp/disk.img`).*
   Команда выведет имя созданного устройства, например: `Mapped file ... as /dev/loop0.`

2. **Посмотрите разделы внутри образа и смонтируйте нужный раздел через `ntfs3`:**
   ```bash
   lsblk -f /dev/loop0
   sudo mkdir -p /mnt/old_hdd
   sudo mount -t ntfs3 -o ro,noatime /dev/loop0p2 /mnt/old_hdd
   ```
   *(Для разделов `ext4` используйте `sudo mount -o ro,noatime /dev/loop0p2 /mnt/old_hdd`).*

3. **Проверьте содержимое:**
   ```bash
   ls -la /mnt/old_hdd
   ```

---

### Способ 2. Подключение через iSCSI (для постоянной работы с многотерабайтными образами как с локальными дисками)

Если вы регулярно подключаете образы размером в несколько терабайт и хотите избежать накладных расходов NFS при чтении блочных данных:

1. **В TrueNAS (`VM 100`):**
   * Перейдите в **Shares** -> **Block Shares (iSCSI)** -> **Portals** -> **Add**, укажите IP `192.168.89.202` и сохраните.
   * Во вкладке **Initiators Groups** -> **Add** разрешите сеть `192.168.89.0/24`.
   * Во вкладке **Targets** -> **Add** создайте таргет (например, `archive-images`), выбрав созданные Portal и Initiator Group.
   * Во вкладке **Extents** -> **Add** выберите **Extent Type: `File`**, укажите путь `/mnt/safe/archive/tmp_img/disk.img` и поставьте галочку **Read-only**.
   * Во вкладке **Associated Targets** -> **Add** свяжите созданный Target и Extent.
   * Включите службу **iSCSI** в **System Settings** -> **Services**.

2. **В Ubuntu (`VM 101`):**
   ```bash
   sudo apt install -y open-iscsi
   sudo iscsiadm -m discovery -t sendtargets -p 192.168.89.202
   sudo iscsiadm -m node --login
   ```
   Новый диск появится в системе как `/dev/sdX` (проверьте через `lsblk -f`), после чего смонтируйте его раздел:
   ```bash
   sudo mkdir -p /mnt/old_hdd
   sudo mount -t ntfs3 -o ro,noatime /dev/sdc1 /mnt/old_hdd
   ```

---

## Шаг 6. Копирование файлов в `archive` с назначением прав `750`

Запустите `rsync` с переопределением владельца (`--chown=1100:1101`) и прав доступа (`--chmod=Du=rwx,Dg=rx,Do=,Fu=rw,Fg=r,Fo=`, что соответствует `750` для папок и `640` для файлов).

> **Важно:** поскольку на NFS-шаре отключён `Maproot`, запись в `/mnt/nas/archive/` должна выполняться от имени владельца датасета (`UID=1100`, `GID=1101`):

```bash
sudo -u \#1100 -g \#1101 rsync -rtv --progress   --chmod=Du=rwx,Dg=rx,Do=,Fu=rw,Fg=r,Fo=   /mnt/old_hdd/ /mnt/nas/archive/
```
*(Закрывающий слэш `/` в конце `/mnt/old_hdd/` обязателен, чтобы перенести содержимое корня диска напрямую в `/mnt/nas/archive/`, а не создавать подпапку `old_hdd`).*

---

## Шаг 7. Очистка временных файлов и отключение дисков

После завершения переноса и проверки наличия файлов в `/mnt/nas/archive` аккуратно размонтируйте устройства и удалите временный файл `.img`:

* **Если использовался `udisksctl` (Способ 1):**
  ```bash
  sudo umount /mnt/old_hdd
  udisksctl loop-delete -b /dev/loop0
  sudo -u \#1100 -g \#1101 rm -rf /mnt/nas/archive/tmp_img   # Или rm -f /tmp/disk.img для Варианта А
  ```

* **Если использовался iSCSI (Способ 2):**
  ```bash
  sudo umount /mnt/old_hdd
  sudo iscsiadm -m node --logout
  ```
  *(После этого удалите Extent в веб-интерфейсе TrueNAS и выполните `sudo -u \#1100 -g \#1101 rm -rf /mnt/nas/archive/tmp_img`).*

* **Отключение USB-накопителя (NFS-шару `/mnt/nas/archive` можно оставить смонтированной для дальнейшего чтения):**
  ```bash
  sudo umount /mnt/usb
  ```

1. Завершите сессию `tmux`, введя `exit`.
2. В веб-интерфейсе Proxmox (`101 (ubuntu-docker)` -> **Hardware**) выделите добавленный **USB Device**, нажмите **Remove** и физически отключите внешний диск.
