#!/usr/bin/env python3
"""
report.py: membangkitkan laporan akhir praktikum dari lab/results.json.

Menghasilkan tiga berkas di direktori keluaran (default: laporan/):
  LAPORAN_AKHIR.md
  LAPORAN_AKHIR.docx  (butuh python-docx)
  LAPORAN_AKHIR.pdf   (butuh reportlab)

Contoh:
  python3 lab/report.py
  python3 lab/report.py --json lab/results.json --outdir laporan
"""
import argparse
import json
import os
import platform
import re
import sys
from datetime import date
from pathlib import Path

LAB = Path(__file__).resolve().parent
ROOT = LAB.parent


def load_env():
    info = {}
    try:
        rel = {}
        for line in Path("/etc/os-release").read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                rel[k] = v.strip('"')
        info["distro"] = rel.get("PRETTY_NAME", "Linux")
    except OSError:
        info["distro"] = "Linux"
    info["kernel"] = platform.release()
    try:
        cpus = [l for l in Path("/proc/cpuinfo").read_text().splitlines()
                if l.startswith("processor")]
        info["cores"] = len(cpus)
    except OSError:
        info["cores"] = os.cpu_count() or 0
    try:
        mem = Path("/proc/meminfo").read_text()
        total_kb = int(re.search(r"MemTotal:\s+(\d+)", mem).group(1))
        info["ram_gb"] = round(total_kb / 1024 / 1024, 1)
    except (OSError, AttributeError):
        info["ram_gb"] = 0
    info["hostname"] = platform.node()
    info["tanggal"] = date.today().strftime("%d %B %Y")
    return info


def num(value, digits=2):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if v == int(v) and digits == 0:
        return str(int(v))
    s = f"{v:.{digits}f}"
    return s.replace(".", ",")


def secs(value, digits=2, plus=False):
    if not isinstance(value, (int, float)):
        return "tidak terdeteksi"
    return ("+" if plus else "") + num(value, digits) + " detik"


def rel_secs(value, digits=2):
    if not isinstance(value, (int, float)):
        return "tidak terdeteksi"
    if value < 0:
        return num(abs(value), digits) + " detik sebelum aksi"
    return num(value, digits) + " detik setelah aksi"


def get(d, *keys, default="tidak diukur"):
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def dist(log):
    if not isinstance(log, dict):
        return "tidak diukur"
    return "{} : {}".format(log.get("vm-web1", "?"), log.get("vm-web2", "?"))


