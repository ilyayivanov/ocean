# Полное руководство по развертыванию домашнего сервера на базе Proxmox VE, TrueNAS и Ubuntu Server (v22)

Данная инструкция составлена с учетом следующей конфигурации оборудования:
* **Процессор:** Intel Core i5-14400 (10 ядер / 16 потоков, LGA 1700, встроенная графика Intel UHD Graphics 730)
* **Материнская плата:** Gigabyte B760M DS3H DDR4
* **Оперативная память:** 32 ГБ DDR4-3200 (2×16 ГБ Crucial)
* **Системный накопитель:** 512 ГБ NVMe SSD Kingston KC3000 (под гипервизор, диски ВМ и LXC)
* **Накопители для данных:** Жесткие диски WD Red Plus 4 ТБ (WD40EFPX)
* **Блок питания и корпус:** Cooler Master MWE Bronze 550W, корпус 1STPLAYER PROSTATION 8 MAX
* **ИБП:** CyberPower CP900EPFCLCD

---

## Архитектура решения

1. **Proxmox VE** устанавливается на быстрый NVMe SSD (Kingston KC3000).
2. **Виртуальная машина №1 (TrueNAS Community Edition / SCALE, ID 100):** выделяется 4 ядра CPU и 16 ГБ ОЗУ. Встроенный SATA-контроллер материнской платы пробрасывается напрямую в эту ВМ (PCI Passthrough), благодаря чему ZFS работает с жесткими дисками напрямую без посредников.
3. **Виртуальная машина №2 (Ubuntu Server 24.04 LTS, ID 101):** выделяется 4 ядра CPU, 8 ГБ ОЗУ и 64 ГБ на SSD. Здесь работают Docker-контейнеры (включая `qBittorrent` для загрузки файлов) и сервисы маршрутизации.
4. **LXC-контейнер №3 (Jellyfin Media & DLNA Server, ID 102):** выделяется 2–4 ядра CPU, 2 ГБ ОЗУ и 20 ГБ на SSD. Работает в непривилегированном режиме с безопасным пробросом встроенного видеоядра Intel UHD Graphics 730 (`/dev/dri`) для аппаратного транскодирования видео (Intel Quick Sync) и раздачи медиатеки (фильмы, сериалы, музыка) по DLNA и через клиенты Jellyfin.
5. **Взаимодействие между компонентами:** Ubuntu и Proxmox монтируют единый ZFS-датасет `media` (`/mnt/tank/media`) из TrueNAS по протоколу NFS через внутренний виртуальный коммутатор Proxmox на скорости 10–40 Гбит/с с разграничением прав доступа по числовым `UID`/`GID` для двух учетных записей: `media_admin` (`rw`, владелец, `UID/GID=1000`) и `media_reader` (`ro`, группа чтения, `UID/GID=1001`). Для управления медиатекой с ПК и мобильных устройств (Android / Total Commander) публикуется общая папка SMB (`media`) от имени `media_admin` с совместимыми настройками шифрования (`Desired`).

---

## Этап 1. Подготовка и настройка BIOS

Перед установкой системы необходимо включить аппаратную виртуализацию и проброс устройств на материнской плате **Gigabyte B760M DS3H DDR4**.

1. **Подключите накопители.** Установите SSD Kingston KC3000 в верхний слот M.2, а жесткие диски подключите к портам SATA на материнской плате.
2. **Зайдите в BIOS.** Включите сервер и нажимайте клавишу `Delete` при загрузке. Переключитесь в расширенный режим нажатием `F2` (*Advanced Mode*).
3. **Включите виртуализацию и IOMMU:**
   * Перейдите во вкладку **Tweaker** -> **Advanced CPU Settings** -> включите **Intel (VMX) Virtualization Technology** (`Enabled`).
   * Перейдите во вкладку **Settings** -> **IO Ports** -> включите **VT-d** (`Enabled`).
   * В этом же разделе найдите **Above 4G Decoding** и переведите в `Enabled`.
4. **Настройте автовключение после сбоя питания:**
   * В разделе **Settings** -> **Platform Power** установите параметр **AC BACK** в значение `Always On` (сервер автоматически запустится после восстановления электропитания, если батарея ИБП разрядится полностью).
5. **Сохраните настройки.** Нажмите `F10` и подтвердите выход.

---

## Этап 2. Установка Proxmox VE на SSD

1. **Скачайте ISO-образы систем на свой ПК:**
   * **Proxmox VE ISO** (`proxmox.com`)
   * **TrueNAS Community Edition / SCALE ISO** (`truenas.com`)
   * **Ubuntu Server 24.04 LTS ISO** (`ubuntu.com`)
2. **Запишите образ Proxmox на USB-флешку.** Используйте программу **Rufus** (в режиме *DD Image*) или **BalenaEtcher**.
3. **Загрузитесь с флешки.** Нажмите `F12` при старте сервера и выберите загрузочную флешку. В меню установки выберите `Install Proxmox VE (Graphical)`.
4. **Выберите целевой диск.** Укажите накопитель **Kingston KC3000 512GB**. Нажмите `Options` и убедитесь, что выбрана файловая система `ext4` (для одиночного системного SSD она оптимальна и не расходует лишнюю ОЗУ).
5. **Укажите регион и пароль.** Выберите страну, часовой пояс (`Europe/Moscow`) и задайте надежный пароль администратора `root`.
6. **Настройте сеть:**
   * *Hostname:* `ocean.home.arpa`
   * *IP Address (CIDR):* статический адрес из вашей сети, например `192.168.89.201/24`
   * *Gateway:* IP-адрес вашего роутера, например `192.168.89.1`
   * *DNS Server:* `192.168.89.1`
7. **Завершите установку.** После перезагрузки извлеките флешку. Веб-интерфейс Proxmox станет доступен по адресу `https://192.168.89.201:8006`.

---

## Этап 3. Первичная настройка Proxmox и включение проброса дисков (IOMMU)

1. **Войдите в веб-интерфейс Proxmox.** Откройте в браузере `https://192.168.89.201:8006`, введите логин `root` и пароль, заданный при установке.

2. **Настройте репозитории без подписки (`no-subscription`) и обновите систему.** По умолчанию в Proxmox включены корпоративные репозитории (`enterprise`), без платной лицензии `apt update` выдает ошибку доступа `401 Unauthorized`. Проще всего переключить их через веб-интерфейс (работает одинаково в Proxmox VE 8 и Proxmox VE 9):
   * В левом меню выберите узел `ocean` -> **Updates** -> **Repositories**.
   * Выделите по очереди строки с пометкой `enterprise` (для Proxmox и Ceph) и нажмите кнопку **Disable** сверху.
   * Нажмите **Add**, выберите в выпадающем списке **No-Subscription** и нажмите **Add** для добавления бесплатного репозитория.
   * Откройте консоль узла (`ocean` -> **Shell**) и обновите систему:
     ```bash
     apt update && apt dist-upgrade -y
     ```

