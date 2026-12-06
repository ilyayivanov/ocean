# Руководство по созданию пула `safe` и датасета `safe/archive` в TrueNAS

Данная инструкция составлена в едином стиле с основным руководством для вашей конфигурации (Proxmox VE `192.168.89.201`, TrueNAS `192.168.89.202`, Ubuntu Server `192.168.89.203`).

Поскольку встроенный SATA-контроллер материнской платы (`00:17.0`) уже проброшен напрямую в виртуальную машину TrueNAS (`VM 100`) через PCI Passthrough, новый жесткий диск, подключенный к любому свободному порту SATA материнской платы, автоматически определяется внутри TrueNAS без дополнительных настроек гипервизора.

---

## Этап 1. Подключение диска и создание ZFS-пула `safe`

1. **Подключите новый жесткий диск:**
   * Выключите сервер (через веб-интерфейс Proxmox: `ocean` -> **Shutdown**).
   * Подключите новый HDD к свободному порту SATA на материнской плате Gigabyte B760M DS3H DDR4 и подайте питание от БП.
   * Включите сервер. После загрузки Proxmox автоматически запустит TrueNAS (`VM 100`).

2. **Проверьте обнаружение диска в TrueNAS:**
   * Откройте веб-интерфейс TrueNAS (`https://truenas.ocean.home.arpa` или `https://192.168.89.202`).
   * Перейдите в раздел **Storage** -> **Disks** (в правом верхнем углу).
   * Убедитесь, что новый диск отображается в списке (например, `sdc` или `sdd`) со значением `Pool: N/A (Unused)`.

3. **Создайте ZFS-пул `safe`:**
   * Перейдите в раздел **Storage** -> нажмите **Create Pool**.
   * **Step 1 — General Info:**
     * *Name:* `safe`
     * *(Опционально)* при необходимости включите шифрование пула (**Encryption**), если архив содержит конфиденциальные данные. Нажмите **Next**.
   * **Step 2 — Data:**
     * *Layout:* выберите конфигурацию в зависимости от количества новых дисков:
       * `Stripe` — если добавляется **1 диск** (без избыточности, максимальный объем; важно иметь внешние резервные копии).
       * `Mirror` — если добавляются **2 диска** (зеркалирование, защита от выхода из строя 1 диска).
       * `RAIDZ1` — если добавляются **3 и более дисков** (защита от выхода из строя 1 диска).
     * В разделе **Disk Selection** выберите новый(е) диск(и) по объему/модели. Нажмите **Next**.
   * Пропустите остальные шаги (`Log`, `Spare`, `Cache`, `Metadata`, `Dedup`) нажатием **Next** -> на вкладке **Review** нажмите **Create Pool** и подтвердите стирание данных на выбранном диске.

---

## Этап 2. Создание групп и пользователей (`archive_admin` и `archive_reader`)

> **Важно об особенностях TrueNAS:** поле `GID` у уже созданной группы заблокировано от редактирования (*read-only*), поэтому **сначала создайте обе группы с точными `GID`**, а затем создайте пользователей и добавьте `archive_admin` в группу `archive_reader`.

1. **Создайте локальные группы:**
   * Перейдите в **Credentials** -> **Local Groups** -> **Add** и последовательно создайте две группы:
     * **Группа администраторов архива:**
       * *Name:* `archive_admin`
       * *GID:* `1100`
       * Нажмите **Save**.
     * **Группа читателей архива:**
       * *Name:* `archive_reader`
       * *GID:* `1101`
       * Нажмите **Save**.

2. **Создайте локальных пользователей:**
   * Перейдите в **Credentials** -> **Local Users** -> **Add**:
     * **Администратор архива (`archive_admin`):**
       * *Full Name:* `Archive Admin`
       * *Username:* `archive_admin`
       * *Password:* задайте надежный пароль и подтвердите его.
       * *UID:* `1100`
       * Снимите галочку **New Primary Group**.
       * *Primary Group:* выберите `archive_admin` (`1100`).
       * *Auxiliary Groups (дополнительные группы):* выберите **`archive_reader` (`1101`)** — таким образом пользователь `archive_admin` будет состоять в группе `archive_reader`.
       * *Samba Authentication:* оставьте включенной (потребуется для доступа к шаре по SMB с ПК/телефона).
       * Нажмите **Save**.
     * *(Опционально, если нужен отдельный аккаунт только для чтения)* **Читатель архива (`archive_reader`):**
       * *Full Name:* `Archive Reader`
       * *Username:* `archive_reader`
       * *Password:* задайте пароль (или включите *Disable Password*, если вход по SMB под этим пользователем не требуется).
       * *UID:* `1101`
       * Снимите галочку **New Primary Group**.
       * *Primary Group:* выберите `archive_reader` (`1101`).
       * Нажмите **Save**.

