# Ubuntu Server VM 101

## Виртуальная машина и SSH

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

## Docker и NFS для медиатеки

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

Для Immich также настройте [монтирование `safe/archive`](truenas.md#вариант-б-общая-папка-nfs-если-нужен-доступ-из-ubuntu-server-vm-101). После подготовки хранилища перейдите к [Docker Compose](../services/compose.md).