3. **Отключите всплывающее окно «No valid subscription» при входе.** В консоли `ocean` -> **Shell** выполните команду, которая отредактирует скрипт интерфейса (сделав резервную копию) и перезапустит веб-сервер:
   ```bash
   sed -Ezi.bak "s/(Ext.Msg.show\(\{\s+title: gettext\('No valid sub)/void\(\{ \/\/ /g" /usr/share/javascript/proxmox-widget-toolkit/proxmoxlib.js && systemctl restart pveproxy.service
   ```
   Чтобы уведомление не возвращалось после обновлений пакета `proxmox-widget-toolkit`, вынесите команду в отдельный исполняемый скрипт и добавьте его вызов в хук `apt` (это исключает синтаксические ошибки экранирования кавычек в конфигурации `apt.conf.d`):
   ```bash
   cat << 'EOF' > /usr/local/bin/pve-no-nag.sh
   #!/bin/bash
   if dpkg -V proxmox-widget-toolkit | grep -q '/proxmoxlib\.js$'; then
       sed -Ezi.bak "s/(Ext.Msg.show\(\{\s+title: gettext\('No valid sub)/void\(\{ \/\/ /g" /usr/share/javascript/proxmox-widget-toolkit/proxmoxlib.js
       systemctl restart pveproxy.service
   fi
   EOF
   chmod +x /usr/local/bin/pve-no-nag.sh
   echo 'DPkg::Post-Invoke { "/usr/local/bin/pve-no-nag.sh || true"; };' > /etc/apt/apt.conf.d/no-nag-script
   ```
   *(Примечание: после выполнения обновите страницу в браузере с очисткой кэша через `Ctrl + F5`).*

4. **Загрузите ISO-образы.** В левом меню выберите `local (ocean)` -> `ISO Images` -> `Upload` и загрузите скачанные ранее образы **TrueNAS** и **Ubuntu Server**.

5. **Активируйте IOMMU в параметрах загрузчика GRUB.** В консоли `ocean` -> **Shell** отредактируйте конфигурацию GRUB:
   ```bash
   nano /etc/default/grub
   ```
   Найдите строку `GRUB_CMDLINE_LINUX_DEFAULT="quiet"` и замените её на:
   ```text
   GRUB_CMDLINE_LINUX_DEFAULT="quiet intel_iommu=on iommu=pt"
   ```
   Сохраните файл (`Ctrl + O`, затем `Enter`) и выйдите из редактора (`Ctrl + X`).

6. **Добавьте модули ядра VFIO в автозагрузку.** Создайте отдельный конфигурационный файл в директории `/etc/modules-load.d/`:
   ```bash
   cat <<EOF > /etc/modules-load.d/vfio.conf
   vfio
   vfio_iommu_type1
   vfio_pci
   EOF
   ```

7. **Обновите конфигурацию GRUB и перезагрузите хост.** Используйте полный путь `/usr/sbin/update-grub` (на случай, если переменные окружения `PATH` не содержат `/usr/sbin`):
   ```bash
   /usr/sbin/update-grub
   reboot
   ```

8. **Проверьте, что IOMMU и модули VFIO успешно заработали.** После перезагрузки снова откройте `Shell` и выполните проверочные команды:
   ```bash
   cat /proc/cmdline | grep intel_iommu
   lsmod | grep vfio
   ```
   В выводе первой команды должны присутствовать параметры `intel_iommu=on iommu=pt`, а во второй — загруженные модули `vfio_pci`, `vfio_iommu_type1`, `vfio` и `iommufd`.

9. **Найдите адрес вашего SATA-контроллера.** Выполните команду:
   ```bash
   lspci -nn | grep -i sata
   ```
   Вы увидите строку вида `00:17.0 SATA controller: Intel Corporation Alder Lake-S PCH SATA Controller [8086:7ae2]`. Запомните PCI-адрес в начале строки (`00:17.0`) — он понадобится на следующем этапе для проброса дисков в TrueNAS.
   *(Примечание: Так как система Proxmox установлена на NVMe SSD, который работает по шине PCIe, проброс встроенного SATA-контроллера целиком в TrueNAS абсолютно безопасен и не затронет работу гипервизора).*

---

## Этап 4. Создание и настройка виртуальной машины TrueNAS

1. **Нажмите `Create VM`** в правом верхнем углу Proxmox.
2. **Вкладка General:**
   * *Node:* `ocean`
   * *VM ID:* `100`
   * *Name:* `truenas`
   * Поставьте галочку **Start at boot** и задайте *Start/Shutdown order* = `1`.
3. **Вкладка OS:** Выберите загруженный ISO-образ TrueNAS.
4. **Вкладка System:**
   * *Machine:* **q35** (обязательно для проброса PCIe-устройств).
   * *BIOS:* **OVMF (UEFI)**.
   * Снимите галочку с `Pre-Enroll keys`.
   * *Graphic card (Display):* выберите **VirtIO-GPU** (или **Standard VGA**), чтобы избежать искажения изображения в виде черно-белой сетки в консоли noVNC при загрузке в режиме UEFI.
5. **Вкладка Disks:**
   * *Storage:* `local-lvm`, *Disk size:* `32 GiB`, *Bus/Device:* `VirtIO Block`.
   * Поставьте галочку **Discard** (поддержка TRIM для SSD).
6. **Вкладка CPU:** *Cores:* `4`, *Type:* **host**.
7. **Вкладка Memory:** *Memory:* `16384` (16 ГБ). Снимите галочку **Ballooning Device** (ZFS требует фиксированного объема памяти).
8. **Вкладка Network:** *Model:* `VirtIO (paravirtualized)`.
9. **Пробросьте SATA-контроллер.** Завершите создание ВМ (не запуская её), перейдите в `100 (truenas)` -> **Hardware**:
   * Нажмите `Add` -> **PCI Device**.
   * Выберите ваш SATA-контроллер (`00:17.0`).
   * Отметьте **All Functions** и **PCI-Express**.
   *(Примечание: если на шаге 4 не был выбран видеоадаптер `VirtIO-GPU`, измените здесь параметр **Display** с `Default` на **VirtIO-GPU**).*
10. **Установите TrueNAS и задайте статический IP-адрес:**
    * Запустите ВМ (`Start`), откройте `Console` и установите систему на виртуальный диск `VirtIO` (32 ГБ).
    * После перезагрузки в консольном меню выберите пункт `1) Configure network interfaces`:
      1. Выберите сетевой интерфейс (например, `ens18`).
      2. На вопрос об удалении настроек (`Delete interface?`) ответьте `n`.
      3. Отключите DHCP (`Configure interface for DHCP?` / `ipv4_dhcp`) — введите **`n`**.
      4. В разделе настройки адресов (`Configure IPv4?` / `Aliases`) введите **`y`** и укажите статический IP с маской подсети: `192.168.89.202/24`.
      5. На вопрос об IPv6 (`Configure IPv6?`) ответьте **`n`**.
      6. Нажмите **`a`** (*Apply* / *Save*) для применения настроек и вернитесь в главное меню (`q`).
    * В главном консольном меню выберите пункт `2) Configure static routes` и задайте шлюз по умолчанию (`Default Route`) — IP-адрес вашего роутера (`192.168.89.1`).
