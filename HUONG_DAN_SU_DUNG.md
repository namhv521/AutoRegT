# Hướng Dẫn Sử Dụng AutoregTik (MuMuPlayer + Proxy Tĩnh)

Ứng dụng hoạt động theo **Phương án 1 (Clone 1 máy ảo gốc sạch → Random thiết bị → Xoay proxy tĩnh → Đăng ký Chrome ẩn danh → Xóa máy ảo tạm)** và đã được tách thành **10 file hành động độc lập** trong thư mục `scripts/` (tự động nghỉ ngẫu nhiên **2–5 giây** sau mỗi file hành động).

---

## 1. Chuẩn bị ban đầu (chỉ làm 1 lần)

1. Mở **MuMuPlayer 12** và giữ **duy nhất 1 máy ảo gốc sạch** là **`#0 — Android Device — Android 12.0`**.
2. Đảm bảo trong máy ảo `#0` đã cài sẵn trình duyệt **Chrome / Chromium** (`com.android.chromium` hoặc `com.android.chrome`) và đang ở trạng thái **tắt** (không cần gắn proxy thủ công bằng `Fakeproxy.exe` hay `Proxifier`).
3. Không cần tạo sẵn 50 máy ảo — công cụ sẽ tự **clone từ `#0`**, chạy xong 1 tài khoản sẽ **xóa sạch máy ảo tạm** và luôn **giữ nguyên máy ảo gốc `#0`**.

---

## 2. Mở ứng dụng & Thiết lập trên giao diện

Chạy ứng dụng bằng lệnh:

```powershell
python app.py
```

### Bước A — Nhập danh sách tài khoản (`reg.txt`) (ô bên trái)
- Dán danh sách email cần đăng ký, mỗi dòng 1 tài khoản theo định dạng:
  ```text
  email@outlook.com|matkhau|refresh_token|client_id
  ```
- Bấm **Lưu vào reg.txt**.

### Bước B — Chọn chế độ Proxy (ô bên phải)
Ứng dụng hỗ trợ **2 chế độ Proxy** chuyển đổi bằng 2 nút tròn ở trên cùng ô bên phải:

1. **Chế độ 1 — `Proxy tĩnh (proxies.txt)`:**
   - Dán danh sách proxy tĩnh (HTTP / HTTPS / SOCKS5), mỗi dòng 1 proxy (`ip:port:user:pass` hoặc `ip:port`) rồi bấm **Lưu vào proxies.txt**.
   - Tool tự xoay vòng danh sách proxy này qua **Local Proxy Relay + `adb reverse`** và xác nhận IP thoát thật trước khi mở Chrome.

2. **Chế độ 2 — `Proxy xoay (Xoay.exe — FPT, 10 phút)`:**
   - Nhập **Key Xoay.exe**, kiểm tra đường dẫn `C:\Users\Lenovo\Downloads\ProxyXoay\ProxyXoay\Xoay.exe`.
   - Chọn **Mạng: `FPT`**, **Tỉnh: Bất kì (`0.Random`)**, **Sống: `600` giây (10 phút)** rồi bấm **💾 Lưu cấu hình Xoay** (có thể bấm **🔄 Test xoay 1 proxy** để thử key ngay).
   - Khi chạy hàng loạt: mỗi email sẽ tự mở `Xoay.exe`, đặt `Time Quay = 600s` (10 phút), tick `Chọn mạng = FPT`, chọn tỉnh bất kì (`0.Random`), lấy proxy mới rồi gắn vào máy ảo tạm; **ngay sau khi đăng ký xong 1 tài khoản và tắt/xóa xong MuMuPlayer**, vòng lặp sẽ tự vào `Xoay.exe` xoay sang 1 proxy FPT mới cho tài khoản tiếp theo.
   - Nếu key bị lỗi/hết hạn, tool sẽ dừng ngay và **giữ nguyên toàn bộ email chưa chạy trong `reg.txt`**.