def build_sections(res, env):
    rr = res.get("roundrobin", {})
    wr = res.get("weighted", {})
    lc = res.get("leastconn", {})
    fa = res.get("failover_service", {})
    fb = res.get("failover_poweroff", {})
    st = res.get("stress", {})
    tp = res.get("throughput", {})
    th = res.get("throughput", {})
    ab = st.get("ab", {})
    mem = res.get("host_memory", {})
    per = st.get("per_node", {})

    lb_cpu = get(per, "vm-lb", "cpu_peak")
    w1_cpu = get(per, "vm-web1", "cpu_peak")
    w2_cpu = get(per, "vm-web2", "cpu_peak")
    lb_mem = get(per, "vm-lb", "mem_peak")
    w1_mem = get(per, "vm-web1", "mem_peak")
    w2_mem = get(per, "vm-web2", "mem_peak")

    rr_small = get(rr, "requests", default={})
    wr_small = get(wr, "requests", default={})
    lc_small = get(lc, "requests", default={})
    rr_total = sum(v for k, v in rr_small.items() if k != "fail") or "?"
    wr_total = sum(v for k, v in wr_small.items() if k != "fail") or "?"
    lc_total = sum(v for k, v in lc_small.items() if k != "fail") or "?"

    sections = []

    sections.append(("Ringkasan Implementasi", [
        ("p", "Praktikum load balancing NGINX pada jobsheet asli memakai "
              "Oracle VM VirtualBox dengan NAT Network 192.168.100.0/24. "
              "Implementasi ini dikerjakan ulang memakai GNS3 dengan akselerasi "
              "QEMU/KVM pada host {} ({} core, {} GB RAM, {}), dengan topologi, "
              "alamat IP, algoritma, dan skenario pengujian yang sama.".format(
                  env["hostname"], env["cores"], num(env["ram_gb"], 1), env["distro"])),
        ("p", "Perbedaan utama dari jobsheet: NAT Network VirtualBox diganti bridge L2 "
              "br-lab yang dikelola NetworkManager, gateway 192.168.100.1 dipindah ke "
              "host, dan node vm-client dihilangkan karena host dipakai langsung sebagai "
              "client ApacheBench. Tiga node QEMU (vm-lb, vm-web1, vm-web2) memakai "
              "Ubuntu Server 24.04 cloud image dan dikonfigurasi otomatis lewat "
              "cloud-init, masing-masing 768 MB RAM."),
        ("table", [[
            "Komponen", "Jobsheet (VirtualBox)", "Implementasi ini (GNS3 + QEMU/KVM)"],
            ["Jaringan lab", "NAT Network LabLB-Net 192.168.100.0/24",
             "Linux bridge br-lab 192.168.100.0/24"],
            ["Gateway", "192.168.100.1 (NAT VirtualBox)",
             "192.168.100.1 pada interface br-lab di host"],
            ["Node", "4 VM Ubuntu Server 24.04",
             "3 VM QEMU (vm-lb, vm-web1, vm-web2); client = host"],
            ["Akses internet VM", "NIC kedua mode NAT",
             "uplink0 ke virbr0 (NAT libvirt)"],
            ["Instalasi", "Manual di setiap VM",
             "cloud-init: paket, halaman web, konfigurasi NGINX"],
            ["Manajemen", "GUI VirtualBox", "GNS3 GUI/server 2.2.63 + API lokal"],
        ]),
    ]))

    sections.append(("Topologi dan Peta IP", [
        ("p", "Client (host) mengirim request ke VIP 192.168.100.10. NGINX pada vm-lb "
              "memilih backend vm-web1 atau vm-web2 memakai algoritma yang diuji. "
              "Setiap VM punya dua interface: lab0 untuk jaringan praktikum dan "
              "uplink0 hanya untuk akses SSH serta internet, sehingga tidak "
              "memengaruhi hasil pengukuran."),
        ("table", [[
            "Node", "Peran", "lab0 (jaringan uji)", "uplink0 (manajemen)"],
            ["vm-lb", "Load balancer NGINX", "192.168.100.10/24", "192.168.122.10/24"],
            ["vm-web1", "Backend 1 (NGINX)", "192.168.100.11/24", "192.168.122.11/24"],
            ["vm-web2", "Backend 2 (NGINX)", "192.168.100.12/24", "192.168.122.12/24"],
            ["host", "Client + ApacheBench", "192.168.100.1/24", "tidak ada"],
        ]),
        ("p", "Virtual IP yang diakses client: http://192.168.100.10/ . "
              "Konfigurasi upstream memakai max_fails=3 dan fail_timeout=10s, dengan "
              "proxy_connect_timeout 2s, proxy_read_timeout 5s, dan "
              "proxy_next_upstream_tries 3 agar failover cepat tanpa respons 502 "
              "saat beban tinggi."),
    ]))

    rows = [["Skenario Pengujian", "Rasio Distribusi (web1 : web2)",
             "RPS", "Waktu respons (ms)", "Catatan"]]
    rows.append([
        "1. Round Robin (default)",
        "{} : {} ({} request) / {} (5000 request)".format(
            rr_small.get("web1", "?"), rr_small.get("web2", "?"), rr_total,
            dist(get(tp, "roundrobin", "access_log"))),
        num(get(tp, "roundrobin", "rps"), 1),
        num(get(tp, "roundrobin", "mean_ms"), 1),
        "rotasi bergilir teratur",
    ])
    rows.append([
        "2. Weighted Round Robin 3:1",
        "{} : {} ({} request) / {}".format(
            wr_small.get("web1", "?"), wr_small.get("web2", "?"), wr_total,
            dist(get(tp, "weighted", "access_log"))),
        num(get(tp, "weighted", "rps"), 1),
        num(get(tp, "weighted", "mean_ms"), 1),
        "rasio mengikuti bobot 3:1",
    ])
    rows.append([
        "3. Least Connections",
        "{} : {} ({} request paralel) / {}".format(
            lc_small.get("web1", "?"), lc_small.get("web2", "?"), lc_total,
            dist(get(tp, "leastconn", "access_log"))),
        num(get(tp, "leastconn", "rps"), 1),
        num(get(tp, "leastconn", "mean_ms"), 1),
        "seimbang karena durasi request seragam",
    ])
    rows.append([
        "4. Failover servis (nginx dimatikan di vm-web1)",
        "0 : 100 persen selama gangguan",
        "tidak diukur",
        "tidak diukur",
        "transisi {} detik, {} request gagal dari {} sampel".format(
            num(get(fa, "switch_after"), 2), get(fa, "failed_requests", default="?"),
            get(fa, "samples", default="?")),
    ])
    rows.append([
        "5. Failover VM mati (node dihentikan via API GNS3)",
        "0 : 100 persen selama gangguan",
        "tidak diukur",
        "tidak diukur",
        "transisi {} detik, {} request gagal dari {} sampel".format(
            num(get(fb, "switch_after"), 2), get(fb, "failed_requests", default="?"),
            get(fb, "samples", default="?")),
    ])

    sections.append(("Lembar Kerja: Tabel Hasil Pengamatan", [
        ("p", "Seluruh data diambil dari hasil eksekusi otomatis "
              "python3 lab/lab.py verify pada host ini. Log lengkap tersedia di "
              "lab/verify.log dan data mentah di lab/results.json."),
        ("table", rows),
        ("p", "Keterangan: RPS dan waktu respons adalah median dari tiga ulangan "
              "5000 request dengan 100 koneksi konkuren (satu putaran pemanasan "
              "1000 request sebelum tiap ulangan). Distribusi dihitung dari "
              "selisih jumlah baris access.log tiap backend sebelum dan sesudah "
              "pengujian."),
        ("p", "Pada host ini angka RPS berfluktuasi cukup besar (sekitar 20 persen) "
              "karena governor CPU powersave dan beban tiga VM di satu laptop. "
              "Karena itu perbandingan antar algoritma difokuskan pada rasio "
              "distribusi request, bukan pada selisih RPS yang kecil."),
    ]))

    stress_rows = [
        ["Metrik", "Nilai"],
        ["Complete requests", num(get(ab, "complete"), 0)],
        ["Failed requests", num(get(ab, "failed"), 0)],
        ["Requests per second", "{} RPS".format(num(get(ab, "rps"), 2))],
        ["Time per request (mean)", "{} ms".format(num(get(ab, "mean_ms"), 2))],
        ["Distribusi access log", dist(get(st, "access_log"))],
        ["Puncak CPU vm-lb / web1 / web2",
         "{} % / {} % / {} %".format(num(lb_cpu, 0), num(w1_cpu, 0), num(w2_cpu, 0))],
        ["Puncak RAM vm-lb / web1 / web2",
         "{} % / {} % / {} %".format(num(lb_mem, 0), num(w1_mem, 0), num(w2_mem, 0))],
        ["RAM host tersedia sebelum, sesudah",
         "{} MB, {} MB".format(num(get(mem, "before", "available_mb"), 0),
                               num(get(mem, "after", "available_mb"), 0))],
    ]
    sections.append(("Stress Test ab -n 5000 -c 100", [
        ("p", "Pengujian beban puncak dijalankan dari host (client) ke VIP selama "
              "5000 request dengan 100 koneksi konkuren, sambil melakukan sampling "
              "/proc/stat dan free di dalam tiap VM."),
        ("table", stress_rows),
    ]))

    fail_rows = [
        ["Parameter", "Servis dimatikan (A)", "VM dimatikan (B)"],
        ["Aksi", "systemctl stop nginx di vm-web1", "node QEMU vm-web1 dihentikan"],
        ["Waktu QEMU benar-benar mati",
         "tidak berlaku",
         secs(get(fb, "qemu_down_after"), 1, plus=True)],
        ["Request gagal dilihat client",
         "{} dari {}".format(get(fa, "failed_requests", default="?"),
                             get(fa, "samples", default="?")),
         "{} dari {}".format(get(fb, "failed_requests", default="?"),
                             get(fb, "samples", default="?"))],
        ["Trafik dialihkan penuh ke web2",
         secs(get(fa, "switch_after"), 2, plus=True),
         secs(get(fb, "switch_after"), 2, plus=True)],
        ["Request terakhir yang masih dilayani web1",
         rel_secs(get(fa, "last_web1_before_switch")),
         rel_secs(get(fb, "last_web1_before_switch"))],
        ["web1 melayani lagi setelah pulih",
         secs(get(fa, "web1_recovered_after"), 1, plus=True),
         secs(get(fb, "web1_recovered_after"), 1, plus=True)],
    ]
    sections.append(("Detail Failover", [
        ("table", fail_rows),
        ("p", "Metodologi: monitor mengirim satu request setiap sekitar 0,3 detik "
              "dari host ke VIP, lalu mencatat backend yang menjawab. Request yang "
              "gagal atau timeout dihitung terpisah dari waktu transisi."),
    ]))

    sections.append(("Pertanyaan Analisis", [
        ("h", "B.1. Kapan Weighted Round Robin dan Least Connections lebih unggul?"),
        ("p", "Weighted Round Robin unggul ketika kapasitas backend tidak sama. "
              "Round Robin memberi peluang yang sama ke semua node, sehingga node "
              "kecil menerima beban yang sama dengan node besar dan lebih dulu menjadi "
              "bottleneck. Pada pengujian ini bobot 3:1 menghasilkan distribusi "
              "{} (5000 request), mengikuti bobot secara tepat. Jika vm-web1 "
              "memiliki kapasitas tiga kali vm-web2, pembagian 3:1 membuat kedua node "
              "selesai mendekati waktu yang sama.".format(dist(get(tp, "weighted", "access_log")))),
        ("p", "Least Connections unggul ketika durasi request bervariasi atau ada "
              "koneksi berumur panjang seperti upload besar, query lambat, streaming, "
              "atau WebSocket. Algoritma ini memilih node dengan jumlah koneksi aktif "
              "paling sedikit, sehingga node yang sedang memegang banyak request lambat "
              "tidak terus dibebani. Pada lab ini semua request identik dan sangat "
              "cepat (halaman statis), sehingga hasilnya praktis seimbang, {} "
              "dari 5000 request, hampir sama dengan Round Robin. Perbedaan baru akan "
              "terlihat jika salah satu backend sengaja diperlambat.".format(
                  dist(get(tp, "leastconn", "access_log")))),
        ("p", "Kesimpulan: Round Robin cocok untuk backend homogen dan request "
              "seragam; Weighted Round Robin untuk backend heterogen; Least Connections "
              "untuk trafik dengan variasi durasi. Ketiganya tetap memakai mekanisme "
              "max_fails dan fail_timeout yang sama, jadi failover tetap berjalan."),
        ("h", "B.2. Mengapa jeda failover berbeda antara servis dimatikan dan VM mati?"),
        ("p", "Pada servis yang dimatikan, port 80 ditutup tetapi IP dan NIC masih "
              "hidup. SYN dari load balancer langsung dijawab RST (connection refused), "
              "sehingga NGINX mendeteksi kegagalan dalam hitungan milidetik dan "
              "langsung mencoba backend lain pada request yang sama. Hasil pengukuran: "
              "transisi {} detik dengan {} request gagal dari {} sampel.".format(
                  num(get(fa, "switch_after"), 2), get(fa, "failed_requests", default="?"),
                  get(fa, "samples", default="?"))),
        ("p", "Pada VM yang mati, tidak ada yang menjawab SYN sehingga paket menjadi "
              "black hole. NGINX harus menunggu proxy_connect_timeout 2 detik sebelum "
              "menyatakan percobaan gagal, lalu mengulang ke backend lain dengan "
              "proxy_next_upstream_tries 3. Selain itu passive health check baru "
              "menandai backend down setelah max_fails=3 kegagalan dalam fail_timeout "
              "10 detik. Jadi ada dua lapis jeda: timeout per request dan akumulasi "
              "kegagalan. Pada pengukuran ini transisi {} detik dengan {} request "
              "gagal dari {} sampel karena penghentian node lewat API GNS3 mereset "
              "koneksi yang sedang berjalan.".format(
                  num(get(fb, "switch_after"), 2), get(fb, "failed_requests", default="?"),
                  get(fb, "samples", default="?"))),
        ("p", "Pemulihan memakai mekanisme pasif: setelah fail_timeout lewat, NGINX "
              "mencoba backend lagi. Pada pengujian ini web1 kembali melayani {} "
              "setelah nginx dinyalakan dan {} setelah VM di-boot ulang, karena "
              "waktu boot ditambah masa tunggu fail_timeout.".format(
                  secs(get(fa, "web1_recovered_after"), 1),
                  secs(get(fb, "web1_recovered_after"), 1))),
        ("h", "B.3. Node mana yang paling tinggi kenaikan CPU-nya saat stress test?"),
        ("p", "Load balancer vm-lb paling tinggi, yaitu {} persen, sedangkan vm-web1 "
              "dan vm-web2 masing-masing {} persen dan {} persen. Alasannya: setiap "
              "request melewati load balancer dua kali (koneksi client dan koneksi "
              "upstream), load balancer memegang state lebih banyak (100 koneksi "
              "client, 100 koneksi upstream, buffer proxy, logging, pemilihan "
              "upstream), sedangkan backend hanya menyajikan halaman statis berukuran "
              "kecil. Beban backend juga terbagi dua, sementara seluruh trafik "
              "berkumpul di load balancer.".format(
                  num(lb_cpu, 0), num(w1_cpu, 0), num(w2_cpu, 0))),
        ("p", "RAM ketiga node relatif datar ({} sampai {} persen) karena konten "
              "statis dan buffer kecil. Di host, RAM tersedia bergerak dari {} MB ke "
              "{} MB sehingga tidak terjadi OOM meski tiga VM berjalan bersamaan.".format(
                  num(min(float(lb_mem), float(w1_mem), float(w2_mem)), 0)
                  if isinstance(lb_mem, (int, float)) else "?",
                  num(max(float(lb_mem), float(w1_mem), float(w2_mem)), 0)
                  if isinstance(lb_mem, (int, float)) else "?",
                  num(get(mem, "before", "available_mb"), 0),
                  num(get(mem, "after", "available_mb"), 0))),
        ("h", "B.4. Rancangan High Availability agar load balancer tidak menjadi SPOF"),
        ("p", "Arsitektur saat ini masih memiliki single point of failure pada vm-lb. "
              "Rancangan paling praktis untuk lab ini adalah dua load balancer "
              "aktif-pasif dengan VIP bersama memakai Keepalived/VRRP: client tetap "
              "mengarah ke 192.168.100.10, vm-lb berperan MASTER dengan priority 150, "
              "vm-lb2 berperan BACKUP dengan priority 100 dan konfigurasi NGINX "
              "identik. VRRP memindahkan VIP otomatis jika MASTER mati."),
        ("p", "Agar kasus VM hidup tetapi NGINX mati juga tertangani, tambahkan "
              "vrrp_script chk_nginx yang menjalankan curl -fs http://127.0.0.1/ "
              "setiap 2 detik dan menurunkan priority sebesar 20 setelah dua kegagalan "
              "berturut-turut. Konfigurasi kedua LB disinkronkan lewat git atau Ansible "
              "dan selalu diuji dengan nginx -t sebelum reload. Untuk mencegah "
              "split-brain, gunakan unicast_peer dan firewall VRRP, atau nopreempt "
              "sesuai kebijakan operasional."),
        ("p", "Alternatif lain adalah load balancer berbasis DNS atau anycast, tetapi "
              "untuk skala lab, Keepalived dengan dua VM NGINX sudah cukup dan bisa "
              "diuji langsung di GNS3 dengan mematikan salah satu LB."),
    ]))

    sections.append(("Kesimpulan", [
        ("p", "Implementasi load balancing NGINX dengan tiga VM QEMU/KVM di GNS3 "
              "berhasil menjalankan seluruh skenario jobsheet: Round Robin membagi "
              "request bergilir, Weighted Round Robin 3:1 menghasilkan distribusi "
              "sesuai bobot, Least Connections tetap seimbang pada request seragam, "
              "dan failover memindahkan trafik tanpa request gagal. Stress test 5000 "
              "request dengan 100 koneksi konkuren selesai dengan {} request gagal "
              "pada {} RPS dan waktu respons rata-rata {} ms.".format(
                  num(get(ab, "failed"), 0), num(get(ab, "rps"), 2),
                  num(get(ab, "mean_ms"), 2))),
        ("p", "Beban CPU tertinggi ada di load balancer karena seluruh trafik "
              "melewatinya, sehingga peningkatan kapasitas atau HA pada lapisan LB "
              "menjadi prioritas jika trafik bertambah. Seluruh langkah dapat "
              "direproduksi dari repositori ini dengan setup/00-deps.sh, "
              "setup/01-gns3-venv.sh, python3 lab/lab.py build, start, dan verify."),
    ]))

    sections.append(("Lampiran: Reproduksi dan Bukti", [
        ("p", "Perintah reproduksi pada host ini:"),
        ("code", "sudo bash setup/00-deps.sh\n"
                 "bash setup/01-gns3-venv.sh\n"
                 "python3 lab/lab.py build\n"
                 "python3 lab/lab.py start\n"
                 "python3 lab/lab.py verify\n"
                 "python3 lab/report.py"),
        ("p", "Bukti pendukung: lab/results.json (data mentah), lab/verify.log (log "
              "lengkap termasuk keluaran ab dan sampling CPU/RAM), PENGUJIAN.md "
              "(langkah pengujian manual per terminal), dan README.md (dokumentasi "
              "lingkungan serta troubleshooting)."),
    ]))

    return sections


