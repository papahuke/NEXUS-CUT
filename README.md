# Nexus Cut

**by PapahUke** · app clipper untuk streamer League of Legends


App desktop Windows (tema gelap modern, CustomTkinter) untuk memotong momen seru dari rekaman stream League of Legends.

## Cara kerja
1. **Saat stream**: buka app, klik **Mulai Sesi**.
   - Tekan **F9** (bisa diganti) kapan saja untuk menandai momen. Tekan *setelah* momennya terjadi, app ambil 30 detik ke belakang.
   - Kill, double/triple/quadra/penta kill, first blood, steal Dragon/Baron, dan ace tim kamu **ditandai otomatis** dari API resmi game (Live Client Data API, `127.0.0.1:2999`). Ini API lokal bawaan game, bukan mod, jadi aman dipakai.
2. **Setelah stream**: buka tab **Editor**, cek dan atur klipnya, lalu klik **Ekspor**.
   - *Cepat*: tanpa encode, hasilnya instan, tanpa efek (awal klip bisa meleset 1-2 detik).
   - *16:9*: 1920x1080, potongan tepat, semua efek terpakai.
   - *9:16 Blur*: 1080x1920 dengan latar blur, siap untuk TikTok/Shorts/Reels.
   - *9:16 Crop*: 1080x1920 penuh, kamu pilih bagian layar yang dipotong (kiri/tengah/kanan).

Momen yang berdekatan otomatis digabung jadi satu klip (misal kill + doublekill + steal).

## Instalasi
**Paling gampang: `NexusCut.exe`** (tidak perlu Python). Download dari halaman Releases, taruh di folder sendiri (misal `D:\Nexus Cut`), lalu double-click. Saat pertama dibuka, app menawarkan unduh ffmpeg otomatis.

**Versi script (Python):** install Python 3.10+ (centang *Add python.exe to PATH*), lalu double-click `Jalankan Nexus Cut.bat`. Untuk membuat .exe sendiri: `Buat EXE.bat`.

**Update:** app mengecek versi baru saat dibuka. Kalau ada, muncul tombol **⬇ Update** di kanan atas; klik dan app membuka ulang dengan versi baru. Bisa juga lewat Pengaturan → Cek update.

## Rekam langsung dari app (tanpa OBS/Streamlabs)
Nyalakan **Rekam langsung dari app** di tab Live (default sudah nyala). Saat klik **Mulai Sesi**, app merekam layar + suara game + mic. Saat **Stop Sesi**, rekaman disimpan ke `Videos\Nexus Cut` dan tab Editor otomatis terisi, tinggal atur dan klik Ekspor.

- Video direkam pakai encoder GPU (NVIDIA / AMD / Intel) supaya ringan; kalau tidak ada, pakai CPU 30 fps.
- Set LoL ke mode **Borderless** (Settings → Video → Window Mode) supaya layar pasti terekam.
- Monitor yang direkam bisa dipilih di Pengaturan. Kalau game sudah terbuka saat Mulai Sesi, app otomatis memilih monitor tempat game berada.
- Kalau rekaman layar sempat terputus (misal layar berganti mode saat game dibuka), app otomatis menyambung lagi dan menyimpan rekaman dalam beberapa bagian. Klip dari semua bagian tetap muncul di tab Editor.

## Editor
Setelah Stop Sesi, tab **Editor** otomatis terisi daftar klip dari momen yang ditandai.

- **Preview dengan suara**: klik klip untuk memutar. Preview sudah memakai efek dan format yang dipilih, jadi yang terlihat sama dengan hasil ekspor.
- **Timeline**: bar atas = seluruh rekaman, bar bawah = klip yang dipilih. Drag ujung emas untuk mengubah awal/akhir klip, klik di dalam klip untuk lompat ke detik itu, scroll mouse untuk zoom. Tombol −1/+1 untuk geser per detik.
- **Teks judul**: muncul otomatis di detik momen (misal "TRIPLE KILL!" dengan logonya). Teksnya bisa diganti per klip.
- **Slow motion 0.5x** dan **zoom** di sekitar momen.
- **Volume suara game dan mic** per klip. Rekaman dari Nexus Cut menyimpan suara game dan mic di jalur terpisah. Rekaman dari software lain cuma bisa diatur volume totalnya.
- **Posisi crop 9:16**: geser ke kiri/kanan untuk memilih bagian layar di format 9:16 Crop.
- **Watermark**: nama kamu (default PapahUke) + logo kecil di setiap klip.
- **Montage**: nyalakan "Gabung jadi montage" untuk menyatukan semua klip yang dicentang jadi satu video, dengan transisi Fade, Hitam, Geser, atau Tanpa.
- **Terapkan ke semua klip**: salin pengaturan efek klip ini ke klip lain.
- **Ikon champion**: setiap momen menampilkan ikon champion terkait (korban kill/assist, pembunuh saat mati, atau champion kamu untuk multikill). Ikon diunduh otomatis dari Data Dragon (server resmi Riot) dan disimpan di folder `cache`. Bisa dimatikan di Pengaturan.
- Di tab Studio, klik momen mana pun untuk langsung lompat ke klipnya.
- Opsional (mati default): notifikasi kecil di pojok layar + bunyi setiap momen ditandai. Nyalakan di Pengaturan kalau mau.

## Rekaman dari software lain
App ini memotong dari **rekaman lokal** di komputer, jadi rekaman harus dinyalakan saat live.

- **Streamlabs Desktop**: klik tombol **REC** di bawah (atau Settings → Output → Recording untuk folder). Jam mulai rekaman dibaca otomatis dari nama file.
- **TikTok LIVE Studio**: nyalakan rekaman lokal di Settings → Recording sebelum live (menurut panduan pihak ketiga; letak menunya bisa sedikit beda). Jam mulai dihitung otomatis dari waktu file selesai ditulis dikurangi durasi video. Jangan rename/copy file-nya sebelum dipotong.
- **OBS Studio** (opsional): nyalakan Tools → WebSocket Server Settings, lalu aktifkan switch OBS di app untuk timing paling presisi.

Kalau jam mulai tidak terdeteksi (misal video hasil download replay), isi "Rekaman mulai" manual dengan jam kamu mulai live.

## Catatan
- Kalau hotkey F9 tidak jalan saat di dalam game, jalankan app sebagai Administrator.
- File sesi tersimpan di folder `sesi/`, rekaman di `Videos\Nexus Cut`, klip di `Videos\Nexus Cut\Klip`.

---
Nexus Cut was created under Riot Games' "Legal Jibber Jabber" policy using assets owned by Riot Games. Riot Games does not endorse or sponsor this project.