11. **Настройте сеть, пул, пользователей, единый датасет `media` и сетевые папки (NFS и SMB) в веб-интерфейсе TrueNAS (`http://192.168.89.202`):**
    * **Укажите DNS-серверы и шлюз (чтобы избежать ошибки `Failed to sync TRUENAS catalog`):** перейдите в **Network** -> блок **Global Configuration** -> **Settings**. Укажите в поле **Nameserver 1** адрес роутера (`192.168.89.1`) или `8.8.8.8`, убедитесь, что в **IPv4 Default Gateway** прописан `192.168.89.1`, и нажмите **Save**. Также проверьте часовой пояс (`Europe/Moscow`) и актуальное время в **System** -> **General Settings** -> **Localization**.
    * **Создайте ZFS-пул:** перейдите в **Storage** -> **Create Pool** и создайте пул (например, `tank`) из жестких дисков WD Red Plus (*Mirror* для 2 дисков или *RAIDZ1* для 3–4 дисков).
    * **Создайте две локальные группы и двух пользователей с согласованными `UID` и `GID`:**
      > **Важно об особенностях TrueNAS:** в веб-интерфейсе TrueNAS поле `GID` у уже созданной группы заблокировано от редактирования (*read-only*), а автоматический счётчик групп при создании пользователей может присвоить смещённые значения (например, `1001`, `1002`). Поэтому **сначала создайте группы с точными `GID`**, а затем привяжите их к пользователям:
      1. Перейдите в **Credentials** -> **Local Groups** -> **Add** и последовательно создайте две группы:
         * `media_admin` с **GID = `1000`** *(если группа `1000` уже существует, например под именем вашего основного администратора `admin`, используйте её или задайте `UID/GID` в соответствии с ней)*.
         * `media_reader` с **GID = `1001`**.
      2. Перейдите в **Credentials** -> **Local Users** -> **Add** и создайте двух пользователей, **сняв галочку `New Primary Group`** и выбрав созданные выше группы в поле **Primary Group**:
         * **Администратор медиатеки (`media_admin`):** **UID = `1000`**, Primary Group = `media_admin` (`GID = 1000`). Совпадает с основным пользователем в Ubuntu (`UID=1000`), используется для полного доступа (`rw`) к датасету `media`: загрузки файлов через `qBittorrent`, управления и сортировки файлов, а также для подключения по SMB с ПК и телефона. Убедитесь, что для этого пользователя включена опция **Samba Authentication** и задан пароль.
         * **Читатель медиатеки (`media_reader`):** **UID = `1001`**, Primary Group = `media_reader` (`GID = 1001`). Используется для Jellyfin / DLNA-сервера (доступ строго на чтение `ro`).
      > **Важно о правах доступа по NFS:** протокол NFS в стандартной конфигурации проверяет права доступа исключительно по числовым идентификаторам (`UID` и `GID`), а не по текстовым именам.
    * **Создайте единый ZFS-датасет `media` и настройте права доступа:**
      1. Перейдите в **Datasets**, выберите пул `tank`, нажмите **Add Dataset** и создайте датасет **`media`** (`/mnt/tank/media`).
      2. Откройте блок **Permissions** -> **Edit** для датасета `media` и задайте:
         * **User:** `media_admin` (`1000`)
         * **Group:** `media_reader` (`1001`)
         * **Access Mode:** `750` (полный доступ `rwx` для владельца `media_admin` с `UID=1000`, права на чтение и открытие папок `r-x` для группы `media_reader` с `GID=1001`, полный запрет `---` для всех остальных).
      3. Внутри `/mnt/tank/media` создайте целевые подкаталоги для разных типов контента (например, `Movies`, `Shows`, `Music`) от имени `media_admin` (по SMB или через консоль), чтобы при добавлении торрентов сразу выбирать нужную папку назначения.
    * **Настройте общую папку NFS для датасета `media` (для Ubuntu и Proxmox):** перейдите в **Shares** -> **UNIX (NFS) Shares** -> **Add** и создайте шару:
      * **Path:** `/mnt/tank/media`
      * **Networks:** `192.168.89.0/24`
      * Включите службу NFS при запросе.
    * **Настройте общую папку SMB (для управления файлами с ПК и Android-смартфонов):**
      1. Перейдите в **Shares** -> **Windows (SMB) Shares** -> **Add**, укажите *Path* = `/mnt/tank/media`, *Name* = `media`, *Purpose* = `Default share parameters` и нажмите **Save** (включите службу SMB при запросе).
      2. **Обеспечьте совместимость с мобильными SMB-клиентами (Android / Total Commander с плагином TotalCmd-LAN):** в современных версиях TrueNAS SCALE принудительное шифрование трафика (`Required`) вызывает ошибку `STATUS_ACCESS_DENIED (0xc0000022)` при подключении клиентов на базе библиотеки `smbj`. Чтобы разрешить работу как зашифрованных (Windows/macOS), так и стандартных мобильных подключений, перейдите в **System** -> **Services**, нажмите значок редактирования (**Edit**) напротив службы **SMB** -> **Advanced Settings** и установите параметр **Transport Encryption Behavior** в значение **`Desired`** (*encrypt transport if supported by client during session negotiation*), после чего нажмите **Save**.
      3. *(Примечание: если Wi-Fi-клиенты находятся в отдельной подсети роутера, например `192.168.100.0/24`, оставьте поле **Hosts Allow** в расширенных настройках шары `media` пустым или перечислите в нем все домашние подсети).*

---

## Этап 5. Настройка единого локального центра сертификации (Root CA) и доверенного HTTPS для Proxmox и TrueNAS

По умолчанию Proxmox VE и TrueNAS используют самоподписанные SSL-сертификаты (в TrueNAS 24.10+ сертификат по умолчанию выпущен на имя `localhost`, а встроенное создание CA удалено). Из-за этого браузеры выдают предупреждение `Your connection is not private`.

Чтобы убрать предупреждения навсегда для обоих серверов, создадим **единый локальный Центр Сертификации (`homeCA`)** прямо в консоли Proxmox, выпустим от его имени сертификаты с корректными полями SAN для **Proxmox** и **TrueNAS**, и добавим корневой сертификат в доверенные на ПК.

1. **Сгенерируйте корневой сертификат (Root CA) и сертификаты серверов в консоли Proxmox (`ocean` -> `Shell`):**
   ```bash
   mkdir -p /root/certs && cd /root/certs

   # 1. Создание корневого центра сертификации (Root CA) сроком на 10 лет
   openssl genrsa -out homeCA.key 2048
   openssl req -x509 -new -nodes -key homeCA.key -sha256 -days 3650 -subj "/CN=HomeLab Root CA" -out homeCA.crt

   # 2. Выпуск сертификата для Proxmox VE (ocean.home.arpa и 192.168.89.201)
   openssl genrsa -out pve.key 2048
   openssl req -new -key pve.key -subj "/CN=ocean.home.arpa" -out pve.csr
   cat <<EOF > pve.ext
   authorityKeyIdentifier=keyid,issuer
   basicConstraints=CA:FALSE
   keyUsage = digitalSignature, nonRepudiation, keyEncipherment, dataEncipherment
   subjectAltName = @alt_names

   [alt_names]
   DNS.1 = ocean.home.arpa
   IP.1 = 192.168.89.201
   EOF
   openssl x509 -req -in pve.csr -CA homeCA.crt -CAkey homeCA.key -CAcreateserial -out pve.crt -days 3650 -sha256 -extfile pve.ext

   # 3. Выпуск сертификата для TrueNAS (truenas.ocean.home.arpa и 192.168.89.202)
   openssl genrsa -out truenas.key 2048
   openssl req -new -key truenas.key -subj "/CN=truenas.ocean.home.arpa" -out truenas.csr
   cat <<EOF > truenas.ext
   authorityKeyIdentifier=keyid,issuer
   basicConstraints=CA:FALSE
   keyUsage = digitalSignature, nonRepudiation, keyEncipherment, dataEncipherment
   subjectAltName = @alt_names

   [alt_names]
   DNS.1 = truenas.ocean.home.arpa
   IP.1 = 192.168.89.202
   EOF
   openssl x509 -req -in truenas.csr -CA homeCA.crt -CAkey homeCA.key -CAcreateserial -out truenas.crt -days 3650 -sha256 -extfile truenas.ext
   ```
   *(Сохраните папку `/root/certs` — если в будущем развернёте новые локальные сервисы, вы сможете подписать для них сертификаты этим же ключом `homeCA.key`, не добавляя новых корневых сертификатов на компьютеры).*

