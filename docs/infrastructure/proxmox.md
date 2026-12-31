# Proxmox VE на узле Ocean

Данная инструкция составлена с учетом следующей конфигурации оборудования:
* **Процессор:** Intel Core i5-14400 (10 ядер / 16 потоков, LGA 1700, встроенная графика Intel UHD Graphics 730)
* **Материнская плата:** Gigabyte B760M DS3H DDR4
* **Оперативная память:** 32 ГБ DDR4-3200 (2×16 ГБ Crucial)
* **Системный накопитель:** 512 ГБ NVMe SSD Kingston KC3000 (под гипервизор, диски ВМ и LXC)
* **Накопители для данных:** Жесткие диски WD Red Plus 4 ТБ (WD40EFPX)
* **Блок питания и корпус:** Cooler Master MWE Bronze 550W, корпус 1STPLAYER PROSTATION 8 MAX
* **ИБП:** CyberPower CP900EPFCLCD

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

Продолжите настройку [TrueNAS VM 100](truenas.md), [Ubuntu VM 101](ubuntu.md) и [Jellyfin LXC 102](../services/jellyfin.md).
