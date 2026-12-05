
#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# DEIZZEN VELTRIX - INSTALLATION SCRIPT
# Supported systems: Ubuntu and Debian
# ============================================================

APP_NAME="DEIZZEN VELTRIX"
APP_VERSION="2.1-protocols"

INSTALL_DIR="/opt/deizzen-veltrix"
APP_FILE="DEIZZEN_VELTRIX_v2.py"
BIN_FILE="/usr/local/bin/veltrix"

REPO_URL="https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-veltrix/main"

RED='\033[0;31m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[0;33m'
RESET='\033[0m'

info() {
    echo -e "${BLUE}[VELTRIX]${RESET} $*"
}

success() {
    echo -e "${GREEN}[SUCCESS]${RESET} $*"
}

warn() {
    echo -e "${YELLOW}[WARNING]${RESET} $*"
}

error() {
    echo -e "${RED}[ERROR]${RESET} $*" >&2
    exit 1
}

trap 'rc=$?; echo -e "${RED}[ERROR] Installation failed at line ${LINENO}. Exit code: ${rc}${RESET}" >&2; exit "$rc"' ERR

echo "============================================================"
echo "              DEIZZEN VELTRIX INSTALLER"
echo "============================================================"

# 1. Check permissions
if [[ "$EUID" -ne 0 ]]; then
    error "Please run this installer using sudo."
fi

# 2. Check operating system
if ! command -v apt-get >/dev/null 2>&1; then
    error "Ubuntu or Debian is required."
fi

if [[ ! -r /etc/os-release ]]; then
    error "Cannot identify the operating system."
fi

. /etc/os-release

case "${ID:-}" in
    ubuntu|debian)
        info "Supported operating system detected: $PRETTY_NAME"
        ;;
    *)
        error "Unsupported operating system: ${ID:-unknown}"
        ;;
esac

# 3. Update system packages
info "Updating package lists..."

export DEBIAN_FRONTEND=noninteractive

apt-get update

# 4. Install system dependencies
info "Installing required system packages..."

apt-get install -y --no-install-recommends \
    python3 \
    curl \
    ca-certificates \
    passwd \
    procps \
    iproute2 \
    systemd \
    cron \
    iptables \
    ufw \
    vnstat \
    openssl \
    qrencode

# 5. Verify Python
if ! command -v python3 >/dev/null 2>&1; then
    error "Python 3 installation failed."
fi

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)' \
    || error "Python 3.8 or newer is required."

success "Python requirement satisfied."

# 6. Create application directories
info "Preparing installation directories..."

install -d -o root -g root -m 0755 "$INSTALL_DIR"
install -d -o root -g root -m 0700 /etc/veltrix
install -d -o root -g root -m 0700 /etc/veltrix/certs
install -d -o root -g root -m 0700 /var/backups/veltrix

# 7. Download application
info "Downloading DEIZZEN VELTRIX..."

TEMP_FILE="$(mktemp "${INSTALL_DIR}/.${APP_FILE}.XXXXXX")"

cleanup() {
    if [[ -n "${TEMP_FILE:-}" && -f "$TEMP_FILE" ]]; then
        rm -f "$TEMP_FILE"
    fi
}

trap cleanup EXIT

curl --fail --location --silent --show-error \
    --retry 3 --retry-delay 2 \
    "${REPO_URL}/${APP_FILE}" \
    -o "$TEMP_FILE"

if [[ ! -s "$TEMP_FILE" ]]; then
    error "Application download failed or returned an empty file."
fi

success "Application downloaded."

# 8. Validate application syntax
info "Checking application syntax..."

python3 -m py_compile "$TEMP_FILE"

success "Python syntax check passed."

# 9. Preserve previous installation
if [[ -f "${INSTALL_DIR}/${APP_FILE}" ]]; then
    cp -a "${INSTALL_DIR}/${APP_FILE}" \
        "${INSTALL_DIR}/${APP_FILE}.previous"

    chmod 0640 "${INSTALL_DIR}/${APP_FILE}.previous"
fi

# 10. Install application
install -o root -g root -m 0750 \
    "$TEMP_FILE" "${INSTALL_DIR}/${APP_FILE}"

rm -f "$TEMP_FILE"
TEMP_FILE=""

success "Application installed."

# 11. Create application launcher
info "Creating Veltrix launcher..."

cat > "$BIN_FILE" <<'LAUNCHER'
#!/usr/bin/env bash
set -Eeuo pipefail

APP="/opt/deizzen-veltrix/DEIZZEN_VELTRIX_v2.py"

if [[ ! -r "$APP" ]]; then
    echo "DEIZZEN VELTRIX application not found." >&2
    exit 1
fi

if [[ "$EUID" -ne 0 ]]; then
    exec sudo python3 "$APP" "$@"
else
    exec python3 "$APP" "$@"
fi
LAUNCHER

chmod 0755 "$BIN_FILE"

success "Launcher created: veltrix"

# 12. Enable supporting services where available
if command -v systemctl >/dev/null 2>&1; then
    systemctl enable --now vnstat 2>/dev/null \
        || warn "vnStat could not be started automatically."

    systemctl enable --now cron 2>/dev/null \
        || warn "Cron could not be started automatically."
fi

# 13. Run application health check
info "Running application health check..."

set +e
python3 "${INSTALL_DIR}/${APP_FILE}" --check
CHECK_STATUS=$?
set -e

if [[ "$CHECK_STATUS" -ne 0 ]]; then
    error "Installation health check failed. Review the diagnostic messages."
fi

# 14. Remove temporary Python cache
rm -rf "${INSTALL_DIR}/__pycache__"

# 15. Installation summary
echo
echo "============================================================"
echo "       DEIZZEN VELTRIX INSTALLATION COMPLETED"
echo "============================================================"

echo "Application : ${INSTALL_DIR}/${APP_FILE}"
echo "Launcher    : ${BIN_FILE}"
echo "Version     : ${APP_VERSION}"

echo
echo "Start dashboard:"
echo "sudo veltrix"

echo
echo "Run diagnostics:"
echo "sudo veltrix --check"

echo "============================================================"

success "Installation process finished."