2. **Установите новый SSL-сертификат в Proxmox VE:**
   В консоли `ocean` -> `Shell` скопируйте сертификат и ключ в рабочую директорию узла (перезаписав старые файлы `pveproxy-ssl.*`) и перезапустите веб-интерфейс:
   ```bash
   cp /root/certs/pve.crt /etc/pve/nodes/ocean/pveproxy-ssl.pem
   cp /root/certs/pve.key /etc/pve/nodes/ocean/pveproxy-ssl.key
   systemctl restart pveproxy.service
   ```
   *(Примечание: В отличие от `pve-ssl.pem`, файлы `pveproxy-ssl.pem` и `pveproxy-ssl.key` предназначены именно для пользовательских сертификатов и не перезаписываются при обновлении кластера или самого Proxmox).*

3. **Импортируйте и активируйте SSL-сертификат в TrueNAS:**
   * Выведите содержимое сертификата и приватного ключа TrueNAS в консоли Proxmox:
     ```bash
     cat /root/certs/truenas.crt
     cat /root/certs/truenas.key
     ```
   * Откройте веб-интерфейс TrueNAS -> **Credentials** -> **Certificates** -> в блоке **Certificates** нажмите **Add**.
   * Задайте **Name:** `truenas-local`, выберите **Type:** `Import Certificate` -> **Next**.
   * Вставьте содержимое `truenas.crt` в поле **Certificate**, а содержимое `truenas.key` в поле **Private Key** (включая строки `-----BEGIN ...-----` и `-----END ...-----`). Нажмите **Next** -> **Save**.
   * Перейдите в **System** -> **General Settings** -> блок **GUI** -> **Settings**, выберите в поле **GUI SSL Certificate** новый сертификат `truenas-local` и нажмите **Save**.

4. **Установите корневой сертификат `homeCA.crt` в доверенные на ПК (Windows):**
   * Выведите содержимое `homeCA.crt` в консоли Proxmox (`cat /root/certs/homeCA.crt`), скопируйте его и сохраните на рабочем столе ПК в файл `homeCA.crt`.
   * Дважды кликните по файлу `homeCA.crt` -> нажмите **Установить сертификат...** (*Install Certificate*).
   * Выберите **Локальный компьютер** (*Local Machine*) -> **Далее**.
   * Выберите **Поместить все сертификаты в следующее хранилище** -> **Обзор** -> **Доверенные корневые центры сертификации** (*Trusted Root Certification Authorities*) -> **ОК** -> **Готово**.
   * Полностью перезапустите браузер. Теперь адреса `https://ocean.home.arpa:8006`, `https://192.168.89.201:8006`, `https://truenas.ocean.home.arpa` и `https://192.168.89.202` будут открываться с доверенным HTTPS-соединением без предупреждений.

---

## Этап 6. Создание и настройка виртуальной машины Ubuntu Server

1. **Нажмите `Create VM`** в правом верхнем углу Proxmox.
2. **Вкладка General:** *Node:* `ocean`, *VM ID:* `101`, *Name:* `ubuntu-docker`, включите **Start at boot** и задайте *Start/Shutdown order* = `2` (чтобы Ubuntu стартовала после поднятия хранилища TrueNAS).
3. **Вкладка OS:** Выберите загруженный ISO-образ **Ubuntu Server 24.04**.
4. **Вкладка System:** Оставьте по умолчанию (`i440fx`, `Default (SeaBIOS)`), включите **QEMU Agent**.
5. **Вкладка Disks:** *Storage:* `local-lvm`, *Disk size:* `64 GiB`, поставьте галочку **Discard**.
6. **Вкладка CPU:** *Cores:* `4`, *Type:* **host**.
7. **Вкладка Memory:** *Memory:* `8192` (8 ГБ).
8. **Вкладка Network:** *Model:* `VirtIO`.
9. **Установите Ubuntu.** Запустите ВМ, при установке задайте статический IP (`192.168.89.203/24`) и обязательно отметьте **Install OpenSSH server**. Первый созданный при установке пользователь автоматически получит `UID=1000` и `GID=1000` (совпадает с `media_admin`, проверить можно командой `id` после входа). После перезагрузки подключитесь к серверу по SSH:
   ```bash
   ssh имя_пользователя@192.168.89.203
   ```

10. **Настройте безопасность SSH (вход строго по ключу) и локального `root`:**
    * **Скопируйте свой публичный SSH-ключ с ПК на сервер** (если ключа еще нет, создайте его на ПК командой `ssh-keygen -t ed25519`):
      * *Linux / macOS:*
        ```bash
        ssh-copy-id имя_пользователя@192.168.89.203
        ```
      * *Windows (PowerShell):*
        ```powershell
        type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh имя_пользователя@192.168.89.203 "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
        ```
    * **Убедитесь, что вход по SSH-ключу работает** без запроса пароля (`ssh имя_пользователя@192.168.89.203`).
    * **Активируйте учетную запись `root` для локального доступа** (через консоль Proxmox или `su -`), задав ей пароль:
      ```bash
      sudo passwd root
      ```
    * **Отключите вход по паролю и запретите вход `root` по SSH:**
      ```bash
      sudo tee /etc/ssh/sshd_config.d/00-ssh-hardening.conf > /dev/null << 'EOF'
      PasswordAuthentication no
      KbdInteractiveAuthentication no
      ChallengeResponseAuthentication no
      PubkeyAuthentication yes
      PermitRootLogin no
      EOF
      ```
    * **Проверьте конфигурацию и перезапустите службу SSH:**
      ```bash
      sudo sshd -t && sudo systemctl restart ssh
      ```
      *(Примечание: после перезапуска службы подключение без SSH-ключа и любая попытка входа под `root` по сети будут отклоняться, при этом локальный вход под `root` через консоль Proxmox `101 (ubuntu-docker)` -> `Console` останется доступным).*

---

## Этап 7. Подключение датасета `media` и запуск qBittorrent в Ubuntu

Выполните команды в терминале Ubuntu:

1. **Установите Docker и клиент NFS:**
   ```bash
   sudo apt update && sudo apt upgrade -y
   sudo apt install -y nfs-common qemu-guest-agent curl
   curl -fsSL https://get.docker.com | sh
   sudo usermod -aG docker $USER
   ```

