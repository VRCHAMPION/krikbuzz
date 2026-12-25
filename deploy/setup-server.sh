#!/usr/bin/env bash
# Idempotent Ubuntu Server 24.04 LTS bootstrap for Krikbuzz Live (Azure Standard_B2als_v2).
# Installs Docker Engine + Compose plugin, enables UFW (22/80/443 only), adds 2 GiB swap,
# enables unattended security upgrades, and prepares /opt/krikbuzz directories.
#
# Usage: sudo ./deploy/setup-server.sh [operator-user]
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: run with sudo: sudo $0 [operator-user]" >&2
  exit 1
fi

OPERATOR="${1:-${SUDO_USER:-$USER}}"
APP_DIR="${APP_DIR:-/opt/krikbuzz}"
BACKUP_DIR="${BACKUP_DIR:-${APP_DIR}/backups}"
SWAP_SIZE_GB="${SWAP_SIZE_GB:-2}"

echo "==> Checking OS version..."
if [[ -r /etc/os-release ]]; then
  # shellcheck disable=SC1091
  source /etc/os-release
  echo "    Detected: ${PRETTY_NAME:-unknown}"
fi

echo "==> Installing base utilities and security updates..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends \
  ca-certificates \
  curl \
  git \
  gnupg \
  gzip \
  openssl \
  ufw \
  unattended-upgrades

dpkg-reconfigure -f noninteractive unattended-upgrades

if ! command -v docker >/dev/null 2>&1; then
  echo "==> Installing Docker Engine & Compose plugin from Docker's official apt repository..."
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo \
    "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu \
    $(. /etc/os-release && echo "${VERSION_CODENAME}") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y --no-install-recommends \
    docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

systemctl enable --now docker

if id "${OPERATOR}" >/dev/null 2>&1; then
  usermod -aG docker "${OPERATOR}"
  echo "==> Added ${OPERATOR} to docker group (re-login to take effect)."
fi

# 2 GiB swap gives extra headroom on a 4 GiB VM during container image builds.
if ! swapon --show | grep -q '/swapfile'; then
  echo "==> Creating ${SWAP_SIZE_GB}G swapfile..."
  fallocate -l "${SWAP_SIZE_GB}G" /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  if ! grep -q '^/swapfile ' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
fi

# Keep journald logs bounded on a 64 GB Standard SSD.
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/krikbuzz.conf <<'EOF'
[Journal]
SystemMaxUse=256M
RuntimeMaxUse=64M
EOF
systemctl restart systemd-journald || true

echo "==> Configuring UFW firewall (OpenSSH, HTTP 80, HTTPS 443 only)..."
ufw default deny incoming
ufw default allow outgoing
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 443/udp
ufw --force enable
ufw status verbose

echo "==> Preparing ${APP_DIR} and ${BACKUP_DIR}..."
install -d -m 0750 -o "${OPERATOR}" -g "${OPERATOR}" "${APP_DIR}" "${BACKUP_DIR}"

echo "==> Done. Next steps:"
echo "    1. Log out and back in so docker group membership applies."
echo "    2. Clone the repository into ${APP_DIR}/app."
echo "    3. Copy .env.production.example to ${APP_DIR}/app/.env.production (chmod 600) and fill secrets."
echo "    4. Ensure Azure NSG allows inbound TCP 22 (restrict to your IP), 80, and 443 (and UDP 443 optional)."
echo "    5. Run ./deploy/deploy.sh"
