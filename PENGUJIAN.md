# Langkah Pengujian Load Balancing NGINX

Dokumen ini adalah urutan pengujian manual yang runtut untuk lab
`TugasLoadBalance` (GNS3, 3 VM Ubuntu 24.04, client di host). Isinya mengikuti
Tahap 5 dan Tahap 6 pada modul `TugasLoadBalance.pdf`, ditambah pengujian
failover dan perbandingan algoritma yang dipakai di laporan.

Semua angka "hasil acuan" di bawah berasal dari `lab/results.json` (eksekusi
`python3 lab/lab.py verify`). Nilai pengukuran ulang boleh berbeda sedikit,
yang penting dicatat apa adanya.

## 0. Prasyarat

| Komponen | Keterangan |
|---|---|
| Host | IGOS Nusantara 26 / EL10, QEMU-KVM, libvirt, bridge `br-lab` 192.168.100.1/24 |
| `vm-lb` | NGINX reverse proxy, `lab0` 192.168.100.10, `uplink0` 192.168.122.10 |
| `vm-web1` | Backend 1, `lab0` 192.168.100.11, `uplink0` 192.168.122.11 |
| `vm-web2` | Backend 2, `lab0` 192.168.100.12, `uplink0` 192.168.122.12 |
| Akun VM | `ubuntu` / `ubuntu`, sudo tanpa password |
| SSH | `ssh vm-lb`, `ssh vm-web1`, `ssh vm-web2` (alias di `~/.ssh/config`) |
| Client + `ab` | host, lewat `br-lab` 192.168.100.1 |

Konvensi jendela terminal yang dipakai di seluruh dokumen:

| Jendela | Isi | Perintah buka |
|---|---|---|
| A | SSH ke `vm-lb` | `ssh vm-lb` |
| B | SSH ke `vm-web1` | `ssh vm-web1` |
| C | SSH ke `vm-web2` | `ssh vm-web2` |
| D | host (client, `ab`) | terminal lokal di repo |
| E | htop `vm-lb` | `ssh -t vm-lb htop` |
| F | htop `vm-web1` | `ssh -t vm-web1 htop` |
| G | htop `vm-web2` | `ssh -t vm-web2 htop` |

Jendela E, F, G dibuka hanya pada Tahap 6.

## 1. Nyalakan dan pastikan lab sehat

Dari host, di direktori repo:

```bash
python3 lab/lab.py status

# kalau VM belum jalan:
python3 lab/lab.py start
```

Tunggu sampai cloud-init selesai (sekitar 2 sampai 3 menit pada `start`).

Lalu cek dari jendela D:

```bash
for ip in 192.168.122.10 192.168.122.11 192.168.122.12; do
  ssh -o BatchMode=yes ubuntu@$ip 'hostname; systemctl is-active nginx'
done
curl -s -o /dev/null -w "VIP HTTP %{http_code}\n" http://192.168.100.10/
```

Harus keluar tiga baris `active` dan `VIP HTTP 200`. Kalau `curl` gagal,
pastikan `br-lab` masih punya IP:

```bash
ip -4 -br addr show br-lab     # harus ada 192.168.100.1/24
```

## 2. Pra-pengujian: rekam identitas tiap node

Tujuan: membuktikan tiap jendela benar-benar tersambung ke node yang dimaksud,
dan topologi/IP sesuai modul.

### 2.1 Jendela A (`vm-lb`)

```bash
hostname
ip -4 -br addr show lab0
nginx -v
sudo nginx -T | sed -n '/^upstream/,/^}/p'
systemctl is-active nginx
```

Yang harus terlihat: `vm-lb`, `192.168.100.10/24`, `nginx/1.24.0`, blok
`upstream backend_cluster`, dan `active`.

### 2.2 Jendela B (`vm-web1`)

```bash
hostname
ip -4 -br addr show lab0
systemctl is-active nginx
curl -s http://192.168.100.11/ | grep '<h1>'
sudo tail -n 3 /var/log/nginx/access.log | cut -c1-110
```

Harus terlihat `vm-web1`, `192.168.100.11/24`, `active`, dan
`<h1>Respons dari BACKEND SERVER 1 (vm-web1)</h1>`.

### 2.3 Jendela C (`vm-web2`)

Sama seperti B, ganti `192.168.100.11` menjadi `192.168.100.12`. Halaman yang
keluar adalah `BACKEND SERVER 2 (vm-web2)`.

Screenshot: **S1** (jendela A), **S2** (jendela B), **S3** (jendela C).

## 3. Baseline Round Robin (10 request)

Bagian ini membuktikan algoritma default membagi request bergantian.

Di jendela A:

```bash
for i in $(seq 1 10); do curl -s http://192.168.100.10/ | grep -o 'vm-web[12]'; done | sort | uniq -c
```