2. **Синхронизируйте группу чтения в Ubuntu с TrueNAS (чтобы при необходимости проверять права `media_reader`):**
   ```bash
   sudo groupadd -g 1001 media_reader
   ```
   Перезайдите в SSH-сессию, чтобы применились права группы `docker` (проверить можно командой `id` — ваш основной пользователь должен иметь `uid=1000` и `gid=1000`).

3. **Настройте автоматическое монтирование датасета `media` из TrueNAS по требованию (`automount`):**
   Создайте локальную точку монтирования `/mnt/nas/media` и добавьте датасет в `/etc/fstab`:
   ```bash
   sudo mkdir -p /mnt/nas/media
   echo "192.168.89.202:/mnt/tank/media /mnt/nas/media nfs defaults,_netdev,x-systemd.automount,x-systemd.idle-timeout=60 0 0" | sudo tee -a /etc/fstab
   sudo systemctl daemon-reload
   sudo systemctl restart mnt-nas-media.automount
   ```
   **Проверьте работу авто-монтирования:** обратитесь к директории и сразу проверьте список смонтированных разделов:
   ```bash
   ls -la /mnt/nas/media
   df -h
   ```
   *(Примечание: опция `x-systemd.automount` не держит сетевую папку подключенной в простое — система автоматически монтирует её в момент обращения и отключает через 60 секунд бездействия. Поэтому в спокойном состоянии `df -h` её не показывает — это нормальное поведение).*

4. **Настройте и запустите qBittorrent** по [общей инструкции Docker Compose](docker-compose-services.md).
5. **Проверьте права доступа и узнайте временный пароль qBittorrent:**
   ```bash
   docker exec -u 1000:1000 qbittorrent ls -la /media
   docker logs qbittorrent
   ```
   *(Примечание 1: проверять каталог `/media` внутри контейнера необходимо строго с флагом `-u 1000:1000`. По умолчанию `docker exec` запускается от имени `root` (`UID=0`), который из-за защиты NFS `Root Squash` преобразуется на сервере TrueNAS в анонимного пользователя `nobody` и получает ожидаемый отказ `Permission denied`, так как датасет защищен правами `750`).*
   *(Примечание 2: если в папке `/media` ранее уже были созданы файлы с другими правами, обновить их для чтения группой `1001` можно командой `docker exec -u 1000:1000 qbittorrent chmod -R u=rwX,g=rX,o= /media`).*

6. **Настройте пути в веб-интерфейсе qBittorrent (`http://qbittorrent.ocean.home.arpa/`):**
   * Откройте *Options* -> *Downloads*.
   * *Default Save Path:* `/media` (при добавлении каждого торрента вы сможете сразу выбирать нужную целевую папку внутри `/media`, например `/media/Movies`, `/media/Shows` или `/media/Music`).
   * Включите *Keep incomplete torrent in:* `/temp` (чтобы случайная запись кусков во время скачивания шла на быстрый SSD, а в целевую папку на жестких дисках TrueNAS переносился уже готовый файл).

---

## Этап 8. Развертывание медиа- и DLNA-сервера Jellyfin в LXC-контейнере с аппаратным ускорением Intel UHD 730

Запуск Jellyfin в непривилегированном LXC-контейнере на Proxmox позволяет безопасно использовать встроенную графику процессора Intel Core i5-14400 (Intel Quick Sync) для перекодирования 4K-видео и музыки на лету без конфликта драйверов и риска зависания гипервизора.

### Шаг 1. Подготовка хоста Proxmox (монтирование NFS и проверка iGPU)

Выполните команды в консоли узла Proxmox (`ocean` -> `Shell`):

1. **Убедитесь, что видеоядро Intel UHD 730 активно на хосте:**
   ```bash
   ls -l /dev/dri
   ```
   В выводе должны присутствовать устройства `card0` (или `card1`) и `renderD128`.

2. **Установите `nfs-common` на хосте Proxmox (если не установлен) и создайте точку монтирования датасета `media`:**
   ```bash
   apt update && apt install -y nfs-common
   mkdir -p /mnt/nas/media
   ```

3. **Настройте авто-монтирование датасета `media` в режиме «только чтение» (`ro`):**
   Добавьте строку в `/etc/fstab` хоста Proxmox:
   ```bash
   echo "192.168.89.202:/mnt/tank/media /mnt/nas/media nfs ro,defaults,_netdev,x-systemd.automount,x-systemd.idle-timeout=60 0 0" >> /etc/fstab
   systemctl daemon-reload
   systemctl restart mnt-nas-media.automount
   ```
   Проверьте доступность файлов как от имени хоста, так и от имени `UID/GID 1001` (`media_reader`, через утилиту `setpriv`):
   ```bash
   ls -la /mnt/nas/media
   setpriv --reuid=1001 --regid=1001 --clear-groups ls -la /mnt/nas/media
   ```
   *(Примечание: обе команды должны открывать каталог без ошибки `Permission denied`, так как на Этапе 4 для датасета `media` заданы права `750` с группой `1001` (`r-x`), а подготовительный скрипт `lxc-pve-prestart-hook` выполняется от имени `root` хоста).*

---

### Шаг 2. Создание LXC-контейнера для Jellyfin

1. **Скачайте шаблон контейнера Ubuntu 24.04 LTS:**
   * В веб-интерфейсе Proxmox выберите `local (ocean)` -> **CT Templates** -> **Templates**.
   * Найдите `ubuntu-24.04-standard` и нажмите **Download**.

2. **Нажмите `Create CT`** в правом верхнем углу Proxmox и заполните вкладки:
   * **General:**
     * *Node:* `ocean`
     * *CT ID:* `102`
     * *Hostname:* `jellyfin`
     * Поставьте галочку **Unprivileged container** (обязательно для безопасности).
     * Задайте пароль `root` для контейнера.
   * **Template:** выберите скачанный шаблон `ubuntu-24.04-standard`.
   * **Disks:** *Storage:* `local-lvm`, *Disk size:* `20` (GiB — этого хватит для системы, обложек медиатеки и кэша транскодирования на NVMe SSD).
   * **CPU:** *Cores:* `4` (в LXC ядра не блокируются жестко и используются динамически только при необходимости).
   * **Memory:** *Memory (MiB):* `2048` (2 ГБ), *Swap (MiB):* `512`.
   * **Network:**
     * *Bridge:* `vmbr0`
     * *IPv4:* `Static`, адрес `192.168.89.204/24`, *Gateway:* `192.168.89.1`.
   * **DNS:** оставьте *use host settings*.
   * На вкладке **Confirm** снимите галочку **Start after created** и нажмите **Finish**.

3. **Настройте порядок автозапуска контейнера:**
   Перейдите в `102 (jellyfin)` -> **Options** -> **Start/Shutdown order** -> **Edit**, включите **Start at boot** и задайте *Start/Shutdown order* = `2` (чтобы Jellyfin запускался после поднятия TrueNAS `VM 100`).

---

### Шаг 3. Проброс видеоядра Intel (`/dev/dri`) и датасета `media` в LXC 102

В непривилегированном LXC-контейнере ID пользователей внутри контейнера смещены на `100000` относительно хоста (например, внутренний `UID 1001` соответствует `UID 101001` на хосте Proxmox). Чтобы Jellyfin мог корректно работать с правами из TrueNAS (`UID/GID 1001` — `media_reader`) и обращаться к видеокарте (`/dev/dri`), настроим маппинг ID.

