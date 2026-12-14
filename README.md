# Lab Load Balancing NGINX di GNS3 (pengganti VirtualBox)

Replikasi jobsheet `TugasLoadBalance.pdf` memakai **GNS3 2.2.63 + QEMU/KVM**, bukan
Oracle VM VirtualBox. Topologi, alamat IP, algoritma, dan skenario pengujian tetap sama.
Hasil lengkap ada di [`LAPORAN.md`](LAPORAN.md) (laptop) dan
[`laporan/LAPORAN_AKHIR.md`](laporan/LAPORAN_AKHIR.md) (host `sae`), dengan data
mentah di `lab/results.json` (laptop) dan `lab/results-sae.json` (sae).

## Pemetaan lingkungan

| Jobsheet (VirtualBox) | Di sini (GNS3) |
|---|---|
| NAT Network `LabLB-Net` 192.168.100.0/24 | Linux bridge **`br-lab`** (switch L2 lab) |
| Gateway NAT 192.168.100.1 | Host laptop diberi **192.168.100.1/24** di `br-lab` |
| 4 VM Ubuntu Server 24.04 | 3 node QEMU (`vm-lb`, `vm-web1`, `vm-web2`) + **host sebagai client** |
| Konsol VM: jendela VirtualBox | Konsol: klik kanan node → **Console** (telnet) di GNS3 GUI |
| NIC keluar untuk internet | NIC **`uplink0`** tiap VM → Cloud node → `virbr0` (NAT libvirt) |
| IP statis via Netplan manual | Netplan otomatis dari **cloud-init** |
| RAM 768 MB sampai 1 GB per VM | 768 MB per VM (3 VM ≈ 2,3 GB, hemat ±1 GB tanpa VM client) |

### Peta IP

| Node | Peran | lab0 (jaringan lab) | uplink0 (manajemen/internet) |
|---|---|---|---|
| `vm-lb` | Load balancer NGINX | 192.168.100.10 | 192.168.122.10 |
| `vm-web1` | Backend 1 | 192.168.100.11 | 192.168.122.11 |
| `vm-web2` | Backend 2 | 192.168.100.12 | 192.168.122.12 |
| host | Client + ApacheBench (`ab`) | 192.168.100.1 | tidak ada |

Login VM: `ubuntu` / `ubuntu`, `sudo` tanpa password, SSH key `~/.ssh/lab_gns3` terpasang.

`setup/00-deps.sh` sekaligus menambahkan entri `~/.ssh/config` berikut, jadi cukup:

```bash
ssh vm-lb      # 192.168.122.10
ssh vm-web1    # 192.168.122.11
ssh vm-web2    # 192.168.122.12
```

Kalau entri belum ada, tambahkan manual atau pakai bentuk lengkap
`ssh -i ~/.ssh/lab_gns3 ubuntu@192.168.122.10`.

> `lab0` adalah jaringan praktikum yang diuji. `uplink0` hanya untuk internet dan akses
> SSH dari laptop, jadi tidak memengaruhi hasil load balancing.

## Perintah

```bash
# 1x saja (butuh sudo): QEMU/KVM, libvirt, virbr0, bridge br-lab, ubridge, ISO tools
sudo bash setup/00-deps.sh

# GNS3 server + GUI di venv ~/.local/share/gns3-venv (sudah terpasang)
bash setup/01-gns3-venv.sh

# bangun topologi: disk overlay + seed ISO cloud-init + project GNS3
python3 lab/lab.py build

# nyalakan VM + tunggu cloud-init selesai (~2-3 menit)
python3 lab/lab.py start

# uji semuanya: RR, WRR 3:1, least_conn, throughput 3 x 5000, failover A/B,
# stress ab -n 5000 -c 100, sampling CPU/RAM tiap VM + memori host
python3 lab/lab.py verify 2>&1 | tee lab/verify.log   # -> lab/results.json

# bangkitkan laporan akhir (md, docx, pdf) dari lab/results.json -> laporan/
python3 lab/report.py

# status / matikan
python3 lab/lab.py status
python3 lab/lab.py stop
```

Langkah pengujian manual yang runtut (per terminal, termasuk pengambilan
screenshot dan tabel pencatatan) ada di [PENGUJIAN.md](PENGUJIAN.md).

## Membuka GUI GNS3

```bash
gns3
```

Project **TugasLoadBalance** sudah ada di daftar project. GUI memakai server lokal yang
sama (`127.0.0.1:3080`). Konsol tiap VM bisa dibuka lewat klik kanan → Console.

## Mengubah algoritma di vm-lb

Helper sudah terpasang di dalam `vm-lb` (juga dipakai skrip verifikasi):

```bash
sudo lb-set-algo roundrobin
sudo lb-set-algo weighted     # bobot 3:1
sudo lb-set-algo leastconn
```

## Ringkasan hasil terakhir