Hasil acuan:

```
      5 vm-web1
      5 vm-web2
```

Cek juga di sisi backend. Di jendela B dan C, catat jumlah baris sebelum dan
sesudah 10 request:

```bash
sudo wc -l < /var/log/nginx/access.log
# jalankan 10 request di jendela A
sudo wc -l < /var/log/nginx/access.log
```

Selisih di masing-masing backend harus 5.

Screenshot: **S4** (jendela A, hasil `uniq -c`).

## 4. Perbandingan algoritma (2000 request per algoritma)

Pola tiap algoritma sama: pilih algoritma di `vm-lb`, cek distribusi dengan
request kecil, lalu ukur throughput dengan `ab`. Helper `lb-set-algo` sudah
terpasang di `vm-lb`.

Cara menghitung distribusi yang dipakai di laporan: catat jumlah baris access
log sebelum dan sesudah, jangan menghapus atau memotong log karena log adalah
bukti.

### 4.1 Round Robin, 2000 request

Jendela A:

```bash
sudo lb-set-algo roundrobin
sudo nginx -T | sed -n '/^upstream/,/^}/p'
```

Jendela B dan C, catat `sudo wc -l < /var/log/nginx/access.log`.

Jendela D:

```bash
ab -n 2000 -c 100 http://192.168.100.10/ | tee /tmp/ab-roundrobin.txt
```

Jendela B dan C, catat lagi jumlah baris log. Selisih acuan: 1000 dan 1000.
Dari `ab`: `Failed requests: 0`, sekitar 1838 RPS, 27,2 ms.

Screenshot: **S5** (jendela A blok upstream), **S6** (jendela D hasil `ab`).

### 4.2 Weighted Round Robin 3:1

Jendela A:

```bash
sudo lb-set-algo weighted
sudo nginx -T | sed -n '/^upstream/,/^}/p'
for i in $(seq 1 8); do curl -s http://192.168.100.10/ | grep -o 'vm-web[12]'; done | sort | uniq -c
```

Hasil acuan 8 request: `6 vm-web1` dan `2 vm-web2` (bobot 3:1).

Jendela D:

```bash
ab -n 2000 -c 100 http://192.168.100.10/ | tee /tmp/ab-weighted.txt
```

Distribusi access log acuan: 1500 di `vm-web1`, 500 di `vm-web2`.
`Failed requests: 0`, sekitar 1796 RPS.

Screenshot: **S7** (jendela A, `weight=3` terlihat), **S8** (jendela D).

### 4.3 Least Connections

Jendela A:

```bash
sudo lb-set-algo leastconn
sudo nginx -T | sed -n '/^upstream/,/^}/p'
seq 1 10 | xargs -P 10 -I{} curl -s http://192.168.100.10/ | grep -o 'vm-web[12]' | sort | uniq -c
```

Hasil acuan 10 request paralel: sekitar `5 vm-web1` dan `5 vm-web2`. Karena
respons lokal sangat cepat, hasil bisa bergeser sedikit (misalnya 6 : 4); yang
penting tidak ada request gagal dan beban tetap tersebar. Pembeda utama
algoritma ini adalah hasil 2000 request di bawah.

Jendela D:

```bash
ab -n 2000 -c 100 http://192.168.100.10/ | tee /tmp/ab-leastconn.txt
```

Distribusi acuan: 1004 dan 996. `Failed requests: 0`, sekitar 1820 RPS.

Screenshot: **S9** (jendela A, `least_conn` terlihat), **S10** (jendela D).

## 5. Stress test 5000 request + pemantauan htop (Tahap 6 modul)

Ini bagian yang diminta modul: jalankan htop di ketiga VM sambil membebani
load balancer.

### 5.1 Siapkan htop

Buka jendela E, F, G:

```bash
ssh -t vm-lb htop
ssh -t vm-web1 htop
ssh -t vm-web2 htop
```

Di dalam htop, tekan `F4` lalu ketik `nginx` bila ingin hanya melihat proses
nginx (tekan `Esc` untuk kembali ke semua proses). Perhatikan bar CPU, kolom
MEM%, dan bar `NETWORK` bila kolomnya diaktifkan lewat `F2`.

### 5.2 Jalankan beban

Jendela D:

```bash
ab -n 5000 -c 100 http://192.168.100.10/
```

Durasi di mesin ini sekitar 3 detik. Supaya htop sempat dibaca dan
di-screenshot, ulangi 2 sampai 3 kali berturut-turut:

```bash
for i in 1 2 3; do ab -n 5000 -c 100 http://192.168.100.10/ | tee /tmp/ab-stress-$i.txt; done
```

Screenshot: **S11**, **S12**, **S13** (jendela E, F, G saat `ab` berjalan).

### 5.3 Catat hasil

Dari jendela D, catat:

