#!/usr/bin/env python3
"""
lab.py: Pembangun & penguji lab Load Balancing NGINX di GNS3
(4 x Ubuntu 24.04 cloud-image QEMU node)

Subcommand:
    build     buat project GNS3 + 4 VM + switch + uplink
    start     nyalakan semua node
    stop      matikan semua node
    status    tampilkan status node
    verify    jalankan seluruh pengujian (RR, WRR, least_conn, failover, ab)
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
LAB = Path(__file__).resolve().parent
CI_DIR = LAB / "cloud-init"
SEED_DIR = LAB / "seeds"
DISK_DIR = HOME / "GNS3" / "images" / "QEMU" / "lab"
BASE_IMG = HOME / "GNS3" / "images" / "QEMU" / "noble-server-cloudimg-amd64.img"
SSH_KEY = HOME / ".ssh" / "lab_gns3"
GNS3SERVER = HOME / ".local" / "bin" / "gns3server"
SERVER_CONF = HOME / ".config" / "GNS3" / "2.2" / "gns3_server.conf"
API = "http://127.0.0.1:3080/v2"
PROJECT_NAME = "TugasLoadBalance"

SSH_OPTS = ["-i", str(SSH_KEY), "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
            "-o", "ConnectTimeout=5"]

PASSWD_HASH = ("$6$JNGKhYw3kHD9wwYJ$YzCFV2vcOxNprEbeBJYdZPCfB3BUxwq3mzxxDP4tMbbDAMz/"
               "AU0u1fJeNzjNnpkhRt/jdVjg0dhk/HqTNLcA61")

NODES = [
    dict(name="vm-lb",     ip="192.168.100.10", up="192.168.122.10",
         mac0="52:54:00:aa:00:10", mac1="52:54:00:bb:00:10", ram=768,
         x=-260, y=-80, role="lb"),
    dict(name="vm-web1",   ip="192.168.100.11", up="192.168.122.11",
         mac0="52:54:00:aa:00:11", mac1="52:54:00:bb:00:11", ram=768,
         x=60, y=-240, role="web1"),
    dict(name="vm-web2",   ip="192.168.100.12", up="192.168.122.12",
         mac0="52:54:00:aa:00:12", mac1="52:54:00:bb:00:12", ram=768,
         x=60, y=80, role="web2"),
]
NODE_BY_NAME = {n["name"]: n for n in NODES}


# ----------------------------------------------------------------------
# util
# ----------------------------------------------------------------------
def run(cmd, check=True, **kw):
    return subprocess.run(cmd, check=check, text=True,
                          capture_output=True, **kw)


def api(method, path, body=None, timeout=60):
    url = API + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise RuntimeError(f"{method} {path} -> {e.code}: {detail}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"GNS3 server tidak bisa dihubungi: {e}") from e


def ssh(node, command, timeout=120, check=True):
    n = NODE_BY_NAME[node] if isinstance(node, str) else node
    return subprocess.run(["ssh", *SSH_OPTS, f"ubuntu@{n['up']}", command],
                          text=True, capture_output=True, timeout=timeout,
                          check=check)


def wait_ssh(node, timeout=600):
    n = NODE_BY_NAME[node]
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = ssh(n, "echo READY", timeout=15, check=False)
        if r.returncode == 0 and "READY" in r.stdout:
            return True
        time.sleep(3)
    return False


# ----------------------------------------------------------------------
# cloud-init
# ----------------------------------------------------------------------
def netplan(n):
    return f"""version: 2
ethernets:
  lab0:
    match:
      macaddress: "{n['mac0']}"
    set-name: lab0
    dhcp4: false
    optional: true
    addresses: [{n['ip']}/24]
  uplink0:
    match:
      macaddress: "{n['mac1']}"
    set-name: uplink0
    dhcp4: false
    addresses: [{n['up']}/24]
    routes:
      - to: default
        via: 192.168.122.1
        metric: 100
    nameservers:
      addresses: [1.1.1.1, 8.8.8.8]
"""


def userdata_base(n, packages, write_files, runcmd):
    key = (SSH_KEY.with_suffix(".pub")).read_text().strip()
    files = ""
    for f in write_files:
        files += f"""  - path: {f['path']}
    permissions: '{f.get('perms', '0644')}'
    owner: root:root
    content: |
{indent(f['content'], 6)}
"""
    rc = "\n".join(f"  - {c}" for c in runcmd)
    return f"""#cloud-config
