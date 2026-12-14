# Laporan Akhir Praktikum Load Balancing NGINX

**Lingkungan:** GNS3 2.2.63 + QEMU/KVM, Ubuntu Server 24.04 LTS, host sae (8 core, 7,4 GB RAM, IGOS Nusantara 26 (Ciremai))
**Tanggal:** 14 December 2026

| Nama Mahasiswa / Kelompok | NIM | Kelas / Program Studi |
|---|---|---|
| .......................... | ..... | .......................... |

## Ringkasan Implementasi

Praktikum load balancing NGINX pada jobsheet asli memakai Oracle VM VirtualBox dengan NAT Network 192.168.100.0/24. Implementasi ini dikerjakan ulang memakai GNS3 dengan akselerasi QEMU/KVM pada host sae (8 core, 7,4 GB RAM, IGOS Nusantara 26 (Ciremai)), dengan topologi, alamat IP, algoritma, dan skenario pengujian yang sama.

Perbedaan utama dari jobsheet: NAT Network VirtualBox diganti bridge L2 br-lab yang dikelola NetworkManager, gateway 192.168.100.1 dipindah ke host, dan node vm-client dihilangkan karena host dipakai langsung sebagai client ApacheBench. Tiga node QEMU (vm-lb, vm-web1, vm-web2) memakai Ubuntu Server 24.04 cloud image dan dikonfigurasi otomatis lewat cloud-init, masing-masing 768 MB RAM.

| Komponen | Jobsheet (VirtualBox) | Implementasi ini (GNS3 + QEMU/KVM) |
|---|---|---|
| Jaringan lab | NAT Network LabLB-Net 192.168.100.0/24 | Linux bridge br-lab 192.168.100.0/24 |
| Gateway | 192.168.100.1 (NAT VirtualBox) | 192.168.100.1 pada interface br-lab di host |
| Node | 4 VM Ubuntu Server 24.04 | 3 VM QEMU (vm-lb, vm-web1, vm-web2); client = host |
| Akses internet VM | NIC kedua mode NAT | uplink0 ke virbr0 (NAT libvirt) |
| Instalasi | Manual di setiap VM | cloud-init: paket, halaman web, konfigurasi NGINX |
| Manajemen | GUI VirtualBox | GNS3 GUI/server 2.2.63 + API lokal |

## Topologi dan Peta IP

Client (host) mengirim request ke VIP 192.168.100.10. NGINX pada vm-lb memilih backend vm-web1 atau vm-web2 memakai algoritma yang diuji. Setiap VM punya dua interface: lab0 untuk jaringan praktikum dan uplink0 hanya untuk akses SSH serta internet, sehingga tidak memengaruhi hasil pengukuran.

| Node | Peran | lab0 (jaringan uji) | uplink0 (manajemen) |
|---|---|---|---|
| vm-lb | Load balancer NGINX | 192.168.100.10/24 | 192.168.122.10/24 |
| vm-web1 | Backend 1 (NGINX) | 192.168.100.11/24 | 192.168.122.11/24 |
| vm-web2 | Backend 2 (NGINX) | 192.168.100.12/24 | 192.168.122.12/24 |
| host | Client + ApacheBench | 192.168.100.1/24 | tidak ada |

Virtual IP yang diakses client: http://192.168.100.10/ . Konfigurasi upstream memakai max_fails=3 dan fail_timeout=10s, dengan proxy_connect_timeout 2s, proxy_read_timeout 5s, dan proxy_next_upstream_tries 3 agar failover cepat tanpa respons 502 saat beban tinggi.

## Lembar Kerja: Tabel Hasil Pengamatan

Seluruh data diambil dari hasil eksekusi otomatis python3 lab/lab.py verify pada host ini. Log lengkap tersedia di lab/verify.log dan data mentah di lab/results.json.

| Skenario Pengujian | Rasio Distribusi (web1 : web2) | RPS | Waktu respons (ms) | Catatan |
|---|---|---|---|---|
| 1. Round Robin (default) | 5 : 5 (10 request) / 2500 : 2500 (5000 request) | 3300,3 | 30,3 | rotasi bergilir teratur |
| 2. Weighted Round Robin 3:1 | 6 : 2 (8 request) / 3750 : 1250 | 2789,9 | 35,8 | rasio mengikuti bobot 3:1 |
| 3. Least Connections | 4 : 6 (10 request paralel) / 2618 : 2382 | 3188,2 | 31,4 | seimbang karena durasi request seragam |
| 4. Failover servis (nginx dimatikan di vm-web1) | 0 : 100 persen selama gangguan | tidak diukur | tidak diukur | transisi 0,08 detik, 0 request gagal dari 114 sampel |
| 5. Failover VM mati (node dihentikan via API GNS3) | 0 : 100 persen selama gangguan | tidak diukur | tidak diukur | transisi 0,69 detik, 0 request gagal dari 144 sampel |

