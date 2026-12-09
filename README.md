# Ứng dụng web tải video YouTube / Facebook

Dán link → xem thông tin video → chọn chất lượng (Tốt nhất, 1080p, 720p, 480p, 360p hoặc MP3) → tải về.
Ứng dụng chạy trên **một máy chủ**; người dùng chỉ cần trình duyệt, không cài gì trên máy mình.

> Vì sao cần máy chủ? Trình duyệt bị chặn (CORS) khi tự lấy video từ YouTube/Facebook,
> nên phải có backend (yt-dlp + ffmpeg) làm việc này. Cài một lần trên máy chủ, mọi người dùng chung.

## Cách 1 — Docker (khuyên dùng)

```bash
cd video-downloader
docker compose up -d --build
```

Mở trình duyệt: `http://<địa-chỉ-máy-chủ>:8000`

Cập nhật yt-dlp (nên làm khi YouTube thay đổi và tải bị lỗi):

```bash
docker compose build --no-cache && docker compose up -d
```

## Cách 2 — Chạy trực tiếp bằng Python

Cần Python 3.10+ và **ffmpeg** (để ghép video + âm thanh và xuất MP3).

```bash
cd video-downloader
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Mở `http://localhost:8000`.

Cập nhật yt-dlp: `pip install -U yt-dlp`

## Cấu hình (biến môi trường)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `APP_PASSWORD` | (trống) | Mã truy cập. **Nên đặt** nếu máy chủ mở ra Internet để tránh người lạ dùng |
| `SECRET_KEY` | ngẫu nhiên | Khoá phiên đăng nhập |
| `FILE_TTL_SECONDS` | 3600 | Thời gian giữ file trên máy chủ trước khi tự xoá |
| `MAX_CONCURRENT_JOBS` | 3 | Số video tải đồng thời |
| `MAX_DURATION_SECONDS` | 10800 | Độ dài video tối đa (3 giờ) |
| `COOKIES_FILE` | (trống) | Đường dẫn `cookies.txt` (định dạng Netscape) để tải video cần đăng nhập |
| `PORT` | 8000 | Cổng chạy (khi dùng `python app.py`) |

## Lưu ý

- Chỉ nhận link YouTube (`youtube.com`, `youtu.be`) và Facebook (`facebook.com`, `fb.watch`).
- Video Facebook ở chế độ công khai tải được trực tiếp; video trong nhóm kín / riêng tư cần `cookies.txt`.
- Link playlist sẽ bị từ chối — dán link từng video.
- Nếu YouTube báo lỗi kiểu "Sign in to confirm you're not a bot" (thường gặp khi máy chủ là VPS/cloud),
  chạy ứng dụng trên một máy trong mạng trường/văn phòng, hoặc cấu hình `cookies.txt`.
- Chỉ tải nội dung bạn có quyền sử dụng; điều khoản của YouTube/Facebook hạn chế việc tải video ngoài tính năng chính thức của họ.

## Cấu trúc

```
video-downloader/
├── app.py              # Backend Flask + yt-dlp
├── templates/index.html# Giao diện (HTML/CSS/JS thuần)
├── requirements.txt
├── Dockerfile
└── docker-compose.yml
```
# taifacebookyoutube