1. **Узнайте GID групп `video` и `render` на хосте Proxmox (`ocean` -> `Shell`):**
   ```bash
   getent group video render
   ```
   Запомните числовые значения групп (в современных версиях Proxmox это обычно `video:x:44` и `render:x:104` или `106`).

2. **Откройте конфигурацию контейнера `/etc/pve/lxc/102.conf`:**
   ```bash
   nano /etc/pve/lxc/102.conf
   ```
   Добавьте в конец файла следующие строки (подставив ваши значения GID для `video` и `render` из предыдущего шага, если они отличаются от `44` и `104`):
   ```text
   # Проброс устройства Intel UHD Graphics 730 (Quick Sync)
   dev0: /dev/dri/card0,gid=44
   dev1: /dev/dri/renderD128,gid=104

   # Монтирование датасета media из TrueNAS в режиме Read-Only
   mp0: /mnt/nas/media,mp=/media,ro=1

   # Сопоставление UID/GID 1001 (media_reader) 1-в-1 между хостом и контейнером
   lxc.idmap: u 0 100000 1001
   lxc.idmap: g 0 100000 1001
   lxc.idmap: u 1001 1001 1
   lxc.idmap: g 1001 1001 1
   lxc.idmap: u 1002 101002 64534
   lxc.idmap: g 1002 101002 64534
   ```
   *(Примечание: если в `/dev/dri` на шаге 1 у вас отображался `card1` вместо `card0`, укажите `dev0: /dev/dri/card1,gid=44`).*

3. **Разрешите хосту Proxmox использовать `UID/GID 1001` в пространстве имен контейнеров:**
   ```bash
   echo "root:1001:1" >> /etc/subuid
   echo "root:1001:1" >> /etc/subgid
   ```

---

### Шаг 4. Установка и настройка Jellyfin внутри LXC 102

1. **Запустите контейнер `102 (jellyfin)` и откройте его `Console`** (вход: логин `root` и пароль, заданный при создании).
   *(Примечание: если при запуске возникнет ошибка `pre-start hook`, проверить точную причину можно командой `pct start 102 --debug` в консоли хоста Proxmox).*

2. **Создайте пользователя `media_reader` (`UID=1001`, `GID=1001`) внутри контейнера:**
   ```bash
   groupadd -g 1001 media_reader
   useradd -u 1001 -g 1001 -s /usr/sbin/nologin -M media_reader
   ```

3. **Установите Jellyfin из официального репозитория и драйверы Intel Media Driver (для поддержки 14-го поколения CPU):**
   ```bash
   apt update && apt install -y curl gnupg intel-media-va-driver-non-free vainfo
   curl -fsSL https://repo.jellyfin.org/install-debuntu.sh | bash
   ```

4. **Переведите службу Jellyfin на работу от имени `UID=1001` (`media_reader`) и дайте доступ к видеокарте:**
   * Добавьте пользователя `media_reader` в группы `video` и `render`:
     ```bash
     usermod -aG video,render media_reader
     ```
   * Переопределите пользователя запуска службы через `systemd` и передайте права на каталоги данных и кэша Jellyfin:
     ```bash
     mkdir -p /etc/systemd/system/jellyfin.service.d
     cat << 'EOF' > /etc/systemd/system/jellyfin.service.d/override.conf
     [Service]
     User=media_reader
     Group=media_reader
     EOF

     chown -R 1001:1001 /var/lib/jellyfin /var/cache/jellyfin /var/log/jellyfin /etc/jellyfin
     systemctl daemon-reload
     systemctl restart jellyfin
     ```

5. **Проверьте доступность видеоускорителя и медиатеки внутри контейнера:**
   ```bash
   su -s /bin/bash media_reader -c "vainfo && ls -la /media"
   ```
   Команда `vainfo` должна вывести список поддерживаемых аппаратных кодеков Intel Quick Sync (`VAProfileH264Main`, `VAProfileHEVCMain10`, `VAProfileAV1Profile0` и др.), а `ls -la /media` — содержимое вашего датасета `media` из TrueNAS.

6. **При новой установке завершите первичную настройку по адресу `http://192.168.89.204:8096/`:**
   * Пройдите мастер первичной настройки, создайте учетную запись администратора и добавьте библиотеки, указав пути внутри `/media` (например, `/media/Movies` с типом *Фильмы*, `/media/Shows` с типом *Сериалы* и `/media/Music` с типом *Музыка*).
   * **Включите аппаратное транскодирование:** откройте **Панель управления** -> **Воспроизведение** -> **Транскодирование**:
     * *Аппаратное ускорение:* выберите **Intel QuickSync (QSV)**.
     * Отметьте галочками аппаратное декодирование для форматов **H264**, **HEVC**, **VP9**, **AV1** и **HEVC 10bit**.
     * Прокрутите вниз и нажмите **Сохранить**.
   * **Включите DLNA-сервер (при необходимости):** перейдите в **Панель управления** -> **DLNA** -> поставьте галочку **Включить сервер DLNA** и нажмите **Сохранить**.

### Шаг 5. Перенос Jellyfin на порт 80

Если запись `jellyfin.ocean.home.arpa` уже настроена, из каталога проекта запустите [скрипт переноса](../scripts/setup-jellyfin-http.sh) командой `./scripts/setup-jellyfin-http.sh`. Он подключится к `admin@192.168.89.201` и выполнит настройку внутри LXC через `pct exec 102`. Когда `su` запросит пароль, введите пароль `root` на Proxmox. При неудачном запуске Jellyfin скрипт восстанавливает прежние настройки службы.

Для ручного переноса выполните команды от имени `root` в консоли **LXC 102**. Сначала убедитесь, что порт 80 свободен. Если `ss` показывает слушающий процесс, освободите порт перед переносом.

```bash
ss -ltnp 'sport = :80'
```