- `Complete requests`
- `Failed requests`
- `Requests per second`
- `Time per request` (mean)
- `Transfer rate`

Dari htop tiap VM, catat puncak CPU% dan MEM%.

Acuan hasil:

| Metrik | vm-lb | vm-web1 | vm-web2 |
|---|---|---|---|
| Puncak CPU | 82 % | 52 % | 52 % |
| Puncak RAM | 35 % | 35 % | 36 % |
| Request diterima | tidak dihitung | 2500 | 2500 |

`ab` acuan: 5000 selesai, **0 failed**, **1692,95 RPS**, mean **59,07 ms**.

Kalau angka RPS jauh di bawah acuan (misalnya di bawah 1000), kemungkinan host
sedang menjalankan aplikasi berat (GUI GNS3, browser, atau terminal banyak).
Catat kondisi itu di laporan, atau ulangi saat host lebih lapang.

Screenshot: **S14** (jendela D, ringkasan `ab`).

### 5.4 Verifikasi distribusi 5000 request

Jendela B dan C:

```bash
sudo wc -l < /var/log/nginx/access.log
```

Selisih masing-masing harus 2500 sejak awal stress test.

## 6. Uji failover backend

Tujuan: membuktikan NGINX memindahkan trafik ke backend yang masih hidup tanpa
request gagal.

### 6.1 Catat kondisi awal

Jendela A: pastikan algoritma Round Robin dan kedua backend sehat.

```bash
sudo lb-set-algo roundrobin
sudo nginx -T | sed -n '/^upstream/,/^}/p'
```

### 6.2 Jalankan pengukur di jendela D

```bash
while true; do
  r=$(curl -s -w '%{http_code} %{time_total}' -o /tmp/r.html http://192.168.100.10/)
  n=$(grep -o 'vm-web[12]' /tmp/r.html | head -1)
  echo "$(date +%H:%M:%S) ${n:-gagal} $r"
  sleep 0.2
done | tee /tmp/failover.txt
```

Biarkan berjalan beberapa detik, lalu hentikan dengan `Ctrl+C` setelah langkah
berikut selesai.

### 6.3 Matikan nginx di vm-web1

Jendela B:

```bash
sudo systemctl stop nginx
systemctl is-active nginx
```

Perhatikan jendela D: beberapa request pertama masih ke `vm-web1` (sudah
dilayani sebelum nginx mati), lalu seluruhnya berpindah ke `vm-web2` dalam
sekitar 0,35 detik. Tidak boleh ada baris `gagal` atau kode selain `200`.

Jendela A, lihat catatan error NGINX:

```bash
sudo tail -n 5 /var/log/nginx/error.log
```

Akan terlihat baris seperti `connect() failed (111: Connection refused) while
connecting to upstream`, itu bukti NGINX mendeteksi backend mati.

Screenshot: **S15** (jendela B saat `inactive`), **S16** (jendela D saat
trafik sudah pindah), **S17** (jendela A berisi log error).

### 6.4 Hidupkan lagi vm-web1

Jendela B:

```bash
sudo systemctl start nginx
systemctl is-active nginx
```

Tunggu sampai `curl http://192.168.100.10/` kembali sesekali menampilkan
`vm-web1`. Pada pengukuran acuan, backend kembali melayani sekitar 24 detik
setelah `start` karena `fail_timeout=10s` ditambah waktu pemulihan.

### 6.5 Failover karena VM mati (opsional)

Pengujian ini mematikan seluruh VM lewat GNS3, bukan hanya servis. Cara manual:
di GUI GNS3, klik kanan `vm-web1` lalu `Stop`. Cara otomatis: jalankan
`python3 lab/lab.py verify` yang sudah memuat skenario ini.

Acuan: proses QEMU mati pada +1,5 s, trafik pindah penuh pada +0,36 s, 0
request gagal dari 128 sampel, backend melayani lagi sekitar 45 detik setelah
boot.

## 7. Verifikasi otomatis sebagai pembanding

Setelah pengujian manual, jalankan skrip verifikasi untuk mendapatkan angka
pembanding yang tersimpan:

```bash
python3 lab/lab.py verify
```

Hasilnya ditulis ke `lab/results.json` dan `lab/verify.log`. Cocokkan angka
manual dengan angka di sana; kalau berbeda, catat keduanya di laporan beserta
kondisi host saat pengukuran.

## 8. Kembalikan kondisi awal

Jendela A:

```bash
sudo lb-set-algo roundrobin
systemctl is-active nginx
for i in $(seq 1 6); do curl -s http://192.168.100.10/ | grep -o 'vm-web[12]'; done
```

Jendela B: pastikan nginx `active`.
Jendela E, F, G: keluar dari htop dengan `q`.

Kalau pengujian sudah selesai dan lab tidak dipakai lagi:

