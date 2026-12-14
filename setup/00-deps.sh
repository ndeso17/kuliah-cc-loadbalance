#!/usr/bin/env bash
# ------------------------------------------------------------------
# 00-deps.sh: dependency instalasi GNS3 + QEMU + libvirt (IGOS Nusantara 26 / EL10)
# Jalankan SEKALI dengan sudo:
#     sudo bash setup/00-deps.sh
# Semua output dnf disimpan ke setup/dnf-install.log
# ------------------------------------------------------------------
set -uo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Harus dijalankan sebagai root: sudo bash $0" >&2
    exit 1
fi

TARGET_USER="${SUDO_USER:-mrksvt}"
DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG="$DIR/setup/dnf-install.log"
: > "$LOG"
chmod 666 "$LOG"

DNF=(dnf -y --setopt=skip_if_unavailable=True --disablerepo='igos-epel*' --disablerepo='cloudflare*')

log() { echo "$*" | tee -a "$LOG"; }
run_dnf() { "${DNF[@]}" install "$@" >>"$LOG" 2>&1; }

log "==> Repo aktif:"
dnf repolist --all >>"$LOG" 2>&1

CANDIDATES=(
    qemu-kvm qemu-kvm-core qemu-system-x86-core qemu-img
    libvirt libvirt-daemon-kvm libvirt-client
    cmake make gcc gcc-c++ libpcap-devel libcap
    genisoimage xorriso
    python3-pip python3-devel
    net-tools iproute openssh-clients
    httpd-tools telnet
    xcb-util-cursor mesa-libGL libxkbcommon-x11
    tar gzip unzip
)

echo "==> [1/5] Cek ketersediaan paket di repo"
INSTALL=()
for p in "${CANDIDATES[@]}"; do
    if rpm -q "$p" >/dev/null 2>&1; then
        continue                                # sudah terpasang
    elif dnf -q list --available "$p" >/dev/null 2>&1; then
        INSTALL+=("$p")
    else
        log "    TIDAK TERSEDIA di repo: $p"
    fi
done