Добавьте отдельный файл настроек systemd, чтобы служба могла открыть порт 80 от имени `media_reader`. Настройки пользователя и группы уже заданы на предыдущем шаге. [Документация systemd](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#AmbientCapabilities=)

```bash
install -d /etc/systemd/system/jellyfin.service.d
cat > /etc/systemd/system/jellyfin.service.d/20-http-port.conf <<'EOF'
[Service]
AmbientCapabilities=CAP_NET_BIND_SERVICE
EOF
systemctl daemon-reload
```

Откройте `http://192.168.89.204:8096/` и в **Панель управления → Сеть** установите **локальный порт HTTP** (`Local HTTP port number`) в `80`. Сохраните настройки и перезапустите службу из консоли LXC. [Настройка портов Jellyfin](https://jellyfin.org/docs/general/post-install/networking/#port-bindings)

```bash
systemctl restart jellyfin
ss -ltnp 'sport = :80'
curl --fail http://192.168.89.204/System/Ping
```

Запись `jellyfin.ocean.home.arpa` на MikroTik должна указывать на `192.168.89.204`. Если для LXC действует сетевой фильтр, разрешите `80/tcp` из домашней сети и WireGuard. Откройте `http://jellyfin.ocean.home.arpa/` с клиентского устройства и обновите адрес в приложениях, где был сохранён порт `8096`.

---

## Этап 9. Подключение ИБП CyberPower CP900EPFCLCD в режиме Master / Slave и автозапуск ВМ/LXC при возврате питания

В данной схеме хост **Proxmox VE** выступает главным сервером (**Master / Netserver**), к которому по USB подключен ИБП, а виртуальные машины **TrueNAS** и **Ubuntu** работают как сетевые клиенты (**Slave**). Контейнер **Jellyfin (LXC 102)** работает на ядре хоста, поэтому Proxmox автоматически остановит его перед собственным выключением.

При отключении электричества каждая система корректно завершает работу по собственному таймеру в строгом порядке: сначала останавливается **Ubuntu** (через 2 минуты), затем **TrueNAS** сбрасывает кэш ZFS и размонтирует диски (через 4 минуты), и последним выключается сам **Proxmox** вместе с **LXC 102** (при снижении заряда батареи до 30%). Если электричество вернулось раньше, чем выключился Proxmox, гипервизор автоматически запустит остановленные ВМ и LXC по событию возврата питания (`ONLINE`).

### Шаг 1. Настройка NUT-сервера (Master) и автозапуска ВМ/LXC на хосте Proxmox VE

1. **Подключите комплектный USB-кабель** от ИБП CyberPower CP900EPFCLCD в свободный USB-порт материнской платы и убедитесь, что система видит устройство:
   ```bash
   lsusb | grep -i cyber
   ```
   Вы увидите строку вида `Bus 001 Device 003: ID 0764:0501 Cyber Power System, Inc. CP1500 AVR UPS`.

2. **Установите пакеты NUT и `sudo` в консоли Proxmox (`ocean` -> `Shell`):**
   ```bash
   apt update && apt install -y nut nut-client nut-server sudo
   ```

3. **Включите режим сетевого сервера в `/etc/nut/nut.conf`:**
   ```bash
   echo "MODE=netserver" > /etc/nut/nut.conf
   ```

4. **Добавьте описание ИБП в `/etc/nut/ups.conf`:**
   ```bash
   cat << 'EOF' > /etc/nut/ups.conf
   pollinterval = 15

   [cyberpower]
       driver = usbhid-ups
       port = auto
       desc = "CyberPower CP900EPFCLCD"
       override.battery.charge.low = 30
       override.battery.runtime.low = 300
   EOF
   ```
   *(Параметр `pollinterval = 15` предотвращает спам в системный журнал о кратковременных задержках опроса USB у моделей CyberPower, а `override.battery.charge.low = 30` задает порог в 30% заряда для принудительного выключения самого гипервизора).*

5. **Разрешите сетевые подключения к серверу NUT в `/etc/nut/upsd.conf`:**
   ```bash
   cat << 'EOF' > /etc/nut/upsd.conf
   LISTEN 127.0.0.1 3493
   LISTEN 192.168.89.201 3493
   EOF
   ```

6. **Создайте учетные записи для локального и сетевого мониторинга в `/etc/nut/upsd.users`:**
   Замените `ПАРОЛЬ_ADMIN` и `ПАРОЛЬ_SLAVE` на надежные пароли без спецсимволов `#` и кавычек:
   ```bash
   cat << 'EOF' > /etc/nut/upsd.users
   [upsadmin]
       password = ПАРОЛЬ_ADMIN
       actions = SET
       actions = FSD
       instcmds = ALL
       upsmon primary

   [upsslave]
       password = ПАРОЛЬ_SLAVE
       upsmon secondary
   EOF
   ```

7. **Настройте локальный монитор `upsmon` в `/etc/nut/upsmon.conf` с отслеживанием возврата питания (`ONLINE`):**
   ```bash
   cat << 'EOF' > /etc/nut/upsmon.conf
   MONITOR cyberpower@localhost 1 upsadmin ПАРОЛЬ_ADMIN primary
   MINSUPPLIES 1
   SHUTDOWNCMD "/sbin/shutdown -h +0"
   NOTIFYCMD /usr/sbin/upssched
   POLLFREQ 5
   POLLFREQALERT 5
   HOSTSYNC 15
   DEADTIME 25
   POWERDOWNFLAG /etc/killpower
   RBWARNTIME 43200
   NOCOMMWARNTIME 300
   FINALDELAY 5
   NOTIFYFLAG ONLINE SYSLOG+WALL+EXEC
   EOF
   ```

8. **Настройте планировщик `upssched` и постоянную директорию `/var/run/nut`:**
   ```bash
   echo "d /var/run/nut 0755 nut nut -" > /etc/tmpfiles.d/nut-run.conf
   systemd-tmpfiles --create

   cat << 'EOF' > /etc/nut/upssched.conf
   CMDSCRIPT /usr/local/bin/upssched-cmd
   PIPEFN /var/run/nut/upssched.pipe
   LOCKFN /var/run/nut/upssched.lock

   AT ONLINE * EXECUTE power_restored
   EOF
   ```

9. **Разрешите пользователю `nut` запускать утилиты `qm` и `pct` через `sudo` без пароля:**
   ```bash
   cat << 'EOF' > /etc/sudoers.d/nut-qm
   nut ALL=(root) NOPASSWD: /usr/sbin/qm, /usr/sbin/pct
   EOF
   chmod 0440 /etc/sudoers.d/nut-qm
   visudo -cf /etc/sudoers.d/nut-qm
   ```
   *(Убедитесь, что команда `visudo` вернула `/etc/sudoers.d/nut-qm: parsed OK`).*

10. **Создайте скрипт `/usr/local/bin/upssched-cmd` для автоматического запуска ВМ и LXC при восстановлении питания:**
    ```bash
    cat << 'EOF' > /usr/local/bin/upssched-cmd
    #!/bin/bash
    case $1 in
        power_restored)
            logger -t upssched-cmd "Питание от сети восстановлено. Проверяем и запускаем ВМ и контейнеры..."
            sleep 10
            
            if sudo /usr/sbin/qm status 100 | grep -q "stopped"; then
                logger -t upssched-cmd "Запуск TrueNAS (VM 100)..."
                /usr/bin/script -q -c "sudo /usr/sbin/qm start 100" /dev/null 2>&1 | logger -t upssched-cmd
            else
                logger -t upssched-cmd "VM 100 не в статусе stopped (текущий: $(sudo /usr/sbin/qm status 100))"
            fi
            
            sleep 30
            
            if sudo /usr/sbin/qm status 101 | grep -q "stopped"; then
                logger -t upssched-cmd "Запуск Ubuntu (VM 101)..."
                /usr/bin/script -q -c "sudo /usr/sbin/qm start 101" /dev/null 2>&1 | logger -t upssched-cmd
            else
                logger -t upssched-cmd "VM 101 не в статусе stopped (текущий: $(sudo /usr/sbin/qm status 101))"
            fi

            if sudo /usr/sbin/pct status 102 | grep -q "stopped"; then
                logger -t upssched-cmd "Запуск Jellyfin (LXC 102)..."
                /usr/bin/script -q -c "sudo /usr/sbin/pct start 102" /dev/null 2>&1 | logger -t upssched-cmd
            else
                logger -t upssched-cmd "LXC 102 не в статусе stopped (текущий: $(sudo /usr/sbin/pct status 102))"
            fi
            ;;
    esac
    EOF
    chmod +x /usr/local/bin/upssched-cmd
    ```
    *(Примечание: обертка `/usr/bin/script -q -c "..." /dev/null` создает виртуальный псевдотерминал (PTY), который требуется командам `qm start` и `pct start` при запуске из фонового демона, чтобы избежать ошибки `failed to tcsetpgrp: Inappropriate ioctl for device`).*

11. **Ограничьте права доступа к конфигурационным файлам с паролями и перезапустите службы:**
    ```bash
    chown root:nut /etc/nut/*
    chmod 640 /etc/nut/*
    systemctl restart nut-driver.target nut-server nut-monitor
    systemctl enable nut-server nut-monitor
    ```

12. **Проверьте работу ИБП и тестовый запуск скрипта:**
    ```bash
    upsc cyberpower@localhost
    ```
    В выводе должны отобразиться параметры батареи (`battery.charge`, `battery.runtime`, `ups.status: OL`). Проверить скрипт автозапуска ВМ и LXC можно командой (в условиях отсутствия терминала, аналогично демону):
    ```bash
    su -s /bin/bash nut -c "/usr/local/bin/upssched-cmd power_restored" < /dev/null
    journalctl -t upssched-cmd -n 10 --no-pager
    ```

---

### Шаг 2. Настройка клиента (Slave) в TrueNAS

1. **Проверьте сетевую доступность NUT-сервера из консоли TrueNAS.** Откройте в веб-интерфейсе TrueNAS **System** -> **Shell** и выполните:
   ```bash
   upsc cyberpower@192.168.89.201
   ```
   Если вывод возвращает данные о состоянии ИБП, сетевой доступ работает корректно.

2. **Настройте службу UPS в веб-интерфейсе TrueNAS:**
   * Перейдите в **System** -> **Services**, найдите службу **UPS** и нажмите на иконку карандаша (**Edit**).
   * **UPS Mode:** выберите `Slave`.
   * **Identifier:** введите `cyberpower` (имя должно строго совпадать с именем секции в `[cyberpower]` на Proxmox).
   * **Remote Host:** укажите IP-адрес Proxmox `192.168.89.201`.
   * **Remote Port:** `3493`.
   * **Monitor User:** введите `upsslave`.
   * **Monitor Password:** укажите ваш `ПАРОЛЬ_SLAVE`.
   * **Shutdown Mode:** выберите `UPS goes on battery` (выключение по таймеру после перехода на батарею).
   * **Shutdown Timer:** укажите `240` (система начнет корректное завершение работы через 4 минуты после отключения электричества, если питание не восстановится).
   * **Shutdown Command:** оставьте по умолчанию (`/sbin/shutdown -P now` или `midclt call system.shutdown`).
   * **Power Off UPS:** снимите галочку (отключать питание розеток ИБП должен только Master-хост Proxmox в самом конце).
   * Нажмите **Save**.

3. **Запустите службу UPS:**
   * В списке **System** -> **Services** переведите переключатель напротив **UPS** в положение **Running** и поставьте галочку **Start Automatically**.
   * Теперь в разделе **Reporting** -> **UPS** начнет собираться статистика заряда батареи, нагрузки и напряжения.

---

### Шаг 3. Настройка клиента (Slave) в Ubuntu Server

Чтобы виртуальная машина с Docker-контейнерами и сетевыми дисками NFS выключалась самой первой (через 2 минуты после пропажи сети), установите клиент NUT в Ubuntu:

1. **Подключитесь к Ubuntu по SSH и установите `nut-client`:**
   ```bash
   sudo apt update && sudo apt install -y nut-client
   ```

2. **Задайте режим клиента в `/etc/nut/nut.conf`:**
   ```bash
   echo "MODE=netclient" | sudo tee /etc/nut/nut.conf
   ```

3. **Настройте подключение к Proxmox и таймер выключения в `/etc/nut/upsmon.conf`:**
   ```bash
   sudo tee /etc/nut/upsmon.conf > /dev/null << 'EOF'
   MONITOR cyberpower@192.168.89.201 1 upsslave ПАРОЛЬ_SLAVE secondary
   MINSUPPLIES 1
   SHUTDOWNCMD "/sbin/shutdown -h +0"
   NOTIFYCMD /usr/sbin/upssched
   POLLFREQ 5
   POLLFREQALERT 5
   HOSTSYNC 15
   DEADTIME 25
   NOTIFYFLAG ONBATT SYSLOG+WALL+EXEC
   NOTIFYFLAG ONLINE SYSLOG+WALL+EXEC
   EOF
   ```

4. **Настройте таймер отключения через 120 секунд работы от батареи в `/etc/nut/upssched.conf`:**
   ```bash
   echo "d /var/run/nut 0755 nut nut -" | sudo tee /etc/tmpfiles.d/nut-run.conf
   sudo systemd-tmpfiles --create

   sudo tee /etc/nut/upssched.conf > /dev/null << 'EOF'
   CMDSCRIPT /bin/upssched-cmd
   PIPEFN /var/run/nut/upssched.pipe
   LOCKFN /var/run/nut/upssched.lock
   AT ONBATT * START-TIMER earlyshutdown 120
   AT ONLINE * CANCEL-TIMER earlyshutdown
   EOF
   ```

5. **Создайте скрипт выполнения команды выключения `/bin/upssched-cmd`:**
   ```bash
   sudo tee /bin/upssched-cmd > /dev/null << 'EOF'
   #!/bin/bash
   case $1 in
       earlyshutdown)
           logger -t upssched-cmd "Отключение питания более 2 минут — выключаем Ubuntu Server"
           /sbin/upsmon -c fsd
           ;;
   esac
   EOF
   sudo chmod +x /bin/upssched-cmd
   ```

6. **Перезапустите службу мониторинга в Ubuntu:**
   ```bash
   sudo chown root:nut /etc/nut/* && sudo chmod 640 /etc/nut/*
   sudo systemctl restart nut-monitor
   sudo systemctl enable nut-monitor
   ```

---

### Итоговый порядок действий при отключении и возврате электричества

1. **0:00** — Пропадает электричество, ИБП переходит на батарею (`OB`).
2. **2:00** — Ubuntu Server (`VM 101`) корректно останавливает Docker-контейнеры, отмонтирует папку TrueNAS по NFS и выключается.
3. **4:00** — TrueNAS (`VM 100`) останавливает службы, сбрасывает кэш ZFS на диски, экспортирует пул `tank` и выключается.
4. **Сценарий А (электричество вернулось до разряда ИБП до 30%):** Proxmox VE фиксирует переход на сеть (`ONLINE`), выдерживает паузу 10 секунд, запускает TrueNAS (`VM 100`), ждет 30 секунд и запускает Ubuntu (`VM 101`) и Jellyfin (`LXC 102`).
5. **Сценарий Б (длительное отключение, заряд ИБП < 30% или остаток < 5 минут):** Proxmox VE корректно останавливает контейнер Jellyfin (`LXC 102`), отправляет команду на полное завершение работы, выключается сам и отключает подачу питания на розетки ИБП. После восстановления электропитания BIOS материнской платы (`AC BACK: Always On`) автоматически включает сервер, Proxmox загружается и запускает ВМ и контейнеры согласно порядку `Start/Shutdown order` (`1` -> `2`).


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