Keterangan: RPS dan waktu respons adalah median dari tiga ulangan 5000 request dengan 100 koneksi konkuren (satu putaran pemanasan 1000 request sebelum tiap ulangan). Distribusi dihitung dari selisih jumlah baris access.log tiap backend sebelum dan sesudah pengujian.

Pada host ini angka RPS berfluktuasi cukup besar (sekitar 20 persen) karena governor CPU powersave dan beban tiga VM di satu laptop. Karena itu perbandingan antar algoritma difokuskan pada rasio distribusi request, bukan pada selisih RPS yang kecil.

## Stress Test ab -n 5000 -c 100

Pengujian beban puncak dijalankan dari host (client) ke VIP selama 5000 request dengan 100 koneksi konkuren, sambil melakukan sampling /proc/stat dan free di dalam tiap VM.

| Metrik | Nilai |
|---|---|
| Complete requests | 5000 |
| Failed requests | 0 |
| Requests per second | 2680,09 RPS |
| Time per request (mean) | 37,31 ms |
| Distribusi access log | 2500 : 2500 |
| Puncak CPU vm-lb / web1 / web2 | 98 % / 42 % / 49 % |
| Puncak RAM vm-lb / web1 / web2 | 37 % / 35 % / 38 % |
| RAM host tersedia sebelum, sesudah | 3507 MB, 3518 MB |

## Detail Failover

| Parameter | Servis dimatikan (A) | VM dimatikan (B) |
|---|---|---|
| Aksi | systemctl stop nginx di vm-web1 | node QEMU vm-web1 dihentikan |
| Waktu QEMU benar-benar mati | tidak berlaku | +1,7 detik |
| Request gagal dilihat client | 0 dari 114 | 0 dari 144 |
| Trafik dialihkan penuh ke web2 | +0,08 detik | +0,69 detik |
| Request terakhir yang masih dilayani web1 | 0,23 detik sebelum aksi | 0,38 detik setelah aksi |
| web1 melayani lagi setelah pulih | +23,1 detik | +45,0 detik |

Metodologi: monitor mengirim satu request setiap sekitar 0,3 detik dari host ke VIP, lalu mencatat backend yang menjawab. Request yang gagal atau timeout dihitung terpisah dari waktu transisi.

## Pertanyaan Analisis

### B.1. Kapan Weighted Round Robin dan Least Connections lebih unggul?

Weighted Round Robin unggul ketika kapasitas backend tidak sama. Round Robin memberi peluang yang sama ke semua node, sehingga node kecil menerima beban yang sama dengan node besar dan lebih dulu menjadi bottleneck. Pada pengujian ini bobot 3:1 menghasilkan distribusi 3750 : 1250 (5000 request), mengikuti bobot secara tepat. Jika vm-web1 memiliki kapasitas tiga kali vm-web2, pembagian 3:1 membuat kedua node selesai mendekati waktu yang sama.

Least Connections unggul ketika durasi request bervariasi atau ada koneksi berumur panjang seperti upload besar, query lambat, streaming, atau WebSocket. Algoritma ini memilih node dengan jumlah koneksi aktif paling sedikit, sehingga node yang sedang memegang banyak request lambat tidak terus dibebani. Pada lab ini semua request identik dan sangat cepat (halaman statis), sehingga hasilnya praktis seimbang, 2618 : 2382 dari 5000 request, hampir sama dengan Round Robin. Perbedaan baru akan terlihat jika salah satu backend sengaja diperlambat.

Kesimpulan: Round Robin cocok untuk backend homogen dan request seragam; Weighted Round Robin untuk backend heterogen; Least Connections untuk trafik dengan variasi durasi. Ketiganya tetap memakai mekanisme max_fails dan fail_timeout yang sama, jadi failover tetap berjalan.

### B.2. Mengapa jeda failover berbeda antara servis dimatikan dan VM mati?

Pada servis yang dimatikan, port 80 ditutup tetapi IP dan NIC masih hidup. SYN dari load balancer langsung dijawab RST (connection refused), sehingga NGINX mendeteksi kegagalan dalam hitungan milidetik dan langsung mencoba backend lain pada request yang sama. Hasil pengukuran: transisi 0,08 detik dengan 0 request gagal dari 114 sampel.