hostname: {n['name']}
preserve_hostname: false
manage_etc_hosts: true
ssh_pwauth: false
disable_root: true
users:
  - name: ubuntu
    gecos: Ubuntu
    groups: [adm, sudo]
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    shell: /bin/bash
    lock_passwd: false
    passwd: "{PASSWD_HASH}"
    ssh_authorized_keys:
      - {key}
package_update: true
packages:
{chr(10).join('  - ' + p for p in packages)}
write_files:
{files}runcmd:
{rc}
"""


def indent(text, spaces):
    pad = " " * spaces
    return "\n".join(pad + line if line.strip() else "" for line in text.splitlines())


LB_CONF_RR = """upstream backend_cluster {
    # Algoritma default: Round Robin
    server 192.168.100.11:80 max_fails=3 fail_timeout=10s;
    server 192.168.100.12:80 max_fails=3 fail_timeout=10s;
}

server {
    listen 80;
    server_name _;

    location / {
        proxy_pass http://backend_cluster;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # Pengaturan timeout untuk mempercepat deteksi kegagalan backend
        proxy_connect_timeout 2s;
        proxy_read_timeout 5s;
        proxy_next_upstream error timeout invalid_header http_502 http_503 http_504;
        proxy_next_upstream_tries 3;
    }
}
"""

LB_CONF_WRR = """upstream backend_cluster {
    server 192.168.100.11:80 weight=3 max_fails=3 fail_timeout=10s;
    server 192.168.100.12:80 weight=1 max_fails=3 fail_timeout=10s;
}

server {
    listen 80;
    server_name _;

    location / {
        proxy_pass http://backend_cluster;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 2s;
        proxy_read_timeout 5s;
        proxy_next_upstream error timeout invalid_header http_502 http_503 http_504;
        proxy_next_upstream_tries 3;
    }
}
"""

LB_CONF_LC = """upstream backend_cluster {
    least_conn;
    server 192.168.100.11:80 max_fails=3 fail_timeout=10s;
    server 192.168.100.12:80 max_fails=3 fail_timeout=10s;
}

server {
    listen 80;
    server_name _;

    location / {
        proxy_pass http://backend_cluster;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 2s;
        proxy_read_timeout 5s;
        proxy_next_upstream error timeout invalid_header http_502 http_503 http_504;
        proxy_next_upstream_tries 3;
    }
}
"""

LB_SET_ALGO = """#!/usr/bin/env bash
# lb-set-algo roundrobin|weighted|leastconn
set -euo pipefail
case "${1:-}" in
  roundrobin) SRC=/usr/local/share/lb/roundrobin.conf ;;
  weighted)   SRC=/usr/local/share/lb/weighted.conf ;;
  leastconn)  SRC=/usr/local/share/lb/leastconn.conf ;;
  *) echo "usage: lb-set-algo roundrobin|weighted|leastconn" >&2; exit 1 ;;
esac
install -m 0644 "$SRC" /etc/nginx/sites-available/load-balancer.conf
nginx -t >/dev/null 2>&1
systemctl reload nginx
echo "algoritma aktif: $1"
"""

RES_SAMPLE = """#!/usr/bin/env bash
# res-sample <jumlah_sample> <interval_detik>
n=${1:-60}; iv=${2:-0.5}
pt=0; pi=0
for _ in $(seq "$n"); do
  read -r _ u ni sy id io irq sirq st _ < /proc/stat
  t=$((u+ni+sy+id+io+irq+sirq+st)); i=$((id+io))
  if [ "$pt" -eq 0 ]; then cpu=0; else dt=$((t-pt)); di=$((i-pi)); cpu=$(( 100*(dt-di)/dt )); fi
  mem=$(free -m | awk '/^Mem:/ {printf "%d", ($3*100)/$2}')
  echo "$(date +%s.%N) cpu=$cpu mem=$mem"
  pt=$t; pi=$i
  sleep "$iv"
done
"""


def index_html(num, ip):
    return f"""<!DOCTYPE html>
<html>
<head><title>Backend Server {num}</title></head>
<body style="font-family: sans-serif; text-align: center; margin-top: 50px;">
    <h1>Respons dari BACKEND SERVER {num} (vm-web{num})</h1>
    <p>IP Address: {ip}</p>
