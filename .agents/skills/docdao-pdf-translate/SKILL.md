---
name: docdao-pdf-translate
description: >-
  Use this skill whenever the customer asks to install, activate the 500k MoMo license,
  configure API keys, or translate a PDF into a layout-preserving Vietnamese PDF in this workspace.
---

# Doc Dao PDF Translate — Runbook Tự Động Hóa Cho Khách

## Bước 1 — Cài đặt & kiểm tra hệ thống
1. Kiểm tra nhanh:
   ```bash
   .venv/bin/docdao-pdf doctor
   ```
2. Nếu chưa có `.venv` hoặc thiếu gói:
   - macOS / Linux: `./setup.sh` (thêm `--with-ocr` nếu cần dịch PDF scan ảnh).
   - Windows: `powershell -ExecutionPolicy Bypass -File .\setup.ps1` (thêm `-WithOcr` nếu cần OCR).

## Bước 2 — Kích hoạt bản quyền Đọc Dạo (500.000 VNĐ · tối đa 2 máy)
- Nếu `"license.configured": false`:
  - Khách đã có Key → chạy `.venv/bin/docdao-pdf activate "<DDPF-XXXX-XXXX-XXXX>"`.
  - Khách chưa có Key → chạy `.venv/bin/docdao-pdf buy` để sinh mã thanh toán `DDxxxxxxxx`, đưa ảnh `assets/momo-qr.jpg` (`MoMo 0358495217 · DANG THI THUY LINH · 500.000đ`) cho khách quét. Khi khách báo đã chuyển → chạy bước xác nhận & chờ nhận key tự động (hoặc nạp Key khi nhận).

## Bước 3 — Cấu hình API Key dịch thuật (Gemini / OpenAI)
- Nếu `"llm.configured": false`:
  ```bash
  .venv/bin/docdao-pdf setup --provider gemini --api-key "<KEY>" --fetch-assets --live
  ```

## Bước 4 — Nhận nguồn PDF & Dịch trọn gói 1 lệnh
- **Nếu khách gửi link PDF nguồn mở trực tiếp:** tải về `input/` (`curl -fL "<url>" -o ./input/<slug>.pdf`), xác minh đúng file `%PDF-`. Nếu gặp login/CAPTCHA/tường thu phí → dừng, nhờ khách tự tải vào `input/`.
- **Nếu khách chỉ gửi tên sách:** chỉ tìm ấn bản **công khai / public domain / open-access hợp pháp** (arXiv, OpenStax, Gutenberg...), xác nhận ấn bản với khách rồi tải về `input/` (không tải nguồn vi phạm bản quyền).
- **Chạy 1 lệnh gọn (tiết kiệm quota Antigravity):** Không load toàn bộ văn bản sách vào chat; toàn bộ bước lập thuật ngữ, dịch và kiểm định QA chạy trên máy chủ Đọc Dạo (truyền tạm API key từ `.env` qua HTTPS):
```bash
.venv/bin/docdao-pdf translate "<path/to/book.pdf>" --out ./output
```
- Chọn trước vài trang thử: `--pages 1-10`
- Thêm bảng thuật ngữ riêng: `--glossary ./examples/sample_glossary.yaml`
- Xuất ảnh PNG kiểm tra bố cục: `--render-qa-pages`
- Sách dày `> 120` trang tự động tách chương, lập 1 bộ glossary chung và ghép lại kèm Mục lục (`--single-pass` nếu muốn tắt).
- Đọc mỗi `output/<ten-sach>-vi.audit.md` và trả link file PDF thành phẩm cho khách.