Pada VM yang mati, tidak ada yang menjawab SYN sehingga paket menjadi black hole. NGINX harus menunggu proxy_connect_timeout 2 detik sebelum menyatakan percobaan gagal, lalu mengulang ke backend lain dengan proxy_next_upstream_tries 3. Selain itu passive health check baru menandai backend down setelah max_fails=3 kegagalan dalam fail_timeout 10 detik. Jadi ada dua lapis jeda: timeout per request dan akumulasi kegagalan. Pada pengukuran ini transisi 0,69 detik dengan 0 request gagal dari 144 sampel karena penghentian node lewat API GNS3 mereset koneksi yang sedang berjalan.

Pemulihan memakai mekanisme pasif: setelah fail_timeout lewat, NGINX mencoba backend lagi. Pada pengujian ini web1 kembali melayani 23,1 detik setelah nginx dinyalakan dan 45,0 detik setelah VM di-boot ulang, karena waktu boot ditambah masa tunggu fail_timeout.

### B.3. Node mana yang paling tinggi kenaikan CPU-nya saat stress test?

Load balancer vm-lb paling tinggi, yaitu 98 persen, sedangkan vm-web1 dan vm-web2 masing-masing 42 persen dan 49 persen. Alasannya: setiap request melewati load balancer dua kali (koneksi client dan koneksi upstream), load balancer memegang state lebih banyak (100 koneksi client, 100 koneksi upstream, buffer proxy, logging, pemilihan upstream), sedangkan backend hanya menyajikan halaman statis berukuran kecil. Beban backend juga terbagi dua, sementara seluruh trafik berkumpul di load balancer.

RAM ketiga node relatif datar (35 sampai 38 persen) karena konten statis dan buffer kecil. Di host, RAM tersedia bergerak dari 3507 MB ke 3518 MB sehingga tidak terjadi OOM meski tiga VM berjalan bersamaan.

### B.4. Rancangan High Availability agar load balancer tidak menjadi SPOF

Arsitektur saat ini masih memiliki single point of failure pada vm-lb. Rancangan paling praktis untuk lab ini adalah dua load balancer aktif-pasif dengan VIP bersama memakai Keepalived/VRRP: client tetap mengarah ke 192.168.100.10, vm-lb berperan MASTER dengan priority 150, vm-lb2 berperan BACKUP dengan priority 100 dan konfigurasi NGINX identik. VRRP memindahkan VIP otomatis jika MASTER mati.

Agar kasus VM hidup tetapi NGINX mati juga tertangani, tambahkan vrrp_script chk_nginx yang menjalankan curl -fs http://127.0.0.1/ setiap 2 detik dan menurunkan priority sebesar 20 setelah dua kegagalan berturut-turut. Konfigurasi kedua LB disinkronkan lewat git atau Ansible dan selalu diuji dengan nginx -t sebelum reload. Untuk mencegah split-brain, gunakan unicast_peer dan firewall VRRP, atau nopreempt sesuai kebijakan operasional.

Alternatif lain adalah load balancer berbasis DNS atau anycast, tetapi untuk skala lab, Keepalived dengan dua VM NGINX sudah cukup dan bisa diuji langsung di GNS3 dengan mematikan salah satu LB.

## Kesimpulan

Implementasi load balancing NGINX dengan tiga VM QEMU/KVM di GNS3 berhasil menjalankan seluruh skenario jobsheet: Round Robin membagi request bergilir, Weighted Round Robin 3:1 menghasilkan distribusi sesuai bobot, Least Connections tetap seimbang pada request seragam, dan failover memindahkan trafik tanpa request gagal. Stress test 5000 request dengan 100 koneksi konkuren selesai dengan 0 request gagal pada 2680,09 RPS dan waktu respons rata-rata 37,31 ms.

Beban CPU tertinggi ada di load balancer karena seluruh trafik melewatinya, sehingga peningkatan kapasitas atau HA pada lapisan LB menjadi prioritas jika trafik bertambah. Seluruh langkah dapat direproduksi dari repositori ini dengan setup/00-deps.sh, setup/01-gns3-venv.sh, python3 lab/lab.py build, start, dan verify.

## Lampiran: Reproduksi dan Bukti

Perintah reproduksi pada host ini:

```bash
sudo bash setup/00-deps.sh
bash setup/01-gns3-venv.sh
python3 lab/lab.py build
python3 lab/lab.py start
python3 lab/lab.py verify
python3 lab/report.py
```

Bukti pendukung: lab/results.json (data mentah), lab/verify.log (log lengkap termasuk keluaran ab dan sampling CPU/RAM), PENGUJIAN.md (langkah pengujian manual per terminal), dan README.md (dokumentasi lingkungan serta troubleshooting).
