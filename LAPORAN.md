# Laporan Praktikum Cloud Computing: Load Balancing NGINX

**Judul:** Implementasi Load Balancing & High Availability dengan NGINX
**Lingkungan:** GNS3 + QEMU/KVM (pengganti Oracle VM VirtualBox), Ubuntu Server 24.04 LTS

| Nama Mahasiswa / Kelompok | NIM | Kelas / Program Studi | Tanggal Praktikum |
|---|---|---|---|
| .......................... | ..... | .......................... | .......................... |

---

## 1. Ringkasan Implementasi

Jobsheet asli memakai VirtualBox dengan NAT Network `LabLB-Net` 192.168.100.0/24.
Praktikum ini dikerjakan ulang memakai **GNS3** (QEMU/KVM) di laptop, dengan topologi,
alamat IP, algoritma, dan skenario pengujian yang sama.

| Jobsheet (VirtualBox) | Implementasi di sini (GNS3) |
|---|---|
| NAT Network `LabLB-Net` | Linux bridge `br-lab` (dibuat NetworkManager) sebagai switch L2 lab |
| Gateway NAT 192.168.100.1 | Host laptop diberi IP `192.168.100.1/24` di `br-lab` |
| 4 VM Ubuntu (vm-lb, vm-web1, vm-web2, vm-client) | 3 node QEMU (vm-lb, vm-web1, vm-web2); **client = host laptop** |
| NIC kedua untuk internet | NIC `uplink0` tiap VM → `virbr0` (NAT libvirt) |
| Instalasi manual tiap VM | Ubuntu 24.04 cloud image + cloud-init otomatis |
| RAM 768 MB sampai 1 GB per VM | 768 MB per VM (3 VM ≈ 2,3 GB, hemat ±1 GB) |

Client tidak lagi memakai VM tersendiri karena host sudah bisa menjalankan `curl` dan
`ab` langsung ke `br-lab`. Ini menghemat satu VM penuh tanpa mengubah skenario pengujian.

### Peta IP

| Node | Peran | lab0 | uplink0 |
|---|---|---|---|
| vm-lb | Load balancer NGINX | 192.168.100.10 | 192.168.122.10 |
| vm-web1 | Backend 1 | 192.168.100.11 | 192.168.122.11 |
| vm-web2 | Backend 2 | 192.168.100.12 | 192.168.122.12 |
| host | Client + ApacheBench | 192.168.100.1 | tidak ada |

Spesifikasi host: 4 core, 15,7 GB RAM, IGOS Nusantara 26.1 (EL10), `/dev/kvm` aktif.

---

## 2. Lembar Kerja: Tabel Hasil Pengamatan

Data diambil dari `lab/results.json` (dijalankan otomatis oleh `python3 lab/lab.py verify`;
log lengkap di `lab/verify.log`).

| Skenario Pengujian | Rasio Distribusi (web1 : web2) | Requests/sec (RPS) | Waktu Respons Rata-rata (ms) | Catatan / Puncak CPU (htop) |
|---|---|---|---|---|
| 1. Round Robin (default) | **5 : 5** (10 request) / 1000 : 1000 (2000 request) | **1837,8** | **27,2** | rotasi bergilir teratur |
| 2. Weighted Round Robin (3:1) | **6 : 2** (8 request) / **1500 : 500** (2000 request) | **1796,4** | **27,8** | rasio tepat 3:1 |
| 3. Least Connections | **5 : 5** (10 request paralel) / 1004 : 996 (2000 request) | **1819,9** | **27,5** | seimbang karena durasi request seragam |
| 4. Failover (Service Down) | 0 : 100% selama gangguan | tidak diukur | tidak diukur | **Jeda transisi: 0,35 detik**, 0 request gagal dari 114 sampel |
| 5. Failover (VM Power Off) | 0 : 100% selama gangguan | tidak diukur | tidak diukur | **Jeda transisi: 0,36 detik**, 0 request gagal dari 128 sampel |

### Stress test `ab -n 5000 -c 100`