Dua host menjalankan repo ini: laptop `mrksvt` (baseline) dan host `sae`
(IGOS Nusantara 26, 8 core, 7,6 GB RAM). Laporan akhir yang diserahkan dihasilkan
dari pengujian di `sae` dan tersimpan di `laporan/LAPORAN_AKHIR.{md,docx,pdf}`.

### Host `sae` (laporan akhir)

| Pengujian | Hasil |
|---|---|
| Round Robin (10 req / 5000 req) | 5 : 5 / 2500 : 2500; **3300 RPS**; 30,3 ms |
| Weighted 3:1 (8 req / 5000 req) | 6 : 2 / **3750 : 1250**; 2790 RPS; 35,8 ms |
| Least Connections (10 paralel / 5000 req) | 4 : 6 / 2618 : 2382; 3188 RPS; 31,4 ms |
| Failover A: `systemctl stop nginx` | transisi **0,08 s**, 0 gagal dari 114 sampel |
| Failover B: VM power off | transisi **0,69 s**, 0 gagal dari 144; web1 pulih **+45,0 s** |
| `ab -n 5000 -c 100` | **2680 RPS**, 37,3 ms, **0 failed**, 2500 : 2500 |
| Puncak CPU | vm-lb **98 %**, vm-web1 42 %, vm-web2 49 % |
| RAM host selama uji | tersedia 3507 → 3518 MB, **tanpa OOM** |

RPS host ini berfluktuasi sekitar 20 persen karena governor CPU `powersave` dan tiga
VM berjalan di satu laptop; tabel memakai median tiga ulangan. Angka lengkap:
`lab/results-sae.json`, log: `lab/verify-sae.log`.

### Laptop `mrksvt` (baseline)

| Pengujian | Hasil |
|---|---|
| Round Robin (10 req / 2000 req) | 5 : 5 / 1000 : 1000; 1838 RPS; 27,2 ms |
| Weighted 3:1 (8 req / 2000 req) | 6 : 2 / **1500 : 500**; 1796 RPS; 27,8 ms |
| Least Connections (10 paralel / 2000 req) | 5 : 5 / 1004 : 996; 1820 RPS; 27,5 ms |
| Failover A: `systemctl stop nginx` | transisi **0,35 s**, 0 request gagal |
| Failover B: VM power off | transisi **0,36 s**, 0 request gagal |
| `ab -n 5000 -c 100` | **1693 RPS**, 59,1 ms, **0 failed**, 2500 : 2500 |
| Puncak CPU | vm-lb **82 %**, vm-web1 52 %, vm-web2 52 % |
| RAM host selama uji | tersedia 6127 → 6111 MB, **tanpa OOM** |

Baris 2000 request pada tabel laptop diukur sebelum `lab/lab.py` memakai 5000 request
dengan pemanasan; jalankan ulang `verify` untuk angka dengan metode terbaru.

## Troubleshooting

| Gejala | Penyebab / solusi |
|---|---|
| `QEMU tidak ditemukan` | jalankan `sudo bash setup/00-deps.sh` |
| `Could not find qemu-img in ...` | sudah ditangani: `lab.py` membuat `~/GNS3/qemu-bin/` (symlink `qemu-kvm` + `qemu-img`) |
| GUI: `No module named 'sip'` lalu `Can't import Qt modules` | gns3-gui 2.2.63 butuh **PyQt6**, bukan PyQt5. Perbaiki: `~/.local/share/gns3-venv/bin/pip install PyQt6 PyQt6-sip` |
| Host tidak bisa `curl 192.168.100.10` | pastikan `br-lab` punya IP: `ip -4 addr show br-lab`; jika belum, jalankan ulang `setup/00-deps.sh` |
| GNS3 gagal membuat `ethernet_switch` | EL10 tidak punya Dynamips; lab ini memakai Cloud node → `br-lab` |
| RAM menipis / swap tinggi | VM 768 MB; client sudah pindah ke host; hentikan project lain sebelum `start` |

## Struktur berkas

```
setup/00-deps.sh          # QEMU/KVM, libvirt, virbr0, br-lab, ubridge, genisoimage (sudo)
setup/01-gns3-venv.sh     # GNS3 2.2.63 server+GUI di ~/.local/share/gns3-venv
lab/lab.py                # builder project GNS3 + verifikasi otomatis
lab/cloud-init/<node>/    # user-data, meta-data, network-config per node
lab/seeds/*.iso           # seed ISO NoCloud (dibuat oleh lab.py build)
lab/results.json          # hasil pengujian terakhir di laptop
lab/verify.log            # log lengkap eksekusi verify (laptop)
lab/results-sae.json      # hasil pengujian terakhir di host sae
lab/verify-sae.log        # log verify di host sae
lab/report.py             # generator laporan akhir (md/docx/pdf)
laporan/                  # laporan akhir dari data sae (md/docx/pdf)
LAPORAN.md                # lembar kerja + jawaban analisis A.1-A.4
PENGUJIAN.md              # langkah pengujian manual per terminal + tabel hasil
```
