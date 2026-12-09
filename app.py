"""
Ứng dụng web tải video YouTube / Facebook.
Backend: Flask + yt-dlp + ffmpeg.
"""
import os
import re
import shutil
import threading
import time
import uuid
from functools import wraps
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request, send_file, session, abort
import yt_dlp

# ----------------------------------------------------------------------------
# Cấu hình (đặt qua biến môi trường)
# ----------------------------------------------------------------------------
DOWNLOAD_DIR = os.environ.get("DOWNLOAD_DIR", os.path.join(os.path.dirname(__file__), "downloads"))
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")          # để trống = không cần mật khẩu
COOKIES_FILE = os.environ.get("COOKIES_FILE", "")          # cookies.txt cho video Facebook riêng tư
FILE_TTL_SECONDS = int(os.environ.get("FILE_TTL_SECONDS", "3600"))   # xoá file sau 1 giờ
MAX_DURATION_SECONDS = int(os.environ.get("MAX_DURATION_SECONDS", "10800"))  # tối đa 3 giờ
MAX_CONCURRENT_JOBS = int(os.environ.get("MAX_CONCURRENT_JOBS", "3"))

ALLOWED_HOSTS = (
    "youtube.com", "youtu.be", "youtube-nocookie.com",
    "facebook.com", "fb.watch", "fb.com",
)

QUALITY_OPTIONS = {
    "best":  "Tốt nhất (MP4)",
    "1080":  "1080p (MP4)",
    "720":   "720p (MP4)",
    "480":   "480p (MP4)",
    "360":   "360p (MP4)",
    "audio": "Chỉ âm thanh (MP3)",
}

os.makedirs(DOWNLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", os.urandom(24))

jobs = {}                 # job_id -> dict trạng thái
jobs_lock = threading.Lock()
job_semaphore = threading.BoundedSemaphore(MAX_CONCURRENT_JOBS)


# ----------------------------------------------------------------------------
# Tiện ích
# ----------------------------------------------------------------------------
def is_allowed_url(url: str) -> bool:
    try:
        p = urlparse(url.strip())
    except ValueError:
        return False
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    host = p.hostname.lower()
    return any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def base_ydl_opts() -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "restrictfilenames": False,
        "socket_timeout": 30,
    }
    if COOKIES_FILE and os.path.isfile(COOKIES_FILE):
        opts["cookiefile"] = COOKIES_FILE
    return opts


def format_selector(quality: str) -> str:
    if quality == "audio":
        return "bestaudio/best"
    if quality == "best":
        return "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
    h = int(quality)
    return (
        f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
    )


def safe_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", name).strip()
    return (name or "video")[:150]


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if APP_PASSWORD and not session.get("ok"):
            return jsonify(error="Bạn cần nhập mã truy cập."), 401
        return f(*args, **kwargs)
    return wrapper


def friendly_error(e: Exception) -> str:
    msg = str(e)
    low = msg.lower()
    if "private" in low or "login" in low or "cookies" in low or "sign in" in low:
        return "Video riêng tư hoặc cần đăng nhập. Chỉ tải được video công khai (hoặc cấu hình cookies)."
    if "unsupported url" in low:
        return "Đường dẫn không được hỗ trợ."
    if "unavailable" in low:
        return "Video không khả dụng (đã bị xoá, chặn theo vùng hoặc giới hạn độ tuổi)."
    if "ffmpeg" in low:
        return "Máy chủ thiếu ffmpeg để ghép video/âm thanh."
    return "Lỗi: " + re.sub(r"\x1b\[[0-9;]*m", "", msg)[:300]


# ----------------------------------------------------------------------------
# Dọn file cũ
# ----------------------------------------------------------------------------
def cleanup_loop():
    while True:
        now = time.time()
        with jobs_lock:
            expired = [jid for jid, j in jobs.items() if now - j["created"] > FILE_TTL_SECONDS]
            for jid in expired:
                jobs.pop(jid, None)
        for jid in expired:
            shutil.rmtree(os.path.join(DOWNLOAD_DIR, jid), ignore_errors=True)
        # Xoá cả thư mục mồ côi (ví dụ sau khi khởi động lại)
        for d in os.listdir(DOWNLOAD_DIR):
            path = os.path.join(DOWNLOAD_DIR, d)
            if os.path.isdir(path) and now - os.path.getmtime(path) > FILE_TTL_SECONDS:
                shutil.rmtree(path, ignore_errors=True)
        time.sleep(300)


threading.Thread(target=cleanup_loop, daemon=True).start()