| Metrik | Nilai |
|---|---|
| Complete requests | 5000 |
| Failed requests | **0** |
| Non-2xx responses | 0 |
| Requests per second | **1692,95 RPS** |
| Time per request (mean) | **59,07 ms** |
| Distribusi access log | vm-web1 = 2500, vm-web2 = 2500 (50 : 50) |
| Puncak CPU vm-lb | **82 %** |
| Puncak CPU vm-web1 / vm-web2 | 52 % / 52 % |
| Puncak RAM vm-lb / web1 / web2 | 35 % / 35 % / 36 % |
| RAM host tersedia sebelum → sesudah tes | 6127 MB → 6111 MB (stabil, tanpa OOM) |

### Detail failover

| Parameter | Service Down (A) | VM Power Off (B) |
|---|---|---|
| Waktu QEMU benar-benar mati | tidak berlaku (nginx di-stop) | +1,5 detik |
| Request gagal dilihat client | **0 / 114** | **0 / 128** |
| Trafik dialihkan penuh ke web2 | +0,35 detik | +0,36 detik |
| web1 melayani kembali setelah dipulihkan | +23,8 detik | +44,8 detik |

Catatan metodologi: monitor mengirim satu request setiap ±0,3 detik dari host
(`192.168.100.1`) ke VIP load balancer, lalu mencatat backend yang menjawab. Pengujian
CPU/RAM memakai sampler `/proc/stat` + `free` di dalam tiap VM selama stress test.

---

## 3. Jawaban Pertanyaan Analisis

### A.1. Kondisi seperti apa yang membuat Weighted Round Robin dan Least Connections lebih unggul daripada Round Robin?

**Weighted Round Robin (WRR)** unggul ketika kapasitas backend **tidak sama**.
Round Robin membagi request dengan probabilitas yang sama, sehingga node kecil menerima
beban yang sama dengan node besar dan menjadi bottleneck lebih dulu. Dengan bobot 3:1,
hasil pengujian menunjukkan distribusi **1500 : 500 = tepat 3:1** dari 2000 request.
Jika vm-web1 punya 3× kapasitas (CPU/RAM/bandwidth), WRR membuat kedua node selesai
mendekati waktu yang sama, sehingga utilisasi lebih merata dan latensi ekor menurun.

**Least Connections (LC)** unggul ketika **durasi request bervariasi** atau koneksi
berumur panjang (upload besar, query lambat, streaming, WebSocket). Round Robin hanya
menghitung urutan, bukan beban aktual; node yang kebetulan memegang banyak request lambat
tetap dikirimi request baru. LC memilih node dengan koneksi aktif paling sedikit sehingga
secara alami mengompensasi request yang lambat. Pada praktikum ini semua request identik
dan sangat cepat (halaman statis 253 byte), sehingga LC menghasilkan **1004 : 996**, praktis sama dengan RR, karena tidak ada perbedaan beban yang bisa dikompensasi.
Perbedaan RR vs LC baru terlihat jika salah satu backend sengaja dibuat lambat
(misalnya `sleep 2` pada satu node) atau ada koneksi keep-alive yang panjang.

Kesimpulan: RR cocok untuk backend homogen dan request seragam (kondisi lab ini);
WRR untuk backend heterogen; LC untuk trafik dengan variasi durasi/koneksi panjang.
WRR/LC juga tetap memakai mekanisme `max_fails`/`fail_timeout` yang sama, jadi
keunggulannya tidak mengorbankan failover.

### A.2. Mengapa jeda failover berbeda antara `systemctl stop nginx` dan power off VM? Kaitkan dengan `proxy_connect_timeout` dan passive health check.

Perbedaan mendasar ada pada **jenis kegagalan yang dilihat NGINX**:

1. **Service down (`systemctl stop nginx`)**: port 80 ditutup, tetapi IP dan NIC masih
   hidup. SYN dari load balancer langsung dijawab **RST** (connection refused). NGINX
   mendeteksi kegagalan dalam hitungan milidetik, lalu `proxy_next_upstream error timeout`
   langsung mencoba backend lain pada request yang sama. Hasil pengukuran: transisi
   **0,35 detik** dan **0 request gagal**. Ini jalur tercepat karena kegagalan bersifat
   eksplisit (RST).