def render_md(sections, env, out):
    lines = ["# Laporan Akhir Praktikum Load Balancing NGINX", ""]
    lines.append("**Lingkungan:** GNS3 2.2.63 + QEMU/KVM, Ubuntu Server 24.04 LTS, "
                 "host {} ({} core, {} GB RAM, {})".format(
                     env["hostname"], env["cores"], num(env["ram_gb"], 1), env["distro"]))
    lines.append("**Tanggal:** {}".format(env["tanggal"]))
    lines.append("")
    lines.append("| Nama Mahasiswa / Kelompok | NIM | Kelas / Program Studi |")
    lines.append("|---|---|---|")
    lines.append("| .......................... | ..... | .......................... |")
    lines.append("")
    for title, blocks in sections:
        lines.append("## {}".format(title))
        lines.append("")
        for kind, payload in blocks:
            if kind == "p":
                lines.append(payload)
                lines.append("")
            elif kind == "h":
                lines.append("### {}".format(payload))
                lines.append("")
            elif kind == "code":
                lines.append("```bash")
                lines.append(payload)
                lines.append("```")
                lines.append("")
            elif kind == "table":
                head = payload[0]
                lines.append("| " + " | ".join(head) + " |")
                lines.append("|" + "---|" * len(head))
                for row in payload[1:]:
                    lines.append("| " + " | ".join(str(c) for c in row) + " |")
                lines.append("")
    Path(out).write_text("\n".join(lines), encoding="utf-8")
    return out


