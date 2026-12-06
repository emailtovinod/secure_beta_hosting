#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Prepare a fresh Ubuntu/Debian (incl. Raspberry Pi OS 64-bit) host for the beta stack.
#   - Docker Engine + Compose plugin (official repo)
#   - UFW: deny all inbound except SSH from your LAN
#   - unattended-upgrades for security patches
#   - Docker log rotation defaults
#   - a dedicated non-root 'beta' user in the docker group
# Run as a sudo-capable user:  sudo bash scripts/bootstrap-host.sh
# Idempotent: safe to re-run.
# ---------------------------------------------------------------------------
set -euo pipefail

LAN_CIDR="${LAN_CIDR:-192.168.0.0/16}"     # adjust to your LAN, e.g. 192.168.1.0/24
DEPLOY_USER="${DEPLOY_USER:-beta}"

if [[ $EUID -ne 0 ]]; then echo "run with sudo"; exit 1; fi
. /etc/os-release

echo "== packages"
apt-get update -y
apt-get install -y ca-certificates curl gnupg ufw unattended-upgrades apt-listchanges python3 python3-yaml sqlite3 jq

echo "== docker"
if ! command -v docker >/dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/${ID}/gpg" | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  chmod a+r /etc/apt/keyrings/docker.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
mkdir -p /etc/docker
cat > /etc/docker/daemon.json <<'JSON'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" },
  "live-restore": true,
  "no-new-privileges": true
}
JSON
systemctl enable --now docker
systemctl restart docker

echo "== user"
if ! id "$DEPLOY_USER" >/dev/null 2>&1; then
  adduser --disabled-password --gecos "" "$DEPLOY_USER"
fi
usermod -aG docker "$DEPLOY_USER"

echo "== firewall (inbound: SSH from ${LAN_CIDR} only; everything else denied; outbound allowed)"
ufw --force reset >/dev/null
ufw default deny incoming
ufw default allow outgoing
ufw allow from "$LAN_CIDR" to any port 22 proto tcp comment 'SSH from LAN'
ufw --force enable
ufw status verbose

echo "== ssh hardening (key-only)"
mkdir -p /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/90-beta.conf <<'CONF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
X11Forwarding no
CONF
if [[ ! -s "/home/${DEPLOY_USER}/.ssh/authorized_keys" && ! -s /root/.ssh/authorized_keys ]]; then
  echo "!! No authorized_keys found for ${DEPLOY_USER} or root. Add your public key BEFORE reconnecting, e.g.:"
  echo "   sudo -u ${DEPLOY_USER} mkdir -p /home/${DEPLOY_USER}/.ssh && echo '<your key>' | sudo tee /home/${DEPLOY_USER}/.ssh/authorized_keys"
  echo "   Then: sudo systemctl reload ssh"
else
  systemctl reload ssh || systemctl reload sshd || true
fi

echo "== unattended upgrades"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
CONF
sed -i 's|^//\s*"${distro_id}:${distro_codename}-updates";|        "${distro_id}:${distro_codename}-updates";|' /etc/apt/apt.conf.d/50unattended-upgrades || true
sed -i 's|^//Unattended-Upgrade::Automatic-Reboot "false";|Unattended-Upgrade::Automatic-Reboot "true";|' /etc/apt/apt.conf.d/50unattended-upgrades || true
sed -i 's|^//Unattended-Upgrade::Automatic-Reboot-Time "02:00";|Unattended-Upgrade::Automatic-Reboot-Time "04:30";|' /etc/apt/apt.conf.d/50unattended-upgrades || true
systemctl enable --now unattended-upgrades

echo "== time sync"
timedatectl set-ntp true || true

echo
echo "Done. Next: log in as ${DEPLOY_USER}, clone the repo, copy deploy/.env.example → deploy/.env, and follow RUNBOOK.md Phase 2 onwards."
