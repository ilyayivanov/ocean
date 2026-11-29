# Посекторный backup HDD в образ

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

# Монтирование готового образа

```bash
sudo mount -t ntfs3 -o ro,loop,uid=1000,gid=1000 /mnt/nas/backup/ST4000VN008-2DR166/disk_sdb2.img /mnt/st_desktop_hdd
```