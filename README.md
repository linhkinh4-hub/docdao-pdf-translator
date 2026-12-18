# 📚 Doc Dao PDF Translator (Antigravity Ready · File-Only)

Dịch sách và tài liệu PDF sang **file PDF Tiếng Việt thuần túy** — **giữ nguyên 100% bố cục trang, công thức toán/code, bảng biểu, hình ảnh gốc** (lõi `VI-Translate / pdf2zh 1.9.11`), vận hành bởi **Máy chủ Dịch thuật & Kiểm định QA Đọc Dạo** (toàn bộ bước phân tích thuật ngữ, prompt, gọi LLM và kiểm định `198` đầu sách chạy trực tiếp trên máy chủ bản quyền).

> Phạm vi: Chỉ xuất **file PDF Tiếng Việt** vào `output/` kèm báo cáo kiểm định (`.audit.md`). Không Web, không Audio.

---

## 1. Bắt Đầu Cực Nhanh Bằng Antigravity (Khuyên Dùng)

1. Mở **Antigravity**, dán thẳng link repo `https://github.com/linhkinh4-hub/docdao-pdf-translator` và nhắn:
   > **"Hãy tải (git clone) repo này về máy, cài đặt giúp tôi, hướng dẫn kích hoạt bản quyền 500k và nhập API key."**
2. Khi muốn dịch sách, thả file PDF vào `input/` — hoặc gửi cho Antigravity **link tải `.pdf` nguồn mở trực tiếp** / **tên sách công khai (public domain, open-access)** — rồi nhắn:
   > **"Dịch giúp tôi cuốn `<tên/link/file>` sang PDF Tiếng Việt trong `output/`"**
3. **Antigravity sẽ tự động:**
   - Tải repo (nếu bạn chưa clone) và cài môi trường `.venv` + model bố cục (`./setup.sh` / `.\setup.ps1`).
   - Tạo mã đơn **MoMo `500.000 VNĐ`** (`0358495217` · `DANG THI THUY LINH`) & chờ nhận **License Key (`DDPF-...`)** tự động lưu vào `.env`.
   - Hướng dẫn bạn nạp API Key dịch thuật (Gemini hoặc OpenAI-compatible) vào `.env`; khóa này chỉ được truyền tạm qua HTTPS tới máy chủ Đọc Dạo cho từng lô dịch và **không bao giờ bị lưu lại**.
   - Tải nguồn mở hợp lệ (hoặc dùng file sẵn trong `input/`) và chạy trọn gói 1 lệnh (tự tách/ghép sách dày `> 120` trang, tự kiểm định QA).

> 💡 **Mẹo tiết kiệm quota Antigravity:** Việc dịch nội dung từng trang sách dùng **API Key riêng trong `.env`** (không tốn token dịch trên Antigravity). Nếu bạn tự mở Terminal gõ thẳng `.venv/bin/docdao-pdf translate ...`, mức tiêu tốn quota Antigravity là **0**.

---

## 2. Kích Hoạt Bản Quyền 500.000đ & Chạy Nhanh Bằng Lệnh

Yêu cầu Python `3.11` hoặc `3.12` (hoặc cài sẵn `uv`):

```bash
# Bước 1: Cài đặt môi trường 1 lệnh (Windows dùng: .\setup.ps1)
./setup.sh                  # Thêm --with-ocr nếu cần dịch PDF scan ảnh

# Bước 2: Thanh toán 500k MoMo & nhận Key tự động vào .env (hoặc dùng `activate <KEY>`)
.venv/bin/docdao-pdf buy --confirm --wait
# Nếu đã có Key từ Đọc Dạo: .venv/bin/docdao-pdf activate DDPF-XXXX-XXXX-XXXX

# Bước 3: Nhập API Key Gemini/OpenAI của bạn & kiểm tra sẵn sàng
.venv/bin/docdao-pdf setup --provider gemini --api-key "YOUR_GEMINI_KEY" --live

# Bước 4: Dịch trọn gói 1 cuốn PDF (mỏng hay dày đều 1 lệnh)
.venv/bin/docdao-pdf translate ./input/sach.pdf --out ./output
```

---

## 3. Thanh Toán MoMo Đọc Dạo (500.000 VNĐ / Key · Tối đa 2 Thiết Bị)

- **Số MoMo / VietQR:** `0358495217` (`DANG THI THUY LINH` — Đọc Dạo)
- **Số tiền:** **`500.000 VNĐ`**
- Khuyên dùng lệnh `.venv/bin/docdao-pdf buy --wait` để hệ thống sinh đúng mã đơn `DDxxxxxxxx` và tự động mở khóa Key ngay sau khi chuyển khoản.

<img src="assets/momo-qr.jpg" alt="QR MoMo Đọc Dạo - 0358495217" width="240" />

---

## 4. Giấy Phép & Ghi Công
- Bản quyền bộ chuẩn biên dịch, QA pack và dịch vụ cấp phép thuộc về **Đọc Dạo** ([COMMERCIAL_LICENSE.md](COMMERCIAL_LICENSE.md)).
- Lõi xử lý bố cục `pdf2zh/` kế thừa từ **VI-Translate / PDFMathTranslate (v1.9.11)** và **BabelDOC (v0.2.33)** theo giấy phép **AGPL-3.0** ([LICENSE](LICENSE), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). Font chữ (`Be Vietnam Pro`, `JetBrains Mono`) theo **SIL OFL 1.1**.