```bash
python3 lab/lab.py stop
```

## 9. Tabel pencatatan hasil

Isi tabel ini selama pengujian. Kolom "Acuan" boleh dihapus saat menyalin ke
laporan.

| No | Pengujian | Perintah | Hasil pengamatan | Acuan |
|---|---|---|---|---|
| 1 | Round Robin cepat | 10 `curl` | .... : .... | 5 : 5 |
| 2 | Round Robin 2000 | `ab -n 2000 -c 100` | .... RPS, .... ms, gagal .... | 1838 RPS, 27,2 ms, 0 |
| 3 | Distribusi RR | access log | .... : .... | 1000 : 1000 |
| 4 | Weighted cepat | 8 `curl` | .... : .... | 6 : 2 |
| 5 | Weighted 2000 | `ab -n 2000 -c 100` | .... RPS, .... ms, gagal .... | 1796 RPS, 27,8 ms, 0 |
| 6 | Distribusi WRR | access log | .... : .... | 1500 : 500 |
| 7 | Least Connections | 10 `curl` paralel | .... : .... | sekitar 5 : 5 |
| 8 | Least Connections 2000 | `ab -n 2000 -c 100` | .... RPS, .... ms, gagal .... | 1820 RPS, 27,5 ms, 0 |
| 9 | Distribusi LC | access log | .... : .... | 1004 : 996 |
| 10 | Stress 5000 | `ab -n 5000 -c 100` | .... RPS, .... ms, gagal .... | 1692,95 RPS, 59,07 ms, 0 |
| 11 | Distribusi stress | access log | .... : .... | 2500 : 2500 |
| 12 | CPU puncak | htop | .... / .... / .... | 82 / 52 / 52 % |
| 13 | RAM puncak | htop | .... / .... / .... | 35 / 35 / 36 % |
| 14 | Failover servis | `systemctl stop nginx` | gagal ...., pindah .... s | 0 gagal, 0,35 s |
| 15 | Failover VM mati | Stop node GNS3 | gagal ...., pindah .... s | 0 gagal, 0,36 s |

## 10. Checklist screenshot

| Kode | Isi yang harus terlihat | Jendela |
|---|---|---|
| S1 | `hostname`, IP `192.168.100.10`, `nginx -v`, blok upstream, `active` | A |
| S2 | `vm-web1`, IP `.11`, `active`, halaman backend 1 | B |
| S3 | `vm-web2`, IP `.12`, `active`, halaman backend 2 | C |
| S4 | hasil `uniq -c` 5 : 5 | A |
| S5 | `lb-set-algo roundrobin` + blok upstream | A |
| S6 | ringkasan `ab -n 2000` RR | D |
| S7 | blok upstream `weight=3` dan `weight=1` | A |
| S8 | ringkasan `ab -n 2000` WRR | D |
| S9 | blok upstream `least_conn` | A |
| S10 | ringkasan `ab -n 2000` LC | D |
| S11 | htop `vm-lb` saat beban tinggi | E |
| S12 | htop `vm-web1` saat beban | F |
| S13 | htop `vm-web2` saat beban | G |
| S14 | ringkasan `ab -n 5000`, 0 failed | D |
| S15 | `systemctl is-active nginx` bernilai `inactive` | B |
| S16 | trafik pindah ke `vm-web2` | D |
| S17 | log error `connect() failed` di vm-lb | A |

## 11. Troubleshooting saat pengujian

| Gejala | Penyebab / solusi |
|---|---|
| `Permission denied (publickey)` | key `~/.ssh/lab_gns3` belum dipakai. Pakai alias `ssh vm-lb`, atau `ssh -i ~/.ssh/lab_gns3 ubuntu@192.168.122.10` |
| `curl: (7) Failed to connect` ke VIP | `lab0` atau `br-lab` belum siap. Cek `ip -4 -br addr show lab0` di VM dan `ip -4 -br addr show br-lab` di host |
| `502 Bad Gateway` | backend mati atau upstream salah IP. Cek `systemctl status nginx` di web1/web2 dan `sudo nginx -T` di vm-lb |
| Request tidak seimbang setelah ganti algoritma | lupa `sudo systemctl reload nginx`, atau `fail_timeout` masih menandai server down. Tunggu 10 detik |
| `ab` sangat lambat atau host ngos-ngosan | tutup GUI GNS3/browser, pastikan RAM host tersisa. Jangan menjalankan `ab` dari dalam VM |
| `nginx: [emerg] duplicate upstream` | konfigurasi dobel. Pakai helper `sudo lb-set-algo ...` daripada menulis file manual |
| Semua request masuk satu backend | backend lain ditandai `down` oleh `max_fails=3 fail_timeout=10s`. Cek `sudo tail /var/log/nginx/error.log` di vm-lb |