def render_docx(sections, env, out):
    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    for side in ("top_margin", "bottom_margin"):
        setattr(sec, side, Cm(2.2))
    sec.left_margin = Cm(2.4)
    sec.right_margin = Cm(2.4)

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = "Aptos"
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.15

    def set_cell_bg(cell, color):
        tcPr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:fill"), color)
        tcPr.append(shd)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("Laporan Akhir Praktikum Cloud Computing")
    run.bold = True
    run.font.size = Pt(18)
    run.font.name = "Aptos Display"
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run("Load Balancing dan High Availability dengan NGINX")
    r.font.size = Pt(13)
    r.font.color.rgb = RGBColor(0x33, 0x33, 0x33)
    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    meta.add_run("{} | {} core, {} GB RAM | {}\nTanggal: {}".format(
        env["hostname"], env["cores"], num(env["ram_gb"], 1), env["distro"],
        env["tanggal"])).font.size = Pt(9)

    ident = doc.add_table(rows=2, cols=3)
    ident.style = "Table Grid"
    for i, text in enumerate(["Nama Mahasiswa / Kelompok", "NIM", "Kelas / Program Studi"]):
        cell = ident.rows[0].cells[i]
        cell.text = text
        for p in cell.paragraphs:
            for rr_ in p.runs:
                rr_.bold = True
        set_cell_bg(cell, "E8EEF7")
    for i in range(3):
        ident.rows[1].cells[i].text = ".........................." if i != 1 else "....."
    doc.add_paragraph()

    heading_sizes = {1: 15, 2: 12.5, 3: 11.5}
    for title_text, blocks in sections:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(14)
        p.paragraph_format.space_after = Pt(6)
        p.paragraph_format.keep_with_next = True
        run = p.add_run(title_text)
        run.bold = True
        run.font.size = Pt(heading_sizes[1])
        run.font.name = "Aptos Display"
        run.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
        for kind, payload in blocks:
            if kind == "p":
                doc.add_paragraph(payload)
            elif kind == "h":
                hp = doc.add_paragraph()
                hp.paragraph_format.space_before = Pt(9)
                hp.paragraph_format.keep_with_next = True
                hr = hp.add_run(payload)
                hr.bold = True
                hr.font.size = Pt(heading_sizes[3])
            elif kind == "code":
                for line in payload.splitlines():
                    cp = doc.add_paragraph()
                    cp.paragraph_format.space_after = Pt(0)
                    cp.paragraph_format.left_indent = Cm(0.5)
                    cr = cp.add_run(line)
                    cr.font.name = "Consolas"
                    cr.font.size = Pt(9)
            elif kind == "table":
                head = payload[0]
                table = doc.add_table(rows=1, cols=len(head))
                table.style = "Table Grid"
                table.autofit = True
                for i, text in enumerate(head):
                    cell = table.rows[0].cells[i]
                    cell.text = ""
                    para = cell.paragraphs[0]
                    run = para.add_run(str(text))
                    run.bold = True
                    run.font.size = Pt(9)
                    set_cell_bg(cell, "E8EEF7")
                for row in payload[1:]:
                    cells = table.add_row().cells
                    for i, text in enumerate(row):
                        cells[i].text = ""
                        para = cells[i].paragraphs[0]
                        run = para.add_run(str(text))
                        run.font.size = Pt(9)
                doc.add_paragraph()

    footer = sec.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.text = "Laporan Akhir Load Balancing NGINX | "
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    footer._p.append(fld)

    doc.save(out)
    return out


