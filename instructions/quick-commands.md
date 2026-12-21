# Посекторный backup st_desktop_hdd в образ

Первый проход:

```bash
ddrescue -d -r0 -n -b /dev/sdb2 /mnt/nas/backup/ST4000VN008-2DR166/disk_sdb2.img /mnt/nas/backup/ST4000VN008-2DR166/disk_sdb2.map
```

Второй проход:

```bash
ddrescue -d -r3 -b 4096 /dev/sdb2 /mnt/nas/backup/ST4000VN008-2DR166/disk_sdb2.img /mnt/nas/backup/ST4000VN008-2DR166/disk_sdb2.map
```

Третий проход со сбросом кеша контроллера:

```bash
ddrescue -d -O -r3 -b 4096 /dev/sdb2 /mnt/nas/backup/ST4000VN008-2DR166/disk_sdb2.img /mnt/nas/backup/ST4000VN008-2DR166/disk_sdb2.map
```

Монтирование готового образа:

```bash
sudo mount -t ntfs3 -o ro,loop,uid=1000,gid=1000 /mnt/nas/backup/ST4000VN008-2DR166/disk_sdb2.img /mnt/st_desktop_hdd
```

Backup сжатого образа на внешний HDD:
```bash
pv /mnt/nas/backup/ST4000VN008-2DR166/disk_sdb2.img | zstd -T0 -3 -o /mnt/sphere_02/backup/ST4000VN008-2DR166/disk_sdb2.img.zst
```

# Посекторный backup wd_desktop_hdd в образ

Первый проход:

```bash
ddrescue -d -r0 -n -b 4096 /dev/sdc2 /mnt/nas/backup/WD10EALX-609BA0/disk_sdc2.img /mnt/nas/backup/WD10EALX-609BA0/disk_sdc2.map
```

# Просмотр всех примонтированных дисков и сетевых папок

```bash
findmnt --real
```
# Распаковка архива

```bash
sudo -v && pv -pterb /mnt/sphere_02/backup/ST4000VN008-2DR166/disk_sdb2.img.zst | sudo -u \#1100 -g \#1101 zstd -d -T0 --no-progress -o /mnt/nas/archive/st_img/disk_sdb2.img
```

# Безопасное отключение HDD

```bash
udisksctl power-off -b /dev/sdX
```

# SMART test

```bash
sudo smartctl -x /dev/sdX
```

# Копирование большого файла с указанием прогресса

```bash
rsync -ahP --info=progress2 disk.img /mnt/usb_hdd/backup/WD10EALX-609BA0/
```

# Копирование содержимого диска из образа

```bash
sudo mount -t ntfs3 -o loop,ro /mnt/usb_hdd/backup/WD10EALX-609BA0/disk.img /mnt/wd_desktop_hdd_img/
tar -C /mnt/old_disk -cf - . | pv | tar -C /mnt/nas/media/wdrst --no-same-owner --no-same-permissions -xf -
chmod -R u=rwX,g=rX,o= /mnt/nas/media/wdrst
```
# Сгенерировать пару SSH-ключей

```bash
ssh-keygen -t ed25519 -C "ваш_email@example.com"
```

# Удалить учетные данные для сетевого размещения в Windows
```
Win + R
control /name Microsoft.CredentialManager
```