### Bước C — Chọn đúng Máy ảo mẫu (Template VM)
- Ở mục **Môi trường chạy**: chọn **`MuMuPlayer có sẵn + Chrome`**.
- Ở mục **Máy ảo mẫu (Template VM — chọn #0)**:
  - **LUÔN CHỌN `#0 — Android Device — Android 12.0`** làm máy ảo mẫu!
  - Bấm **Lưu trình duyệt** để ứng dụng ghi nhớ lựa chọn này.
  - > **Lưu ý:** Nếu trong lúc đang chạy bạn bấm *Tải DS MuMu*, danh sách có thể tạm hiện thêm `#1 [Đang chạy]` và `Tất cả máy ảo MuMu (2 máy)`. Đó chỉ là **máy ảo tạm vừa được clone ra** để chạy tài khoản hiện tại — **không chọn `#1` và không chọn `Tất cả`**, cứ giữ nguyên lựa chọn là **`#0`**.

### Bước D — Chạy tự động
- **▶ CHẠY TỰ ĐỘNG HÀNG LOẠT (reg.txt)** (nút xanh lá): chạy lần lượt toàn bộ email trong `reg.txt`, xoay vòng toàn bộ proxy trong `proxies.txt`.
- **▶ Chạy 1 acc đầu (Full)** (nút xanh dương): chỉ chạy thử 1 tài khoản đầu tiên trong `reg.txt`.
- **⏹ Dừng sau acc hiện tại**: dừng an toàn sau khi hoàn tất (và xóa sạch máy ảo tạm của) tài khoản đang chạy.

---

## 3. Chạy nhanh qua dòng lệnh (CLI)

Bạn cũng có thể chạy trực tiếp pipeline tách bước trong `scripts/` bằng PowerShell:

```powershell
python -m scripts.pipeline --template 0 --reg reg.txt --proxies proxies.txt
```

Các tùy chọn thêm:
- `--fail-on-captcha`: tự động đánh dấu thất bại ngay khi TikTok hiện CAPTCHA (dùng khi chạy tự động không ngồi canh máy).
- `--otp-screen-timeout 60`: thời gian chờ màn hình OTP sau khi bấm Sign up (mặc định `120` giây).
- `--report-json data/report.json`: xuất thêm báo cáo kết quả chi tiết ra file JSON.

---

## 4. Kiến trúc thư mục `scripts/` (Mỗi file = 1 hành động)

Toàn bộ luồng đăng ký được tách thành **10 file độc lập** nằm trong `scripts/`. Sau khi **mỗi file hành động** chạy xong, `scripts/pipeline.py` sẽ tự động **nghỉ ngẫu nhiên 2–5 giây** rồi mới gọi file tiếp theo. Khi cần chỉnh sửa bước nào, bạn chỉ cần sửa đúng file đó mà không làm ảnh hưởng các bước khác:

| STT | File hành động | Nhiệm vụ chính |
|---|---|---|
| 01 | `scripts/01_clone_va_mo_mumu.py` | Clone máy ảo tạm từ Template `#0`, random hãng/model/IMEI/Android ID/MAC, khởi động Android. |
| 02 | `scripts/02_gan_proxy.py` | Đổi proxy tĩnh cho `LocalProxyRelay`, gắn vào máy ảo qua `adb reverse` + xác nhận IP thoát thật. |
| 03 | `scripts/03_mo_an_danh_chrome.py` | Mở Chrome chế độ **ẩn danh (Incognito)**, chờ **10 giây**, rồi nhập `https://www.tiktok.com/signup`. |
| 04 | `scripts/04_chon_ngay_sinh.py` | Random trước Tháng (`1–12`), Ngày (`1–28`), Năm (`1990–2005`), kéo từng cột (nghỉ 2–5s giữa các cột) và bấm `Next`. |
| 05 | `scripts/05_nhap_email.py` | Chuyển tab `Email`, nhập email từ `reg.txt`, tick ô tròn trắng (kiểm tra chuyển đỏ) và bấm `Next`. |
| 06 | `scripts/06_nhap_mat_khau.py` | Nhập mật khẩu theo quy tắc cũ (`mật_khẩu_gốc + @123`) và bấm `Sign up`. |
| 07 | `scripts/07_doc_ma_otp.py` | Chờ màn hình OTP, mở `socialautopro.com` (Server V2) **ẩn (headless) ngay trên máy tính**, kiểm tra thư khớp giờ máy **±10 phút**, lấy mã OTP 5–6 số (giữ nguyên 100% tab ẩn danh TikTok trên MuMu). |
| 08 | `scripts/08_nhap_ma_otp.py` | Nhập mã OTP vào ô xác minh TikTok và bấm nút đỏ xác nhận. |
| 09 | `scripts/09_tao_username.py` | Tạo Username `zusername` + 8 ký tự ngẫu nhiên **chữ thường & số (`0-9, a-z`, không viết hoa)**, nhập vào ô Username và bấm `Sign up`. |
| 10 | `scripts/10_don_dep_va_xoa_mumu.py` | Tắt hết tất cả app, xóa cache/cookie Chrome, tắt và **xóa sạch máy ảo tạm** (luôn giữ lại Template `#0`). |

File điều phối:
- `scripts/context.py`: Chứa dữ liệu truyền qua các bước (`ActionContext`) và hàm nghỉ ngẫu nhiên 2–5 giây (`wait_between_actions`).
- `scripts/pipeline.py`: Chạy lần lượt `01` → `10`, tự nghỉ 2–5s giữa mỗi file, cập nhật Excel, xóa dòng khỏi `reg.txt`, ghi `failed.txt` (không trùng) và luôn gọi bước `10` để xóa máy ảo tạm kể cả khi lỗi.

---

## 5. Xem kết quả sau khi chạy

Toàn bộ kết quả được lưu tự động trong thư mục `data/`:
- `data/accounts_tracker.xlsx`: File Excel theo dõi chi tiết từng bước (Email, Mật khẩu TikTok, Username, Ngày sinh, Proxy + IP thoát, Trạng thái, Bước lỗi, Có thể dùng lại hay không). Bấm nút **📊 Mở file Excel (.xlsx)** ngay trên giao diện để xem.
- `data/registered.txt`: Danh sách tài khoản đăng ký thành công.
- `data/failed.txt`: Danh sách các dòng bị lỗi (tự kiểm tra chống trùng dòng).
- `data/run.log`: Nhật ký chi tiết từng bước để kiểm tra nguyên nhân lỗi.

---

## 6. Một số lưu ý xử lý lỗi

- **Lỗi `Quá thời gian chờ màn hình nhập mã xác minh TikTok` (bước `07_doc_ma_otp`)**: Thường xảy ra khi TikTok bật CAPTCHA hoặc giới hạn IP proxy (chạy quá nhiều acc trên cùng 1 IP tĩnh trong thời gian ngắn). Hãy dùng thêm proxy tĩnh sạch (khuyến nghị tối đa 1–2 acc/IP/lượt hoặc giãn cách thời gian) hoặc để chạy chế độ canh tay không bật `--fail-on-captcha`.
- **Proxy báo không phản hồi**: Kiểm tra lại định dạng `ip:port:user:pass` trong `proxies.txt` và đảm bảo proxy còn hạn sử dụng.
- **Không thấy máy ảo `#0`**: Mở MuMuPlayer 12, tạo 1 máy ảo Android 12 sạch, cài Chrome, tắt máy ảo rồi bấm **🔄 Tải DS MuMu** trong app.