2. **Power off / VM mati**: mesin virtual mati total sehingga tidak ada yang menjawab SYN.
   Paket menuju `192.168.100.11` menjadi **black hole** (tidak ada RST). NGINX harus menunggu
   `proxy_connect_timeout` (2 detik pada konfigurasi akhir) sebelum menyatakan percobaan
   gagal. Setelah itu request diulang ke backend lain (`proxy_next_upstream_tries 3`).
   Selain itu **passive health check** hanya belajar dari trafik nyata: backend baru
   ditandai `down` setelah `max_fails=3` kegagalan dalam `fail_timeout=10s`. Jadi ada dua
   lapis jeda: (a) timeout koneksi per request, dan (b) akumulasi `max_fails` sebelum node
   dikeluarkan dari rotasi. Selama node belum ditandai down, setiap request yang kebetulan
   diarahkan ke node mati akan menunggu sampai timeout.

Pengukuran di lab ini menunjukkan transisi 0,36 detik untuk power off karena proses QEMU
dihentikan lewat API GNS3 sehingga koneksi yang sedang berjalan direset lebih cepat
(mirip RST). Namun pada skenario crash total (VM/host mati mendadak, kabel putus),
perbedaan akan lebih terasa: waktu tunggu minimal sebesar `proxy_connect_timeout`.
Eksperimen awal memperkuat analisis ini: dengan `proxy_connect_timeout 1s` +
`max_fails=2`, power off membuat **14 request gagal** dan transisi **36 detik**; setelah
timeout dinaikkan ke 2 s dan `max_fails=3`, hasilnya **0 request gagal** dengan transisi
< 1 detik. Timeout terlalu kecil juga berbahaya: pada burst `ab -c 100`, 1 detik sempat
membuat kedua backend dianggap mati ("no live upstreams") dan menghasilkan 12 respons 502.
Jadi ada trade-off: timeout kecil = failover cepat tetapi rawan false positive saat beban
tinggi; timeout besar = aman tetapi jeda failover panjang.

Mekanisme pemulihan: setelah `fail_timeout` (10 detik) lewat, NGINX mencoba backend lagi
(passive). Pada pengujian, web1 kembali melayani **+23,8 detik** setelah nginx dinyalakan
dan **+44,8 detik** setelah VM di-boot ulang (waktu boot + tunggu `fail_timeout`).

### A.3. Node mana yang paling tinggi kenaikan CPU-nya saat stress test: load balancer atau backend? Mengapa?

**Load balancer (vm-lb) paling tinggi: 82 %**, sedangkan vm-web1 dan vm-web2 masing-masing
hanya **52 %**. Faktor teknisnya:

1. **Setiap request melewati LB dua kali.** LB menerima koneksi client (100 koneksi
   konkuren), membuka koneksi baru ke backend, meneruskan request, lalu menyalin respons
   kembali. Jadi beban I/O dan context switch di LB kira-kira dua kali lipat beban per
   backend untuk request yang sama.
2. **LB mengelola state lebih banyak:** 100 koneksi client + 100 koneksi upstream,
   buffer `proxy_buffers`, parsing header, logging akses, serta pemilihan upstream
   (RR/WRR/LC) untuk setiap request.
3. **Backend hanya melayani halaman statis 253 byte.** Pekerjaan aplikasinya sangat
   ringan, sehingga biaya proxy di LB justru mendominasi. Beban backend terbagi dua
   (2500 request masing-masing).
4. Spesifikasi CPU semua node setara (1 vCPU), sehingga LB tidak punya "ruang ekstra", sehingga
   ia menjadi titik konsentrasi trafik dan CPU-nya naik paling tajam.

RAM ketiga node relatif datar (35-36 %) karena konten statis dan `worker_processes auto`
+ buffer kecil; tidak ada lonjakan memori berarti. Di host, RAM tersedia stabil
(6127 → 6111 MB) dan tidak terjadi OOM meski 3 VM berjalan bersamaan, berkat RAM 768 MB
per VM dan client dipindahkan ke host.

### A.4. Rancang mekanisme High Availability (HA) agar load balancer tidak menjadi Single Point of Failure

Arsitektur saat ini memang SPOF: jika `vm-lb` mati, seluruh layanan terputus walaupun
kedua backend sehat. Rancangan HA yang paling praktis dan bisa diuji di GNS3:

**1. Dua load balancer aktif-pasif dengan VIP bersama (Keepalived/VRRP)**

```
            client (192.168.100.1)
                     |
              VIP 192.168.100.10      <- alamat yang dipakai client
               /              \
        vm-lb  .10 (MASTER)   vm-lb2 .13 (BACKUP)
           |        \           /        |
        vm-web1 .11            vm-web2 .12
```