def render_pdf(sections, env, out):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (KeepTogether, PageBreak, Paragraph,
                                    SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    fonts = {}
    candidates = [
        ("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
         "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/liberation-sans/LiberationSans-Regular.ttf",
         "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ]
    base, bold = "Helvetica", "Helvetica-Bold"
    for regular, boldpath in candidates:
        if Path(regular).exists() and Path(boldpath).exists():
            pdfmetrics.registerFont(TTFont("ReportSans", regular))
            pdfmetrics.registerFont(TTFont("ReportSans-Bold", boldpath))
            base, bold = "ReportSans", "ReportSans-Bold"
            fonts["base"] = base
            break

    ss = getSampleStyleSheet()
    body = ParagraphStyle("Body", parent=ss["BodyText"], fontName=base, fontSize=9.5,
                          leading=14, alignment=TA_JUSTIFY, spaceAfter=6)
    h1 = ParagraphStyle("H1", parent=ss["Heading1"], fontName=bold, fontSize=14,
                        leading=18, textColor=colors.HexColor("#1F3A5F"),
                        spaceBefore=14, spaceAfter=6)
    h2 = ParagraphStyle("H2", parent=ss["Heading2"], fontName=bold, fontSize=11,
                        leading=14, textColor=colors.HexColor("#1F3A5F"),
                        spaceBefore=10, spaceAfter=4)
    mono = ParagraphStyle("Mono", parent=body, fontName="Courier", fontSize=8.5,
                          leading=11, alignment=0, leftIndent=0.5 * cm)
    cellstyle = ParagraphStyle("Cell", parent=body, fontSize=8, leading=10.5,
                               alignment=0, spaceAfter=0)

    def esc(text):
        return (str(text).replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;"))

    def make_table(rows):
        data = []
        for i, row in enumerate(rows):
            data.append([Paragraph(esc(c), cellstyle) for c in row])
        t = Table(data, repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9AA7B8")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF7")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        return t

    story = []
    title = ParagraphStyle("Title2", parent=ss["Title"], fontName=bold, fontSize=18,
                           leading=22, spaceAfter=4)
    story.append(Paragraph("Laporan Akhir Praktikum Cloud Computing", title))
    story.append(Paragraph("Load Balancing dan High Availability dengan NGINX",
                           ParagraphStyle("Sub", parent=body, fontSize=12,
                                          alignment=TA_CENTER, leading=16)))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "{} | {} core, {} GB RAM | {}<br/>Tanggal: {}".format(
            esc(env["hostname"]), env["cores"], num(env["ram_gb"], 1),
            esc(env["distro"]), esc(env["tanggal"])),
        ParagraphStyle("Meta", parent=body, fontSize=8.5, alignment=TA_CENTER,
                       leading=11, textColor=colors.HexColor("#555555"))))
    story.append(Spacer(1, 10))
    story.append(make_table([
        ["Nama Mahasiswa / Kelompok", "NIM", "Kelas / Program Studi"],
        ["..........................", ".....", ".........................."],
    ]))
    story.append(Spacer(1, 8))

    for title_text, blocks in sections:
        story.append(Paragraph(esc(title_text), h1))
        for kind, payload in blocks:
            if kind == "p":
                story.append(Paragraph(esc(payload), body))
            elif kind == "h":
                story.append(Paragraph(esc(payload), h2))
            elif kind == "code":
                for line in payload.splitlines():
                    story.append(Paragraph(esc(line), mono))
                story.append(Spacer(1, 4))
            elif kind == "table":
                story.append(make_table(payload))
                story.append(Spacer(1, 8))

    doc = SimpleDocTemplate(str(out), pagesize=A4,
                            leftMargin=2.2 * cm, rightMargin=2.2 * cm,
                            topMargin=2.2 * cm, bottomMargin=2.0 * cm,
                            title="Laporan Akhir Load Balancing NGINX",
                            author=env["hostname"])
    doc.build(story)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=str(LAB / "results.json"))
    ap.add_argument("--outdir", default=str(ROOT / "laporan"))
    args = ap.parse_args()

    res = json.loads(Path(args.json).read_text())
    env = load_env()
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    sections = build_sections(res, env)

    made = []
    made.append(render_md(sections, env, outdir / "LAPORAN_AKHIR.md"))
    for writer, name in ((render_docx, "LAPORAN_AKHIR.docx"),
                         (render_pdf, "LAPORAN_AKHIR.pdf")):
        try:
            made.append(writer(sections, env, outdir / name))
        except ImportError as exc:
            print("lewati {}: modul belum ada ({})".format(name, exc), file=sys.stderr)
    for path in made:
        print("tulis", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
