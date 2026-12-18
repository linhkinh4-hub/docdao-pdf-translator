# Điều Khoản Bản Quyền & Kích Hoạt — Doc Dao PDF Translator

Phần công cụ mở đầu trên GitHub Public đóng vai trò client tách/dựng bố cục PDF cục bộ và kết nối trực tiếp tới **Máy chủ Dịch thuật & Kiểm định QA Đọc Dạo (`https://docdao.pages.dev`)**. API key Gemini/OpenAI của khách hàng chỉ được truyền tạm qua HTTPS cho từng phiên xử lý và không bao giờ bị lưu trữ trên máy chủ.

## 1. Phân tách bản quyền
1. **Mã nguồn mở kế thừa (AGPL-3.0 & SIL OFL 1.1):**
   - Lõi dàn trang `pdf2zh/` (`v1.9.11`, ruleset `code4life-preservation-v1`), `scripts/translate_pdf.py`, `scripts/fetch_*.py` và `BabelDOC` tuân theo giấy phép **AGPL-3.0** ([LICENSE](LICENSE), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
   - Bộ font chữ trong `app/fonts/` (`Be Vietnam Pro`, `JetBrains Mono`) tuân theo **SIL OFL 1.1**.
2. **Tài sản bản quyền Đọc Dạo (Server-Side Translation & 198-Book QA Engine):**
   - Toàn bộ chuẩn biên dịch học thuật Đọc Dạo, bộ quy tắc lọc dịch máy/calque/cắt cụt từ kiểm toán `198` đầu sách, bước lập thuật ngữ và điều phối biên dịch đều chạy trực tiếp trên máy chủ Đọc Dạo; chỉ phục vụ phiên có License Key hợp lệ (`500.000 VNĐ`, tối đa `2` thiết bị/key).

## 2. Phí kích hoạt & Thanh toán MoMo Đọc Dạo
- **Phí sử dụng trọn gói:** **`500.000 VNĐ`** (`1` License Key `DDPF-XXXX-XXXX-XXXX`, dùng trên tối đa `2` máy tính).
- **MoMo / VietQR Đọc Dạo:** `0358495217` — **DANG THI THUY LINH**
- **Cách kích hoạt tự động ngay trên máy:**
  ```bash
  .venv/bin/docdao-pdf buy --wait
  ```
  *(Quét QR bên dưới hoặc nhập đúng nội dung chuyển khoản `DDxxxxxxxx` hiển thị trên màn hình; ngay khi Đọc Dạo bấm duyệt trên Telegram hoặc hệ thống nhận tiền tự động, License Key sẽ được lưu thẳng vào `.env`.)*

<img src="assets/momo-qr.jpg" alt="QR MoMo Đọc Dạo - 0358495217" width="240" />