- Tambah `vm-lb2` dengan konfigurasi NGINX **identik** (upstream, timeout, algoritma).
- Pasang `keepalived` di keduanya, instance VRRP `VI_1` dengan `virtual_router_id`
  sama, `priority` 150 (MASTER) dan 100 (BACKUP), serta
  `virtual_ipaddress 192.168.100.10/24`.
- Tambahkan `vrrp_script chk_nginx` yang menjalankan `curl -fs http://127.0.0.1/`
  setiap 2 detik; jika gagal 2× berturut-turut, priority diturunkan (`weight -20`)
  sehingga BACKUP mengambil alih VIP. Ini menangani kasus "VM hidup tapi NGINX mati",
  bukan hanya VM mati.
- Client tetap memakai satu alamat (VIP), tidak perlu tahu siapa MASTER.
- Sinkronkan konfigurasi dengan Ansible/git + `nginx -t` sebelum reload, agar kedua LB
  tidak pernah berbeda versi konfigurasi. Untuk split-brain (kedua node merasa MASTER),
  gunakan `unicast_peer` + firewall VRRP atau `nopreempt` sesuai kebijakan.

**2. Lapisan kedua: health check aktif pada VIP (opsional)**
Karena NGINX OSS hanya punya passive health check, tambahkan probe aktif dari LB ke
backend (`/healthz`) memakai `keepalived`/`nginx plus`/`HAProxy` bila ingin deteksi
lebih cepat daripada `max_fails × timeout`.

**3. Skala dan DNS**
Untuk beban lebih besar, dua LB dapat dilayani dengan DNS round-robin atau anycast,
tetapi DNS tidak memberi failover secepat VRRP. Di lingkungan cloud, gunakan managed
load balancer (L4/L7) yang sudah multi-AZ, atau `keepalived` + floating IP.

**4. Uji HA**
Matikan `nginx` di vm-lb → VIP harus pindah ke vm-lb2 < 2-3 detik, client hanya melihat
retry singkat; matikan vm-lb seluruhnya → hal yang sama. Setelah vm-lb hidup, dengan
`nopreempt` VIP tetap di vm-lb2 sampai gagal lagi (mencegah flapping).

Dengan pola ini, tidak ada lagi satu titik kegagalan: backend sudah redundan (2 node),
dan lapisan proxy menjadi redundan (2 node + VIP).

---

## 4. Kendala dan Catatan Teknis Selama Praktikum

1. **GNS3 di EL10 tidak menyediakan Dynamips**, sehingga node `ethernet_switch` bawaan
   gagal dibuat. Solusi: switch L2 diganti Linux bridge `br-lab` (fungsinya identik
   dengan NAT Network, dan lebih ringan).
2. **QEMU EL10 hanya ada di `/usr/libexec/qemu-kvm`**, sementara GNS3 mencari `qemu-img`
   di folder yang sama. Solusi: folder sandbox `~/GNS3/qemu-bin/` berisi symlink
   `qemu-kvm` + `qemu-img`.
3. **RAM terbatas.** Awalnya 4 VM × 1 GB memicu swap berat. Solusi: RAM 768 MB per VM
   (masih dalam spesifikasi jobsheet) dan client dipindahkan ke host. Hasil: 3 VM hanya
   ±2,3 GB dan host tetap punya > 6 GB tersedia selama stress test.
4. **Passive health check butuh tuning.** Timeout terlalu kecil (1 s) menyebabkan 502
   saat burst 100 koneksi; timeout 2 s + `max_fails=3` memberi failover cepat tanpa
   false positive.
5. Seluruh provisioning (IP statis, nginx, halaman backend, helper `lb-set-algo`)
   dilakukan cloud-init, sehingga lab bisa dibangun ulang dari nol dengan
   `python3 lab/lab.py build && python3 lab/lab.py start`.

---

## 5. Bukti Pendukung

| Berkas | Isi |
|---|---|
| `lab/results.json` | seluruh angka pengujian (RR, WRR, LC, failover, throughput, stress, memori) |
| `lab/verify.log` | log eksekusi verifikasi lengkap termasuk output `ab` |
| `lab/lab.py` | builder topologi GNS3 + skrip verifikasi otomatis |
| `lab/cloud-init/<node>/` | konfigurasi cloud-init tiap node |
| `README.md` | cara membangun, menjalankan, dan mengulang pengujian |