</body>
</html>
"""


def gen_cloudinit():
    CI_DIR.mkdir(parents=True, exist_ok=True)
    for n in NODES:
        d = CI_DIR / n["name"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "meta-data").write_text(
            f"instance-id: {n['name']}-iid001\nlocal-hostname: {n['name']}\n")
        (d / "network-config").write_text(netplan(n))

        if n["role"] == "lb":
            files = [
                dict(path="/etc/nginx/sites-available/load-balancer.conf", content=LB_CONF_RR),
                dict(path="/usr/local/share/lb/roundrobin.conf", content=LB_CONF_RR),
                dict(path="/usr/local/share/lb/weighted.conf", content=LB_CONF_WRR),
                dict(path="/usr/local/share/lb/leastconn.conf", content=LB_CONF_LC),
                dict(path="/usr/local/bin/lb-set-algo", content=LB_SET_ALGO, perms="0755"),
                dict(path="/usr/local/bin/res-sample", content=RES_SAMPLE, perms="0755"),
            ]
            rc = [
                "rm -f /etc/nginx/sites-enabled/default",
                "ln -sf /etc/nginx/sites-available/load-balancer.conf /etc/nginx/sites-enabled/load-balancer.conf",
                "nginx -t",
                "systemctl enable --now nginx",
                "systemctl reload nginx",
                "hostnamectl set-hostname vm-lb",
            ]
            ud = userdata_base(n, ["nginx", "htop", "curl", "net-tools"], files, rc)

        elif n["role"] in ("web1", "web2"):
            num = 1 if n["role"] == "web1" else 2
            files = [
                dict(path="/var/www/html/index.html", content=index_html(num, n["ip"])),
                dict(path="/usr/local/bin/res-sample", content=RES_SAMPLE, perms="0755"),
            ]
            rc = ["systemctl enable --now nginx",
                  f"hostnamectl set-hostname vm-web{num}"]
            ud = userdata_base(n, ["nginx", "htop", "curl", "net-tools"], files, rc)

        else:
            raise SystemExit(f"role tidak dikenal: {n['role']} ({n['name']})")

        (d / "user-data").write_text(ud)


def build_seeds():
    geniso = shutil.which("genisoimage")
    xorriso = shutil.which("xorriso")
    if not geniso and not xorriso:
        sys.exit("genisoimage/xorriso belum ada, jalankan setup/00-deps.sh dulu")
    SEED_DIR.mkdir(parents=True, exist_ok=True)
    for n in NODES:
        d = CI_DIR / n["name"]
        out = SEED_DIR / f"{n['name']}-seed.iso"
        common = ["-output", str(out), "-volid", "CIDATA",
                  "-joliet", "-rock", "user-data", "meta-data", "network-config"]
        if geniso:
            cmd = [geniso, "-quiet", *common]
        else:
            cmd = [xorriso, "-as", "mkisofs", "-quiet", *common]
        run(cmd, cwd=d)
        print(f"  seed: {out} ({out.stat().st_size // 1024} KiB)")


def build_disks():
    if not shutil.which("qemu-img"):
        sys.exit("qemu-img belum ada, jalankan setup/00-deps.sh dulu")
    DISK_DIR.mkdir(parents=True, exist_ok=True)
    # base image diperbesar sekali ke 10G (spesifikasi lab)
    size = run(["qemu-img", "info", "--output=json", str(BASE_IMG)])
    info = json.loads(size.stdout)
    if info["virtual-size"] < 10 * 1024 ** 3:
        print("  resize base image -> 10G")
        run(["qemu-img", "resize", str(BASE_IMG), "10G"])
    for n in NODES:
        ov = DISK_DIR / f"{n['name']}.qcow2"
        if not ov.exists():
            run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2",
                 "-b", str(BASE_IMG), str(ov)])
            print(f"  disk: {ov}")
        else:
            print(f"  disk: {ov} (sudah ada)")


# ----------------------------------------------------------------------
# GNS3 server
# ----------------------------------------------------------------------
def write_server_conf():
    SERVER_CONF.parent.mkdir(parents=True, exist_ok=True)
    if not SERVER_CONF.exists():
        SERVER_CONF.write_text(
            "[Server]\nhost = 127.0.0.1\nport = 3080\n\n"
            "[QEMU]\nenable_kvm = true\nrequire_kvm = false\n")
        print(f"  konfigurasi server: {SERVER_CONF}")


def server_up():
    try:
        api("GET", "/version", timeout=3)
        return True
    except Exception:
        return False


def ensure_server():
    write_server_conf()
    if server_up():
        print("  gns3server sudah berjalan")
        return
    print("  menjalankan gns3server --local ...")
    log = LAB / "gns3server.log"
    subprocess.Popen([str(GNS3SERVER), "--local"],
                     stdout=open(log, "w"), stderr=subprocess.STDOUT,
                     start_new_session=True)
    for _ in range(60):
        time.sleep(1)
        if server_up():
            print("  gns3server siap di 127.0.0.1:3080")
            return
    sys.exit(f"gns3server gagal start, cek {log}")


# ----------------------------------------------------------------------
# project builder
# ----------------------------------------------------------------------
def ensure_project():
    for p in api("GET", "/projects"):
        if p["name"] == PROJECT_NAME:
            if p["status"] != "opened":
                api("POST", f"/projects/{p['project_id']}/open")
            print(f"  pakai project lama: {PROJECT_NAME} ({p['project_id']})")
            return p["project_id"]
    p = api("POST", "/projects", {"name": PROJECT_NAME})
    print(f"  project dibuat: {PROJECT_NAME} ({p['project_id']})")
    return p["project_id"]


def delete_project():
    for p in api("GET", "/projects"):
        if p["name"] == PROJECT_NAME:
            print(f"  hapus project lama {p['project_id']}")
            api("POST", f"/projects/{p['project_id']}/close", timeout=120)
            for attempt in range(6):
                try:
                    api("DELETE", f"/projects/{p['project_id']}", timeout=120)
                    break
                except RuntimeError as e:
                    if attempt == 5:
                        raise
                    print(f"    project masih sibuk, ulangi ({str(e)[:60]}...)")
                    time.sleep(4)


def existing_nodes(pid):
    return {n["name"]: n for n in api("GET", f"/projects/{pid}/nodes")}


QEMU_BIN_DIR = HOME / "GNS3" / "qemu-bin"


def qemu_binary():
    """
    GNS3 mencari qemu-img di folder yang sama dengan binary QEMU.
    Di EL10 binary QEMU ada di /usr/libexec dan qemu-img di /usr/bin,
    jadi kita buat folder sandbox berisi symlink keduanya (tanpa root).
    """
    real = None
    for p in ("/usr/bin/qemu-system-x86_64", "/usr/libexec/qemu-kvm",
              "/usr/bin/qemu-kvm", "/usr/local/bin/qemu-system-x86_64"):
        if os.path.exists(p) and os.access(p, os.X_OK):
            real = p
            break
    if real is None:
        sys.exit("QEMU tidak ditemukan, jalankan setup/00-deps.sh")

    QEMU_BIN_DIR.mkdir(parents=True, exist_ok=True)
    link = QEMU_BIN_DIR / "qemu-kvm"
    if not link.exists():
        os.symlink(real, link)
    img = QEMU_BIN_DIR / "qemu-img"
    if not img.exists():
        real_img = shutil.which("qemu-img")
        if not real_img:
            sys.exit("qemu-img tidak ditemukan")
        os.symlink(real_img, img)
    return str(link)


def create_qemu_node(pid, n):
    props = {
        "ram": n["ram"], "cpus": 1, "adapters": 2,
        "adapter_type": "virtio-net-pci",
        "hda_disk_image": str(DISK_DIR / f"{n['name']}.qcow2"),
        "hda_disk_interface": "virtio",
        "hdb_disk_image": str(SEED_DIR / f"{n['name']}-seed.iso"),
        "hdb_disk_interface": "virtio",
        "console_type": "telnet",
        "qemu_path": qemu_binary(),
        "platform": "x86_64",
        "options": "-no-reboot",
        "on_close": "power_off",
        "boot_priority": "c",
        "usage": "Ubuntu 24.04 LTS cloud image",
        "custom_adapters": [
            {"adapter_number": 0, "mac_address": n["mac0"]},
            {"adapter_number": 1, "mac_address": n["mac1"]},
        ],
    }
    return api("POST", f"/projects/{pid}/nodes", {
        "name": n["name"], "node_type": "qemu", "compute_id": "local",
        "x": n["x"], "y": n["y"], "properties": props})


def create_lab_cloud(pid):
    """Switch L2 untuk 192.168.100.0/24 = Linux bridge br-lab di host."""
    ports = [{"name": f"lab{i + 1}", "port_number": i, "type": "ethernet",
              "interface": "br-lab"} for i in range(8)]
    return api("POST", f"/projects/{pid}/nodes", {
        "name": "LabLB-Net (br-lab)", "node_type": "cloud",
        "compute_id": "local", "x": -20, "y": -60,
        "properties": {"ports_mapping": ports}})


def create_cloud(pid):
    ports = [{"name": f"uplink{i + 1}", "port_number": i, "type": "ethernet",
              "interface": "virbr0"} for i in range(len(NODES))]
    return api("POST", f"/projects/{pid}/nodes", {
        "name": "Internet (virbr0)", "node_type": "cloud",
        "compute_id": "local", "x": -20, "y": 260,
        "properties": {"ports_mapping": ports}})


def link(pid, a, a_ad, a_port, b, b_ad, b_port):
    api("POST", f"/projects/{pid}/links", {"nodes": [
        {"node_id": a, "adapter_number": a_ad, "port_number": a_port},
        {"node_id": b, "adapter_number": b_ad, "port_number": b_port}]})


def build_project():
    if not Path("/sys/class/net/br-lab").exists():
        sys.exit("bridge br-lab belum ada. Jalankan: sudo bash setup/00-deps.sh")
    gen_cloudinit()
    print("== image & seed ==")
    build_disks()
    build_seeds()
    print("== gns3 server ==")
    ensure_server()
    delete_project()
    pid = ensure_project()
    print("== node ==")
    nodes = {}
    for i, n in enumerate(NODES):
        node = create_qemu_node(pid, n)
        nodes[n["name"]] = node
        print(f"  qemu: {n['name']} ({n['ip']}) -> {node['node_id'][:8]}")
    sw = create_lab_cloud(pid)
    cloud = create_cloud(pid)
    print("  switch L2: br-lab (cloud node LabLB-Net)")
    print("  uplink   : virbr0 (cloud node Internet)")
    print("== kabel ==")
    for i, n in enumerate(NODES):
        link(pid, nodes[n["name"]]["node_id"], 0, 0, sw["node_id"], 0, i)
        link(pid, nodes[n["name"]]["node_id"], 1, 0, cloud["node_id"], 0, i)
        print(f"  {n['name']}: lab0 -> br-lab port {i + 1}, uplink0 -> virbr0")
    print("selesai. jalankan: python3 lab/lab.py start")


# ----------------------------------------------------------------------
# lifecycle
# ----------------------------------------------------------------------
def project_id():
    for p in api("GET", "/projects"):
        if p["name"] == PROJECT_NAME:
            return p["project_id"]
    sys.exit("project belum dibangun. Jalankan: python3 lab/lab.py build")


def node_map(pid):
    return {n["name"]: n for n in api("GET", f"/projects/{pid}/nodes")}


def start_all():
    pid = project_id()
    if api("GET", f"/projects/{pid}")["status"] != "opened":
        api("POST", f"/projects/{pid}/open")
    for name, n in node_map(pid).items():
        if n.get("node_type") == "qemu" and n["status"] == "stopped":
            api("POST", f"/projects/{pid}/nodes/{n['node_id']}/start")
            print(f"  start {name}")
    print("== tunggu SSH + cloud-init ==")
    for n in NODES:
        ok = wait_ssh(n["name"])
        print(f"  {n['name']}: {'SSH OK' if ok else 'TIMEOUT'}")
        if not ok:
            sys.exit(f"{n['name']} tidak bisa diakses")
    for n in NODES:
        print(f"  cloud-init {n['name']} ...")
        r = ssh(n, "sudo cloud-init status --wait", timeout=900, check=False)
        print("   ", (r.stdout or r.stderr).strip().splitlines()[-1:] or "")
    print("semua node siap.")
    configure_lb()
    print("konfigurasi NGINX load balancer disinkronkan.")


def stop_all():
    pid = project_id()
    for name, n in node_map(pid).items():
        if n.get("node_type") == "qemu" and n["status"] != "stopped":
            api("POST", f"/projects/{pid}/nodes/{n['node_id']}/stop", timeout=120)
            print(f"  stop {name}")


def status():
    pid = project_id()
    for name, n in node_map(pid).items():
        print(f"  {name:12s} {n.get('node_type', ''):16s} {n['status']}")


# ----------------------------------------------------------------------
# verification
# ----------------------------------------------------------------------
def sh(node, cmd, timeout=120):
    r = ssh(node, cmd, timeout=timeout, check=False)
    return (r.stdout or "").strip(), (r.stderr or "").strip(), r.returncode


def set_algo(algo):
    out, err, rc = sh("vm-lb", f"sudo lb-set-algo {algo}")
    if rc != 0:
        raise RuntimeError(f"gagal set algo {algo}: {err}")
    return out


def backend_of(body):
    if "BACKEND SERVER 1" in body:
        return "web1"
    if "BACKEND SERVER 2" in body:
        return "web2"
    return "FAIL"


def host_cmd(cmd, timeout=600):
    r = subprocess.run(["bash", "-lc", cmd], text=True, capture_output=True,
                       timeout=timeout)
    return r.stdout, r.stderr, r.returncode


def count_requests(n, parallel=False):
    """jalankan n request dari HOST (192.168.100.1) ke LB, hitung backend"""
    if parallel:
        cmd = (f"seq {n} | xargs -P{n} -I{{}} curl -s -m 5 "
               f"http://192.168.100.10/ | grep -o 'BACKEND SERVER [12]'")
    else:
        cmd = (f"for i in $(seq {n}); do curl -s -m 5 http://192.168.100.10/ ; done "
               f"| grep -o 'BACKEND SERVER [12]'")
    out, err, rc = host_cmd(cmd, timeout=180)
    c = {"web1": out.count("BACKEND SERVER 1"), "web2": out.count("BACKEND SERVER 2")}
    c["fail"] = n - c["web1"] - c["web2"]
    return c


def truncate_logs():
    for w in ("vm-web1", "vm-web2"):
        sh(w, "sudo truncate -s 0 /var/log/nginx/access.log")


def log_counts():
    r = {}
    for w in ("vm-web1", "vm-web2"):
        out, _, _ = sh(w, "sudo wc -l < /var/log/nginx/access.log")
        r[w] = int(out.strip() or 0)
    return r


class _Monitor(threading.Thread):
    """Sampler request HTTP dari host ke load balancer."""

    def __init__(self):
        super().__init__(daemon=True)
        self.rows = []
        self._stop_event = threading.Event()

    def run(self):
        while not self._stop_event.is_set():
            ts = time.time()
            try:
                with urllib.request.urlopen("http://192.168.100.10/", timeout=3) as r:
                    body = r.read().decode(errors="replace")
                backend = backend_of(body)
            except Exception:
                backend = "FAIL"
            self.rows.append((ts, backend))
            time.sleep(0.3)

    def stop(self):
        self._stop_event.set()
        self.join(timeout=5)
        return self.rows


_MONITOR = None


def start_monitor():
    global _MONITOR
    _MONITOR = _Monitor()
    _MONITOR.start()


def stop_monitor():
    return _MONITOR.stop()


def failover_metrics(rows, t_action, recovery_action=None):
    """
    Ukur perilaku failover dari sudut pandang client (host):
      - failed_requests        : request yang benar-benar gagal/timeout
      - switch_after           : detik sampai 5 sampel berturut-turut tidak ke web1
      - last_web1_before_switch: detik trafik terakhir yang masih dilayani web1
      - web1_recovered_after   : detik web1 kembali melayani (setelah pulih)
    """
    rows = sorted(rows)
    after = [(t, b) for t, b in rows if t >= t_action]
    failures = sum(1 for _, b in after if b == "FAIL")

    switch = None
    for i in range(len(after) - 4):
        window = after[i:i + 5]
        if all(b not in ("web1", "FAIL") for _, b in window):
            switch = round(window[0][0] - t_action, 2)
            break

    cutoff = t_action + (switch if switch is not None else 1e9)
    before = [t for t, b in rows if b == "web1" and t <= cutoff]
    after_switch = [t for t, b in rows if b == "web1" and t > cutoff]
    return dict(
        failed_requests=failures,
        switch_after=switch,
        last_web1_before_switch=round(max(before) - t_action, 2) if before else None,
        web1_recovered_after=round(min(after_switch) - t_action, 2) if after_switch else None,
        samples=len(after),
        window_seconds=round(after[-1][0] - t_action, 1) if after else 0,
    )


def client_now():
    return time.time()


def host_mem():
    info = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        info[k] = int(v.split()[0]) // 1024
    return dict(available_mb=info.get("MemAvailable"),
                used_mb=info.get("MemTotal", 0) - info.get("MemAvailable", 0),
                swap_used_mb=info.get("SwapTotal", 0) - info.get("SwapFree", 0))


def run_sampler(node, seconds):
    sh(node, "kill $(cat /tmp/res.pid 2>/dev/null) 2>/dev/null; "
             "nohup bash /usr/local/bin/res-sample "
             f"{int(seconds / 0.5)} 0.5 > /tmp/res.log 2>&1 & echo $! > /tmp/res.pid; sleep 0.2")


def read_sampler(node):
    out, _, _ = sh(node, "cat /tmp/res.log; kill $(cat /tmp/res.pid 2>/dev/null) 2>/dev/null; true")
    cpu = [int(m) for m in re.findall(r"cpu=(\d+)", out)]
    mem = [int(m) for m in re.findall(r"mem=(\d+)", out)]
    return (max(cpu) if cpu else None, max(mem) if mem else None)


def wait_backends_ready(attempts=30):
    """Tunggu sampai LB benar-benar mendistribusikan ke kedua backend lagi."""
    for _ in range(attempts):
        out, _, _ = host_cmd("for i in $(seq 8); do curl -s -m 3 http://192.168.100.10/; done")
        if "BACKEND SERVER 1" in out and "BACKEND SERVER 2" in out:
            return True
        time.sleep(2)
    return False


def push_file(node, path, content):
    b64 = base64.b64encode(content.encode()).decode()
    sh(node, f"echo {b64} | base64 -d | sudo tee {path} >/dev/null")


def configure_lb():
    """Pastikan konfigurasi NGINX di vm-lb sama dengan versi terbaru di lab.py."""
    push_file("vm-lb", "/etc/nginx/sites-available/load-balancer.conf", LB_CONF_RR)
    push_file("vm-lb", "/usr/local/share/lb/roundrobin.conf", LB_CONF_RR)
    push_file("vm-lb", "/usr/local/share/lb/weighted.conf", LB_CONF_WRR)
    push_file("vm-lb", "/usr/local/share/lb/leastconn.conf", LB_CONF_LC)
    push_file("vm-lb", "/usr/local/bin/lb-set-algo", LB_SET_ALGO)
    out, err, _ = sh("vm-lb", "sudo nginx -t && sudo systemctl reload nginx")
    if "successful" not in out + err:
        print("  PERINGATAN: reload nginx:", (out + " " + err).strip()[:200])


AB_PATTERNS = (
    ("rps", r"Requests per second:\s+([\d.]+)"),
    ("mean_ms", r"Time per request:\s+([\d.]+).*\[ms\]"),
    ("failed", r"Failed requests:\s+(\d+)"),
    ("complete", r"Complete requests:\s+(\d+)"),
)


def parse_ab(out):
    stats = {}
    for key, pat in AB_PATTERNS:
        m = re.search(pat, out)
        stats[key] = float(m.group(1)) if m else None
    return stats


def verify():
    configure_lb()
    pid = project_id()
    nodes = node_map(pid)
    res = {}

    print("\n=== 0. Cek konektivitas (client = host 192.168.100.1) ===")
    for target in ("192.168.100.11", "192.168.100.12", "192.168.100.10"):
        out, _, _ = host_cmd(f"curl -s -m 5 -o /dev/null -w '%{{http_code}}' http://{target}/")
        print(f"  host -> {target}: HTTP {out}")

    print("\n=== 1. Round Robin (10 request) ===")
    set_algo("roundrobin")
    truncate_logs()
    c = count_requests(10)
    logs = log_counts()
    res["roundrobin"] = dict(requests=c, access_log=logs)
    print(f"  respons: web1={c['web1']} web2={c['web2']} gagal={c['fail']}")
    print(f"  access log: web1={logs['vm-web1']} web2={logs['vm-web2']}")

    print("\n=== 2. Weighted Round Robin 3:1 (8 request) ===")
    set_algo("weighted")
    truncate_logs()
    c = count_requests(8)
    logs = log_counts()
    res["weighted"] = dict(requests=c, access_log=logs)
    print(f"  respons: web1={c['web1']} web2={c['web2']} gagal={c['fail']}")
    print(f"  access log: web1={logs['vm-web1']} web2={logs['vm-web2']}")

    print("\n=== 3. Least Connections (10 request paralel) ===")
    set_algo("leastconn")
    truncate_logs()
    c = count_requests(10, parallel=True)
    logs = log_counts()
    res["leastconn"] = dict(requests=c, access_log=logs)
    print(f"  respons: web1={c['web1']} web2={c['web2']} gagal={c['fail']}")
    print(f"  access log: web1={logs['vm-web1']} web2={logs['vm-web2']}")

    print("\n=== 3b. Throughput per algoritma: ab -n 5000 -c 100 (3 ulangan) ===")
    res["throughput"] = {}
    algos = ["roundrobin", "weighted", "leastconn"]
    runs = {a: [] for a in algos}
    for rep in range(3):
        for algo in algos[rep:] + algos[:rep]:
            set_algo(algo)
            time.sleep(2)
            host_cmd("ab -q -n 1000 -c 100 http://192.168.100.10/ >/dev/null 2>&1")
            truncate_logs()
            out, err, rc = host_cmd("ab -n 5000 -c 100 http://192.168.100.10/ 2>&1", timeout=900)
            st = parse_ab(out)
            st["access_log"] = log_counts()
            runs[algo].append(st)
            print(f"  {algo:10s} ulangan {rep + 1}: RPS={st['rps']} "
                  f"mean={st['mean_ms']} ms gagal={st['failed']}")
    for algo in algos:
        rows = sorted(runs[algo], key=lambda x: x["rps"] or 0)
        mid = rows[len(rows) // 2]
        res["throughput"][algo] = dict(mid)
        logs = mid["access_log"]
        print(f"  {algo:10s} median: RPS={mid['rps']} mean={mid['mean_ms']} ms "
              f"web1={logs['vm-web1']} web2={logs['vm-web2']}")

    set_algo("roundrobin")

    print("\n=== 4. Failover A: service down (systemctl stop nginx di vm-web1) ===")
    start_monitor()
    time.sleep(3)
    t_action = client_now()
    sh("vm-web1", "sudo systemctl stop nginx")
    time.sleep(20)
    sh("vm-web1", "sudo systemctl start nginx")
    time.sleep(14)
    rows = stop_monitor()
    m = failover_metrics(rows, t_action)
    res["failover_service"] = m
    print(f"  request gagal dilihat client: {m['failed_requests']}/{m['samples']}")
    print(f"  request terakhir yang dilayani web1: {m['last_web1_before_switch']} s relatif tindakan")
    print(f"  trafik dialihkan penuh ke web2: +{m['switch_after']} s")
    print(f"  web1 melayani lagi setelah start: +{m['web1_recovered_after']} s")

    print("\n=== 5. Failover B: VM power off (node stop via GNS3 API) ===")
    start_monitor()
    time.sleep(3)
    t_action = client_now()
    api("POST", f"/projects/{pid}/nodes/{nodes['vm-web1']['node_id']}/stop")
    for _ in range(20):
        time.sleep(1)
        if not subprocess.run(["pgrep", "-f", "vm-web1.qcow2"],
                              capture_output=True).stdout:
            break
    down_at = round(client_now() - t_action, 2)
    print(f"  proses QEMU vm-web1 mati pada +{down_at} s")
    time.sleep(25)
    api("POST", f"/projects/{pid}/nodes/{nodes['vm-web1']['node_id']}/start")
    for _ in range(40):
        time.sleep(3)
        out, _, _ = sh("vm-web1", "systemctl is-active nginx")
        if "active" in out:
            break
    time.sleep(5)
    ready = wait_backends_ready()
    if ready:
        # biarkan monitor sempat mencatat web1 lagi (rotasi RR ~2 sampel/detik)
        time.sleep(8)
    rows = stop_monitor()
    m = failover_metrics(rows, t_action)
    m["qemu_down_after"] = down_at
    m["backends_ready"] = ready
    res["failover_poweroff"] = m
    print(f"  request gagal dilihat client: {m['failed_requests']}/{m['samples']}")
    print(f"  request terakhir yang dilayani web1: {m['last_web1_before_switch']} s relatif tindakan")
    print(f"  trafik dialihkan penuh ke web2: +{m['switch_after']} s")
    print(f"  web1 melayani lagi setelah boot: +{m['web1_recovered_after']} s")

    print("\n=== 6. Stress test: ab -n 5000 -c 100 ===")
    mem_before = host_mem()
    res["host_memory"] = dict(before=mem_before)
    print(f"  memori host sebelum tes: {mem_before}")
    set_algo("roundrobin")
    host_cmd("ab -q -n 100 -c 10 http://192.168.100.10/ >/dev/null 2>&1")  # pemanasan
    truncate_logs()
    for n in NODES:
        run_sampler(n["name"], 60)
    out, err, rc = host_cmd("ab -n 5000 -c 100 http://192.168.100.10/ 2>&1", timeout=900)
    print(out)
    stats = parse_ab(out)
    logs = log_counts()
    res["stress"] = dict(ab=stats, access_log=logs, per_node={})
    print(f"  RPS={stats['rps']} | mean={stats['mean_ms']} ms | failed={stats['failed']}")
    print(f"  distribusi access log: web1={logs['vm-web1']} web2={logs['vm-web2']}")
    for n in NODES:
        cpu, mem = read_sampler(n["name"])
        res["stress"]["per_node"][n["name"]] = dict(cpu_peak=cpu, mem_peak=mem)
        print(f"  {n['name']:10s} puncak CPU={cpu}% RAM={mem}%")

    mem_after = host_mem()
    res["host_memory"]["after"] = mem_after
    print(f"  memori host sesudah tes: {mem_after}")
    (LAB / "results.json").write_text(json.dumps(res, indent=2))
    print(f"\nhasil disimpan: {LAB / 'results.json'}")


# ----------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build", "start", "stop", "status", "verify"])
    a = ap.parse_args()
    {"build": build_project, "start": start_all, "stop": stop_all,
     "status": status, "verify": verify}[a.command]()


if __name__ == "__main__":
    main()