# ----------------------------------------------------------------------------
# Tải video (chạy nền)
# ----------------------------------------------------------------------------
def run_download(job_id: str, url: str, quality: str):
    job_dir = os.path.join(DOWNLOAD_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)

    def hook(d):
        with jobs_lock:
            j = jobs.get(job_id)
            if not j:
                return
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                j["status"] = "downloading"
                j["progress"] = round(done * 100 / total, 1) if total else j.get("progress", 0)
                j["speed"] = d.get("speed")
                j["eta"] = d.get("eta")
            elif d["status"] == "finished":
                j["status"] = "processing"

    def pp_hook(d):
        if d.get("status") == "started":
            with jobs_lock:
                if job_id in jobs:
                    jobs[job_id]["status"] = "processing"

    opts = base_ydl_opts()
    opts.update({
        "format": format_selector(quality),
        "outtmpl": os.path.join(job_dir, "%(title).150B [%(id)s].%(ext)s"),
        "progress_hooks": [hook],
        "postprocessor_hooks": [pp_hook],
        "merge_output_format": "mp4",
    })
    if quality == "audio":
        opts.pop("merge_output_format")
        opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }]

    with job_semaphore:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
            files = [f for f in os.listdir(job_dir)
                     if not f.endswith((".part", ".ytdl", ".temp"))]
            if not files:
                raise RuntimeError("Không tìm thấy file sau khi tải.")
            # chọn file lớn nhất (phòng trường hợp còn file phụ)
            files.sort(key=lambda f: os.path.getsize(os.path.join(job_dir, f)), reverse=True)
            with jobs_lock:
                jobs[job_id].update(status="done", progress=100, filename=files[0])
        except Exception as e:  # noqa: BLE001
            with jobs_lock:
                if job_id in jobs:
                    jobs[job_id].update(status="error", error=friendly_error(e))


# ----------------------------------------------------------------------------
# Routes
# ----------------------------------------------------------------------------
@app.get("/")
def index():
    return render_template("index.html",
                           need_password=bool(APP_PASSWORD) and not session.get("ok"),
                           qualities=QUALITY_OPTIONS)


@app.post("/api/login")
def login():
    data = request.get_json(silent=True) or {}
    if APP_PASSWORD and data.get("password") == APP_PASSWORD:
        session["ok"] = True
        return jsonify(ok=True)
    return jsonify(error="Mã truy cập không đúng."), 401


@app.post("/api/info")
@login_required
def info():
    url = ((request.get_json(silent=True) or {}).get("url") or "").strip()
    if not is_allowed_url(url):
        return jsonify(error="Chỉ hỗ trợ đường dẫn YouTube hoặc Facebook."), 400
    try:
        with yt_dlp.YoutubeDL(base_ydl_opts()) as ydl:
            meta = ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        return jsonify(error=friendly_error(e)), 400

    if meta.get("_type") == "playlist":
        return jsonify(error="Đây là danh sách phát. Hãy dán link của từng video."), 400

    heights = sorted({f.get("height") for f in meta.get("formats") or []
                      if f.get("height") and f.get("vcodec") not in (None, "none")}, reverse=True)
    available = ["best"] + [q for q in ("1080", "720", "480", "360")
                            if not heights or any(h >= int(q) for h in heights)] + ["audio"]

    return jsonify(
        title=meta.get("title"),
        uploader=meta.get("uploader") or meta.get("channel"),
        duration=meta.get("duration"),
        thumbnail=meta.get("thumbnail"),
        extractor=meta.get("extractor_key"),
        max_height=heights[0] if heights else None,
        qualities=[{"value": q, "label": QUALITY_OPTIONS[q]} for q in available],
    )


@app.post("/api/download")
@login_required
def start_download():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    quality = data.get("quality") or "best"
    if not is_allowed_url(url):
        return jsonify(error="Chỉ hỗ trợ đường dẫn YouTube hoặc Facebook."), 400
    if quality not in QUALITY_OPTIONS:
        return jsonify(error="Chất lượng không hợp lệ."), 400
    duration = data.get("duration")
    if isinstance(duration, (int, float)) and duration > MAX_DURATION_SECONDS:
        return jsonify(error=f"Video dài quá giới hạn {MAX_DURATION_SECONDS // 60} phút."), 400

    job_id = uuid.uuid4().hex
    with jobs_lock:
        jobs[job_id] = {"status": "queued", "progress": 0, "created": time.time()}
    threading.Thread(target=run_download, args=(job_id, url, quality), daemon=True).start()
    return jsonify(job_id=job_id)


@app.get("/api/progress/<job_id>")
@login_required
def progress(job_id):
    with jobs_lock:
        j = jobs.get(job_id)
        if not j:
            return jsonify(error="Không tìm thấy tiến trình (có thể đã hết hạn)."), 404
        return jsonify({k: v for k, v in j.items() if k != "created"})


@app.get("/api/file/<job_id>")
@login_required
def get_file(job_id):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        abort(404)
    with jobs_lock:
        j = jobs.get(job_id)
        if not j or j.get("status") != "done":
            abort(404)
        filename = j["filename"]
    path = os.path.join(DOWNLOAD_DIR, job_id, filename)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=safe_filename(filename))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), debug=False, threaded=True)
