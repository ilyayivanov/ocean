# ИБП CyberPower и порядок запуска гостей

В данной схеме хост **Proxmox VE** выступает главным сервером (**Master / Netserver**), к которому по USB подключен ИБП, а виртуальные машины **TrueNAS** и **Ubuntu** работают как сетевые клиенты (**Slave**). Контейнер **Jellyfin (LXC 102)** работает на ядре хоста, поэтому Proxmox автоматически остановит его перед собственным выключением.

При отключении электричества каждая система корректно завершает работу по собственному таймеру в строгом порядке: сначала останавливается **Ubuntu** (через 2 минуты), затем **TrueNAS** сбрасывает кэш ZFS и размонтирует диски (через 4 минуты), и последним выключается сам **Proxmox** вместе с **LXC 102** (при снижении заряда батареи до 30%). Если электричество вернулось раньше, чем выключился Proxmox, гипервизор автоматически запустит остановленные ВМ и LXC по событию возврата питания (`ONLINE`).

## Шаг 1. Настройка NUT-сервера (Master) и автозапуска ВМ/LXC на хосте Proxmox VE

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

## Шаг 2. Настройка клиента (Slave) в TrueNAS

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

## Шаг 3. Настройка клиента (Slave) в Ubuntu Server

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

## Итоговый порядок действий при отключении и возврате электричества

1. **0:00** — Пропадает электричество, ИБП переходит на батарею (`OB`).
2. **2:00** — Ubuntu Server (`VM 101`) корректно останавливает Docker-контейнеры, отмонтирует папку TrueNAS по NFS и выключается.
3. **4:00** — TrueNAS (`VM 100`) останавливает службы, сбрасывает кэш ZFS на диски, экспортирует пул `tank` и выключается.
4. **Сценарий А (электричество вернулось до разряда ИБП до 30%):** Proxmox VE фиксирует переход на сеть (`ONLINE`), выдерживает паузу 10 секунд, запускает TrueNAS (`VM 100`), ждет 30 секунд и запускает Ubuntu (`VM 101`) и Jellyfin (`LXC 102`).
5. **Сценарий Б (длительное отключение, заряд ИБП < 30% или остаток < 5 минут):** Proxmox VE корректно останавливает контейнер Jellyfin (`LXC 102`), отправляет команду на полное завершение работы, выключается сам и отключает подачу питания на розетки ИБП. После восстановления электропитания BIOS материнской платы (`AC BACK: Always On`) автоматически включает сервер, Proxmox загружается и запускает ВМ и контейнеры согласно порядку `Start/Shutdown order` (`1` -> `2`).
