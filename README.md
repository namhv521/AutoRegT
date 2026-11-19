# AutoRegT — Công cụ Đăng ký Tài khoản TikTok Tự động Hàng loạt & Quản lý Chrome Profile / Excel

**AutoRegT** là ứng dụng Desktop (Tkinter + Playwright CDP) trên Windows giúp tự động hóa trọn vẹn quy trình tạo tài khoản TikTok bằng email trên trình duyệt **Google Chrome thật**, kết hợp **cô lập Profile riêng biệt**, **xoay vòng Proxy (HTTP/HTTPS/SOCKS5 có xác thực)**, **chạy tự động hàng loạt** và **theo dõi trạng thái Live / Die trực tiếp trên file Excel (`.xlsx`)**.

---

## Mục lục

1. [Tính năng nổi bật](#1-tính-năng-nổi-bật)
2. [Luồng hoạt động tự động](#2-luồng-hoạt-động-tự-động)
3. [Cấu trúc dự án](#3-cấu-trúc-dự-án)
4. [Yêu cầu hệ thống & Cài đặt](#4-yêu-cầu-hệ-thống--cài-đặt)
5. [Định dạng tệp dữ liệu đầu vào](#5-định-dạng-tệp-dữ-liệu-đầu-vào)
6. [Hướng dẫn sử dụng chi tiết](#6-hướng-dẫn-sử-dụng-chi-tiết)
7. [Bảng Excel theo dõi & Kiểm tra Live/Die](#7-bảng-excel-theo-dõi--kiểm-tra-livedie)
8. [Cơ chế xử lý CAPTCHA & Bảo mật](#8-cơ-chế-xử-lý-captcha--bảo-mật)
9. [Xử lý sự cố thường gặp](#9-xử-lý-sự-cố-thường-gặp)
10. [Kiểm thử tự động](#10-kiểm-thử-tự-động)

---

## 1. Tính năng nổi bật

* **Quy trình đăng ký TikTok khép kín từ A–Z**:
  * Mở trực tiếp trang đăng ký email TikTok (`https://www.tiktok.com/signup/phone-or-email/email`).
  * Tự ẩn thông báo cookie nếu che khuất nút bấm.
  * Chọn ngẫu nhiên ngày/tháng/năm sinh hợp lệ (Tháng `1–3`, Ngày `1–20`, Năm `1990–2005`).
  * Điền email (chuẩn hóa chữ thường) và mật khẩu từ `reg.txt` (tự nối hậu tố `@123` đáp ứng yêu cầu độ mạnh mật khẩu của TikTok).
  * Bấm **Send code**, nhận diện đồng hồ đếm ngược thông minh để chuyển ngay sang bước lấy mã mà không phải chờ hết 60 giây.
  * Tự mở tab tạm đọc thư Hotmail/Outlook OAuth qua **Server V2** (`https://socialautopro.com/tools/hotmail-oauth`), hỗ trợ thử lại (retry polling) và ưu tiên lọc đúng thư xác minh của TikTok để trích xuất mã OTP 6 số.
  * Đóng tab đọc mail, điền mã 6 số vào TikTok, bấm **Next**.
   * Khi đến màn hình đặt **Username** (`Create username`), chương trình tự tạo username theo mẫu `username` + 8 ký tự chữ/số ngẫu nhiên, điền vào ô và bấm **Sign up**.
   * Sau khi xác nhận đã vào TikTok, chương trình chờ 15 giây rồi lướt ngẫu nhiên 3–5 video; mỗi lần lướt chờ 10–18 giây.
  * Xác nhận phiên đăng nhập thực tế (cookie phiên / điều hướng trang chủ) và trích xuất chính xác `@username` vừa tạo.
* **Chạy tự động hàng loạt (Batch Mode)**:
  * Tự động lặp qua toàn bộ danh sách tài khoản trong `reg.txt`.
  * Sau khi hoàn tất mỗi tài khoản: **đóng sạch cửa sổ Chrome của profile vừa chạy** (giải phóng RAM và lưu toàn bộ cookie xuống ổ cứng, không đụng chạm tới cửa sổ Chrome cá nhân đang mở của bạn), cắt dòng vừa chạy khỏi `reg.txt`, nghỉ theo số giây cấu hình rồi tự mở Chrome profile mới + Proxy mới cho tài khoản tiếp theo.
* **Hỗ trợ Proxy đa định dạng & Local Auth Relay**:
  * Nhận đầy đủ các định dạng `ip:port`, `ip:port:user:pass`, `http://...`, `https://...`, `socks5://...`.
   * Hỗ trợ **ProxyXoay**: nhập key, mã tỉnh/thành (`0` là ngẫu nhiên) và whitelist IPv4 rồi bấm **Get proxy** để kiểm tra. Khi key được nhập, mỗi lần mở Chrome cho một tài khoản, ứng dụng gọi API ProxyXoay đúng một lần với `nhamang=random` để dùng proxy mới.
   * Excel lưu proxy kèm nhà mạng và vị trí, ví dụ: `http://42.117.243.215:10836 | FPT | HaNoi1`.
  * Với proxy có `username:password`, công cụ tự khởi chạy cổng trung chuyển cục bộ (`127.0.0.1`) để tự chèn xác thực — **loại bỏ hoàn toàn popup hỏi mật khẩu proxy của Chrome**.
  * Tự động bỏ qua proxy (`--proxy-bypass-list`) cho tên miền đọc mail `socialautopro.com` để tốc độ lấy mã OTP luôn nhanh và ổn định.
* **Quản lý bằng file Excel (`.xlsx`) & Kiểm tra Live/Die**:
  * Mọi tài khoản xử lý xong đều được ghi và định dạng màu tự động vào `data/accounts_tracker.xlsx`.
  * Tích hợp công cụ **Kiểm tra Live / Die** một dòng hoặc toàn bộ danh sách để theo dõi tài khoản còn **Ổn định (Live)** hay **Đã Die**.

---

## 2. Luồng hoạt động tự động

```mermaid
flowchart TD
    A["Đọc dòng đầu reg.txt + Xoay vòng proxy trong proxies.txt"] --> B["Tạo/Mở Chrome Profile độc lập + Local Proxy Relay (nếu có user/pass)"]
    B --> C["Chọn Ngày/Tháng/Năm sinh ngẫu nhiên + Điền Email & Mật khẩu (@123)"]
    C --> D["Bấm Send code & Kiểm tra đồng hồ đếm ngược (Tạm dừng nếu có CAPTCHA)"]
    D --> E["Mở tab tạm Server V2 đọc thư TikTok (Tự thử lại tối đa 3 lần) -> Lấy OTP 6 số"]
    E --> F["Đóng tab mail -> Điền OTP 6 số -> Bấm Next"]
    F --> G["Tạo username + 8 ký tự ngẫu nhiên, điền và bấm Sign up"]
    G --> H["Xác nhận đăng nhập, chờ 15s và lướt 3–5 video"]
    H --> I["Trích xuất @username, đóng Chrome profile + Xóa dòng đã chạy"]
    I --> J["Lưu registered.txt / failed.txt & Cập nhật bảng màu Excel (.xlsx)"]
    J --> K{"Còn tài khoản trong reg.txt?"}
    K -- "Còn" --> A
    K -- "Hết / Bấm Dừng" --> L["Hoàn tất đợt chạy & Thống kê kết quả"]
```

---

## 3. Cấu trúc dự án

```text
AutoRegT/
├── app.py                     # Giao diện chính Tkinter, điều phối chạy hàng loạt & kiểm tra Live/Die
├── birthday_automation.py     # Kết nối Chrome CDP, chọn ngày sinh, Send code, Username & xác nhận phiên
├── mail_automation.py         # Tự động đọc mail OAuth qua Server V2 & trích xuất mã OTP 6 số
├── profile_manager.py         # Quản lý kho tài khoản JSON, cô lập/xóa/đóng Chrome profile & xoay vòng reg.txt
├── proxy_relay.py             # Phân tích định dạng proxy, xoay vòng proxies.txt & Local HTTP/SOCKS5 Relay
├── excel_tracker.py           # Xuất bảng theo dõi Excel (.xlsx) tô màu & kiểm tra trạng thái kênh Live/Die
├── requirements.txt           # Danh sách thư viện Python cần thiết
├── start.bat                  # Script khởi chạy nhanh bằng nhấp đúp trên Windows
├── reg.example.txt            # Tệp mẫu định dạng đầu vào cho reg.txt
├── proxies.example.txt        # Tệp mẫu định dạng đầu vào cho proxies.txt
├── tests/                     # Bộ 67 bài kiểm thử đơn vị (unittest) cho toàn bộ các mô-đun
└── data/                      # (Tự tạo khi chạy - đã được .gitignore bảo vệ)
    ├── accounts.json          # Danh sách email & mã định danh profile Chrome
    ├── tracker_records.json   # Bộ đệm đồng bộ dữ liệu theo dõi tài khoản
    ├── accounts_tracker.xlsx  # Bảng Excel theo dõi tổng hợp trạng thái tài khoản (Live/Die)
    ├── registered.txt         # Nhật ký các tài khoản đăng ký thành công
    ├── failed.txt             # Lưu nguyên dòng gốc các tài khoản lỗi để tiện chạy lại
    └── profiles/              # Thư mục dữ liệu Chrome riêng biệt cho từng tài khoản (UUID)
```

---

## 4. Yêu cầu hệ thống & Cài đặt

### Yêu cầu
* Hệ điều hành: **Windows 10 / 11** (64-bit).
* Trình duyệt **Google Chrome** bản chính thức đã cài đặt trên máy (công cụ tự động dò tìm `chrome.exe`, không cần tải trình duyệt riêng của Playwright).
* **Python 3.10 trở lên** (khuyến nghị Python 3.11 / 3.12, có sẵn `tkinter`).

### Cài đặt
Mở **PowerShell** hoặc **Command Prompt** tại thư mục dự án:

```powershell
git clone https://github.com/namhv521/AutoRegT.git
cd AutoRegT
python -m pip install -r requirements.txt
```

### Khởi chạy
* **Cách 1**: Nhấp đúp vào tệp `start.bat`.
* **Cách 2**: Chạy qua dòng lệnh:
  ```powershell
  python app.py
  ```
* **Tùy chọn thư mục dữ liệu riêng** (ví dụ lưu profile sang ổ đĩa khác):
  ```powershell
  python app.py --data-dir "D:\TikTokProfiles"
  ```

---

## 5. Định dạng tệp dữ liệu đầu vào

### 5.1. Danh sách tài khoản `reg.txt`
Sao chép từ `reg.example.txt` sang `reg.txt` hoặc dán trực tiếp vào khung **Hàng đợi tài khoản đăng ký (reg.txt)** trên giao diện rồi bấm **Lưu vào reg.txt**:

```text
email@outlook.com|MatKhauGoc|refreshToken|client_id|cac_truong_phu
```

* **Trường 1 (`email@outlook.com`)**: Địa chỉ email dùng đăng ký TikTok (tự động chuyển về chữ thường).
* **Trường 2 (`MatKhauGoc`)**: Mật khẩu gốc; khi điền vào TikTok sẽ tự động nối thêm `@123` thành `MatKhauGoc@123`.
* **Các trường từ thứ 3 trở đi (`refreshToken|client_id|...`)**: Được giữ nguyên văn để gửi sang công cụ đọc mail OAuth **Server V2**.
* Mọi dòng đều được kiểm tra định dạng trước khi lưu; nếu có dòng sai định dạng, tệp cũ được giữ nguyên an toàn.

### 5.2. Danh sách Proxy `proxies.txt` (Tùy chọn)
Dán vào khung **Danh sách Proxy xoay vòng (proxies.txt)** rồi bấm **Lưu proxies.txt** (hoặc để trống nếu muốn kết nối mạng trực tiếp):

```text
103.10.20.30:8080
103.10.20.31:8080:username:password
http://username:password@103.10.20.32:8080
socks5://username:password@103.10.20.33:1080
socks5:103.10.20.34:1080:username:password
```

* Khi chạy hàng loạt, mỗi lần mở tài khoản mới công cụ sẽ lấy proxy ở dòng đầu tiên rồi tự động đẩy dòng đó xuống cuối tệp `proxies.txt` (giúp xoay vòng đều danh sách proxy mà không làm mất proxy của bạn).

---

## 6. Hướng dẫn sử dụng chi tiết

### Chế độ 1: Chạy tự động hàng loạt (Khuyến nghị)
1. Dán danh sách tài khoản vào khung **reg.txt** → bấm **Lưu vào reg.txt**.
2. Dán danh sách proxy vào khung **proxies.txt** → bấm **Lưu proxies.txt** (bỏ qua nếu không dùng proxy).
3. Kiểm tra các tùy chọn trên thanh điều khiển:
   * **Đóng Chrome cũ sau mỗi acc**: Mặc định bật — tự đóng Chrome của tài khoản vừa tạo xong trước khi sang tài khoản kế tiếp.
   * **Nghỉ giữa 2 acc (s)**: Thời gian chờ chuyển tiếp giữa 2 tài khoản (mặc định `3` giây).
   * **Chờ CAPTCHA (s)**: Thời gian tối đa tạm dừng chờ xử lý hộp thoại xác minh nếu xuất hiện (mặc định `120` giây).
4. Bấm **▶ Chạy tự động hàng loạt (reg.txt)**.
5. Nếu muốn tạm nghỉ giữa chừng, bấm **⏹ Dừng sau acc hiện tại** — công cụ sẽ hoàn tất nốt tài khoản đang chạy rồi dừng an toàn.

### Chế độ 2: Chạy lẻ 1 tài khoản hoặc Mở xem lại kênh đã tạo
* **▶ Chạy 1 acc đầu (Full)**: Thực hiện đầy đủ quy trình tự động cho duy nhất tài khoản đầu tiên trong `reg.txt` rồi dừng.
* **🌐 Mở xem kênh dòng chọn**: Chọn một tài khoản đã đăng ký trong bảng và bấm nút này để mở lại đúng Chrome profile (có sẵn cookie phiên đăng nhập) tại `https://www.tiktok.com`.

### Chế độ 3: Nhập lẻ danh sách chỉ chứa Email (Bán tự động)
* Nếu không dùng `reg.txt`, bạn có thể nhập danh sách chỉ gồm địa chỉ email vào thanh **Nhập lẻ email** (hoặc **Nhập tệp TXT**) → chọn dòng trong bảng → bấm **Mở Chrome / mở lại profile**. Công cụ sẽ mở profile riêng, chọn ngày sinh ngẫu nhiên và điền sẵn email để bạn tự thao tác phần còn lại.

---

## 7. Bảng Excel theo dõi & Kiểm tra Live/Die

* Bấm **📊 Mở file Excel (.xlsx)** trên giao diện để mở ngay tệp `data/accounts_tracker.xlsx`.
* Bảng tính `TaiKhoanTikTok` gồm 12 cột được cố định tiêu đề và bật sẵn bộ lọc (AutoFilter):
  1. `Thời gian tạo`
  2. `Email`
  3. `Mật khẩu TikTok`
  4. `Username` (`@id`)
  5. `Link kênh` (`https://www.tiktok.com/@id`)
  6. `Ngày sinh`
  7. `Proxy`
  8. `Profile ID`
  9. `Kết quả đăng ký` (`Thành công` / `Thất bại`)
  10. `Trạng thái sống/chết` (**Mới tạo (Live)** / **Ổn định (Live)** tô nền xanh; **Đã Die** / **Đăng ký lỗi** tô nền đỏ; **Chưa xác định** tô nền vàng)
  11. `Lần kiểm tra cuối`
  12. `Ghi chú`
* **Kiểm tra trạng thái tài khoản bất kỳ lúc nào**:
  * Bấm **🔍 Kiểm tra Live/Die (Tất cả)** để quét toàn bộ các tài khoản đã lưu, hoặc chọn 1 dòng và bấm **🔍 Kiểm tra Live/Die (Dòng chọn)**.
  * Trạng thái mới và số lượng người theo dõi (Followers) sẽ được cập nhật trực tiếp lên bảng giao diện và đồng bộ ngay vào `data/accounts_tracker.xlsx`.
* **Chống lỗi khóa tệp trên Windows**: Nếu bạn đang mở `accounts_tracker.xlsx` trong Microsoft Excel trong lúc công cụ đang chạy hàng loạt, dữ liệu vẫn được lưu an toàn vào `data/tracker_records.json` mà không gây dừng chương trình; lần xuất tiếp theo sau khi đóng Excel sẽ cập nhật đầy đủ toàn bộ các dòng.

---

## 8. Cơ chế xử lý CAPTCHA & Bảo mật

* **Giảm tần suất hỏi CAPTCHA**: Sử dụng trình duyệt Google Chrome thật kết nối qua cổng cục bộ kèm `--disable-blink-features=AutomationControlled` và tách biệt hoàn toàn thư mục `--user-data-dir` + Proxy theo từng tài khoản.
* **Tạm dừng thông minh (Pause & Resume)**: Khi phát hiện hộp thoại xác minh xuất hiện trên TikTok (ở bước `Send code`, `Next` hoặc `Username`), bộ đếm thời gian sẽ tự tạm dừng và phát âm báo nhẹ để bạn (hoặc tiện ích mở rộng trên trình duyệt) hoàn tất xác minh, sau đó tự động tiếp tục ngay khi hộp thoại đóng.
* **An toàn dữ liệu**:
  * Tệp `.gitignore` đã loại trừ `reg.txt`, `proxies.txt`, `*.xlsx` và toàn bộ thư mục `data/` để tránh vô tình đẩy mật khẩu, refresh token hay cookie lên Git.
  * Thông báo lỗi trên giao diện và nhật ký ngoại lệ được lọc để không bao giờ in lộ mật khẩu hoặc chuỗi token gốc.

---

## 9. Xử lý sự cố thường gặp

| Hiện tượng | Nguyên nhân & Cách khắc phục |
| :--- | :--- |
| Báo `Không kết nối được Chrome trong 30 giây` | Cửa sổ Chrome của profile đó đang mở sẵn ở chế độ thủ công không có cổng điều khiển. Hãy đóng cửa sổ Chrome của profile đó rồi bấm chạy lại. |
| Báo `TikTok giới hạn số lần thử (Too many attempts)` | Địa chỉ IP hiện tại đã gửi quá nhiều yêu cầu đăng ký liên tiếp. Hãy bổ sung danh sách Proxy sạch vào `proxies.txt` trước khi chạy tiếp. |
| Báo `Không lấy được thư xác minh TikTok từ Server V2` | Hộp thư Hotmail/Outlook hết hạn refresh token hoặc thư về quá trễ. Dòng gốc đã được giữ lại trong `data/failed.txt` để bạn kiểm tra lại token trên trang đọc mail. |
| Không xóa được profile | Chrome của profile đó vẫn còn tiến trình chạy ngầm. Đóng cửa sổ Chrome tương ứng rồi bấm **Xóa email + profile** lại. |

---

## 10. Kiểm thử tự động

Chạy toàn bộ 67 bài kiểm thử đơn vị (không mở trình duyệt thật, không ghi đè dữ liệu thật):

```powershell
python -m unittest discover -s tests -v
```