if [[ ${#INSTALL[@]} -gt 0 ]]; then
    echo "==> [1/5] Install ${#INSTALL[@]} paket: ${INSTALL[*]}"
    if ! run_dnf "${INSTALL[@]}"; then
        echo "    transaksi gagal, muat ulang metadata lalu coba lagi..."
        "${DNF[@]}" clean metadata >>"$LOG" 2>&1
        run_dnf "${INSTALL[@]}" || true
    fi
fi

echo "==> [1b/5] Lengkapi QEMU bila nama paketnya berbeda"
if ! command -v qemu-system-x86_64 >/dev/null 2>&1; then
    for p in qemu-system-x86-core qemu-kvm-core qemu-kvm qemu-system-x86; do
        if dnf -q list --available "$p" >/dev/null 2>&1; then
            echo "    coba install $p"
            run_dnf "$p" && command -v qemu-system-x86_64 >/dev/null 2>&1 && break
        fi
    done
fi

echo "==> [2/5] Aktifkan libvirtd + jaringan NAT default (virbr0 = 192.168.122.1/24)"
systemctl enable --now libvirtd >>"$LOG" 2>&1

if ! virsh net-info default >/dev/null 2>&1; then
    if [[ -f /usr/share/libvirt/networks/default.xml ]]; then
        virsh net-define /usr/share/libvirt/networks/default.xml >>"$LOG" 2>&1
    else
        cat > /tmp/gns3-lab-default-net.xml <<'XMLEOF'
<network>
  <name>default</name>
  <forward mode='nat'/>
  <bridge name='virbr0' stp='on' delay='0'/>
  <ip address='192.168.122.1' netmask='255.255.255.0'>
    <dhcp>
      <range start='192.168.122.100' end='192.168.122.254'/>
    </dhcp>
  </ip>
</network>
XMLEOF
        virsh net-define /tmp/gns3-lab-default-net.xml >>"$LOG" 2>&1
    fi
fi
virsh net-autostart default >>"$LOG" 2>&1 || true
virsh net-start default >>"$LOG" 2>&1 || true

echo "==> [2b/5] Bridge L2 br-lab + IP host 192.168.100.1/24 (client = laptop)"
if ip link show br-lab >/dev/null 2>&1; then
    echo "    br-lab sudah ada"
elif command -v nmcli >/dev/null 2>&1; then
    nmcli connection add type bridge ifname br-lab con-name br-lab \
        ipv4.method disabled ipv6.method disabled bridge.stp no >>"$LOG" 2>&1
else
    ip link add br-lab type bridge
fi
ip link set br-lab up

# Host menjadi "client" lab: 192.168.100.1 di br-lab (tanpa gateway,
# supaya internet host tidak dialihkan lewat bridge lab).
if ! ip -4 -o addr show br-lab 2>/dev/null | grep -q "192.168.100.1/24"; then
    ip addr add 192.168.100.1/24 dev br-lab || true
fi
if command -v nmcli >/dev/null 2>&1; then
    nmcli connection modify br-lab \
        ipv4.method manual ipv4.addresses 192.168.100.1/24 \
        ipv4.gateway "" ipv4.never-default yes ipv6.method disabled >>"$LOG" 2>&1 || true
fi
ip -4 -o addr show br-lab | awk '{print "    host ip:", $4}'

echo "==> [3/5] Build ubridge (dipakai GNS3 untuk kabel/switch)"
if ! command -v ubridge >/dev/null 2>&1; then
    if ! command -v cmake >/dev/null 2>&1 || ! rpm -q libpcap-devel >/dev/null 2>&1; then
        echo "    PERINGATAN: cmake/libpcap-devel tidak ada, ubridge tidak bisa dibangun."
    else
        tmpdir="$(mktemp -d)"
        git clone --depth 1 https://github.com/GNS3/ubridge.git "$tmpdir/ubridge" >>"$LOG" 2>&1
        make -C "$tmpdir/ubridge" >>"$LOG" 2>&1
        install -m 0755 "$tmpdir/ubridge/ubridge" /usr/local/bin/ubridge
        rm -rf "$tmpdir"
    fi
else
    echo "    ubridge sudah ada: $(command -v ubridge)"
fi
[[ -x /usr/local/bin/ubridge ]] && setcap cap_net_raw,cap_net_admin+eip /usr/local/bin/ubridge

echo "==> [4/5] Hak akses"
usermod -aG kvm "$TARGET_USER" 2>/dev/null || true

echo "==> [4b/5] Alias SSH ke VM lab di ~$TARGET_USER/.ssh/config"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
SSH_DIR="$TARGET_HOME/.ssh"
SSH_CFG="$SSH_DIR/config"
mkdir -p "$SSH_DIR"
if ! grep -qx "Host vm-lb" "$SSH_CFG" 2>/dev/null; then
    cat >> "$SSH_CFG" <<'SSHEOF'

# Lab GNS3 Cloud Computing (TugasLoadBalance)
Host vm-lb
  HostName 192.168.122.10
  User ubuntu
  IdentityFile ~/.ssh/lab_gns3
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new

Host vm-web1
  HostName 192.168.122.11
  User ubuntu
  IdentityFile ~/.ssh/lab_gns3
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new

Host vm-web2
  HostName 192.168.122.12
  User ubuntu
  IdentityFile ~/.ssh/lab_gns3
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new

Host 192.168.122.*
  User ubuntu
  IdentityFile ~/.ssh/lab_gns3
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
SSHEOF
    chown "$TARGET_USER": "$SSH_CFG" 2>/dev/null || true
    chmod 600 "$SSH_CFG"
    echo "    alias vm-lb, vm-web1, vm-web2 ditambahkan ke $SSH_CFG"
else
    echo "    alias sudah ada di $SSH_CFG"
fi

echo "==> [5/5] Verifikasi"
MISSING=()
if ! command -v qemu-system-x86_64 >/dev/null 2>&1 && [[ ! -x /usr/libexec/qemu-kvm ]]; then
    echo "  MISSING qemu-system-x86_64 / /usr/libexec/qemu-kvm"
    MISSING+=("qemu")
fi
for bin in qemu-img virsh cmake; do
    if command -v "$bin" >/dev/null 2>&1; then
        echo "  OK      $bin -> $(command -v "$bin")"
    else
        echo "  MISSING $bin"
        MISSING+=("$bin")
    fi
done
if ! command -v genisoimage >/dev/null 2>&1 && ! command -v xorriso >/dev/null 2>&1; then
    echo "  MISSING genisoimage/xorriso"
    MISSING+=("iso-tool")
fi
[[ -x /usr/local/bin/ubridge ]] && echo "  OK      ubridge -> /usr/local/bin/ubridge" || { echo "  MISSING ubridge"; MISSING+=("ubridge"); }
echo -n "  virbr0  : "; ip -4 -o addr show virbr0 2>/dev/null | awk '{print $4}' || echo "TIDAK ADA"
echo -n "  libvirt : "; systemctl is-active libvirtd

echo
if [[ ${#MISSING[@]} -gt 0 ]]; then
    echo "BELUM LENGKAP: ${MISSING[*]}"
    echo "Detail error dnf: $LOG"
    exit 1
fi
echo "SELESAI. Kembali ke sesi agen dan bilang: lanjut"
