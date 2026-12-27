# Cut & Merge MP3

Phần mềm cắt và ghép nối tiếp file MP3 bằng Python với giao diện đồ họa hiện đại, dễ sử dụng.

## Tính năng

- **Kéo thả file (Drag & Drop)**:
  - Hỗ trợ kéo thả trực tiếp file MP3 từ Windows Explorer vào cả tab **Cắt** (tải 1 file) và tab **Ghép** (thêm một hoặc nhiều file cùng lúc).
- **Cắt file MP3 (`✂️ Cắt file MP3`)**:
  - Hiển thị đầy đủ thông tin file (thời lượng, bitrate, sample rate, kênh âm thanh, dung lượng).
  - Nghe thử trực tiếp ngay trong ứng dụng (Phát / Tạm dừng / Dừng / Tua) và lấy nhanh mốc **Bắt đầu** / **Kết thúc**.
  - Hỗ trợ nhập mốc thời gian dạng `HH:MM:SS.mmm`, `MM:SS` hoặc số giây.
  - Hai chế độ cắt: **Chính xác (Re-encode)** hoặc **Nhanh (Stream copy)**.
  - Tùy chỉnh bitrate (`128k` – `320k`), hiệu ứng **Fade in / Fade out**.
- **Ghép nối tiếp file MP3 (`🔗 Ghép file MP3`)**:
  - Chọn nhiều file cùng lúc, sắp xếp thứ tự linh hoạt (**Lên / Xuống**), xóa từng file hoặc xóa tất cả.
  - Hiển thị tổng số file và tổng thời lượng.
  - Hỗ trợ ghép **Tương thích cao (Re-encode)** cho cả các file khác bitrate/sample rate/mono-stereo, hoặc **Nhanh (Stream copy)**.
  - Tùy chỉnh khoảng nghỉ im lặng giữa các file và chuẩn hóa âm lượng (`loudnorm`).
- **Tách & Chèn (`🧩 Tách & Chèn`)**:
  - Nghe thử file MP3 gốc, chọn mốc thời gian và nhấn **Tách** để chia đôi (hỗ trợ tách nhiều lần tại nhiều mốc).
  - Chèn thêm file MP3 khác vào giữa vị trí tách, hoặc chèn **thời gian chờ (im lặng)** theo số giây tùy chỉnh.
  - Hỗ trợ kéo thả file MP3 trực tiếp, sắp xếp lại thứ tự các đoạn (**Lên / Xuống**), xóa đoạn hoặc khôi phục về file gốc.
  - Xuất ra một file MP3 hoàn chỉnh (hỗ trợ chuẩn hóa âm lượng và chọn bitrate).
- **Cài đặt đường dẫn mặc định (`⚙ Cài đặt`)**:
  - Lưu riêng thư mục mặc định khi **thêm/mở file** và thư mục mặc định khi **lưu file** (có thể giống hoặc khác nhau).
  - Tự động áp dụng cho cả 3 tab **Cắt**, **Ghép**, **Tách & Chèn** và ghi nhớ cho các lần mở sau.
- **Đóng gói file `.exe`**: chạy trực tiếp trên Windows không cần cài Python hay ffmpeg riêng.

## Cài đặt & chạy từ mã nguồn

```bash
pip install -r requirements.txt
python main.py
```

## Đóng gói file `.exe` (Windows)

```bash
pip install pyinstaller
python build_exe.py
```

File thực thi sẽ được tạo tại `dist/CutAndMergeMP3.exe`.

## Bảo mật

File `.gitignore` đã loại trừ toàn bộ thông tin nhạy cảm (`.env`, khóa bảo mật, token, file cấu hình cá nhân, log), file âm thanh tạm và artifact build.