---

## Этап 3. Создание датасета `safe/archive` и настройка прав доступа `750`

1. **Создайте датасет `archive` в пуле `safe`:**
   * Перейдите в раздел **Datasets**, в дереве слева выделите пул **`safe`** и нажмите **Add Dataset**.
   * *Name:* `archive` (путь создастся автоматически: `/mnt/safe/archive`).
   * *Dataset Preset:* `Generic` (или `SMB`, если основной доступ будет с Windows/Android).
   * Нажмите **Save**.

2. **Настройте владельцев и права доступа `750`:**
   * Выделите созданный датасет **`safe/archive`**, прокрутите панель справа до блока **Permissions** и нажмите **Edit**.
   * *(Примечание: если открылся редактор ACL, нажмите кнопку **Strip ACL** или **Set Permissions** в режиме POSIX).*
   * Задайте параметры доступа:
     * **User:** `archive_admin` (`1100`) — поставьте галочку **Apply User**.
     * **Group:** `archive_reader` (`1101`) — поставьте галочку **Apply Group**.
     * **Access Mode (права доступа `750`):**
       * *User (Владелец):* `Read`, `Write`, `Execute` (`rwx` = `7`)
       * *Group (Группа `archive_reader`):* `Read`, `Execute` (`r-x` = `5`)
       * *Other (Остальные):* снимите все галочки (`---` = `0`)
     * *(Если внутри уже есть файлы)* Поставьте галочку **Apply permissions recursively** и подтвердите действие.
   * Нажмите **Save**.

---

## Этап 4. Публикация общих папок (SMB и NFS)

### Вариант А. Общая папка SMB (для ПК на Windows/macOS и смартфонов)

1. Перейдите в **Shares** -> **Windows (SMB) Shares** -> **Add**.
2. Заполните параметры:
   * *Path:* `/mnt/safe/archive`
   * *Name:* `archive`
   * *Purpose:* `Default share parameters`
3. Нажмите **Save**.
4. Подключайтесь с ПК по адресу `\\192.168.89.202\archive` (или `\\truenas.ocean.home.arpa\archive`) с логином `archive_admin` и заданным паролем.

### Вариант Б. Общая папка NFS (если нужен доступ из Ubuntu Server `VM 101`)

1. **В TrueNAS:**
   * Перейдите в **Shares** -> **UNIX (NFS) Shares** -> **Add**.
   * *Path:* `/mnt/safe/archive`
   * *Networks:* `192.168.89.0/24`
   * Нажмите **Save**.

2. **В Ubuntu Server (`192.168.89.203`):**
   * Создайте локальную группу, пользователя и точку монтирования с совпадающими числовыми ID:
     ```bash
     sudo groupadd -g 1100 archive_admin
     sudo groupadd -g 1101 archive_reader
     sudo useradd -u 1100 -g 1100 -G 1101 -s /usr/sbin/nologin -M archive_admin
     sudo mkdir -p /mnt/nas/archive
     ```
   * Добавьте автомонтирование в `/etc/fstab`:
     ```bash
     echo "192.168.89.202:/mnt/safe/archive /mnt/nas/archive nfs defaults,_netdev,x-systemd.automount,x-systemd.idle-timeout=60 0 0" | sudo tee -a /etc/fstab
     sudo systemctl daemon-reload
     sudo systemctl restart mnt-nas-archive.automount
     ```
   * Проверьте доступ от имени `archive_admin` (`UID=1100`):
     ```bash
     sudo -u archive_admin ls -la /mnt/nas/archive
     ```
