---
summary: Auto-bootstrap, 500k MoMo license onboarding, API setup, and 1-command PDF translation rules when opened in Antigravity IDE.
---

# Doc Dao PDF Translator — Hướng Dẫn Tự Động Cho Antigravity

Dự án này chỉ làm **một việc duy nhất**: dịch sách/tài liệu PDF sang **file PDF Tiếng Việt thuần túy giữ nguyên 100% bố cục trang gốc** (công thức, code, bảng biểu, hình vẽ). **Không tạo web app, database hay audio.**

## Quy Trình Tự Động Ngay Khi Khách Mở Workspace / Nhắn Yêu Cầu Đầu Tiên

1. **Tự kiểm tra & Tự cài đặt (0 cần khách gõ lệnh):**
   - Kiểm tra `.venv/bin/docdao-pdf` (macOS/Linux) hoặc `.venv\Scripts\docdao-pdf.exe` (Windows).
   - Nếu chưa có → chủ động chạy `./setup.sh` (macOS/Linux) hoặc `powershell -ExecutionPolicy Bypass -File .\setup.ps1` (Windows).
   - Sau đó chạy `.venv/bin/docdao-pdf doctor` để kiểm tra bản quyền & API key.

2. **Tự hướng dẫn kích hoạt bản quyền Đọc Dạo (`500.000 VNĐ` qua MoMo) nếu chưa có `DOCDAO_LICENSE_KEY`:**
   - Nếu `doctor` báo `"license.configured": false`:
     - Hỏi khách xem **đã có mã License `DDPF-XXXX-XXXX-XXXX`** chưa:
       - Nếu đã có → chạy `.venv/bin/docdao-pdf activate "<KEY>"`.
       - Nếu chưa có → chạy `.venv/bin/docdao-pdf buy` để tạo mã đơn + nội dung CK (`DDxxxxxxxx`), hiển thị rõ **MoMo `0358495217` (`DANG THI THUY LINH`) · `500.000 VNĐ`** và đường dẫn ảnh QR `assets/momo-qr.jpg` cho khách quét. Khi khách bảo đã chuyển khoản → chạy xác nhận & chờ key tự động về `.env` (hoặc kích hoạt khi Đọc Dạo gửi Key).

3. **Tự hướng dẫn nạp Gemini / OpenAI API Key nếu `.env` còn trống:**
   - Giải thích rõ: API key của khách được lưu cục bộ trong `.env` và truyền tạm qua HTTPS lên máy chủ Đọc Dạo để chạy biên dịch + kiểm định QA (máy chủ không lưu trữ hay ghi log key).
   - Nếu `doctor` báo `"llm.configured": false`, hướng dẫn ngắn gọn lấy Gemini API Key (`https://aistudio.google.com/apikey`) hoặc OpenAI-compatible key, rồi chạy:
     `.venv/bin/docdao-pdf setup --provider <gemini|openai> --api-key "<KEY>" --live`
   - **Bảo mật:** Không bao giờ in lại nguyên văn API key hay `DOCDAO_LICENSE_KEY` của khách ra câu trả lời hay commit `.env`.

4. **Nhận nguồn PDF (File / Link nguồn mở / Tên sách công khai) & Dịch 1 lệnh:**
   - **File sẵn / đường dẫn cục bộ:** Dùng trực tiếp file khách thả vào `input/` hoặc đường dẫn khách gửi.
   - **Link tải `.pdf` công khai / nguồn mở** (arXiv, OpenStax, Project Gutenberg, tài liệu tác giả phát hành miễn phí): tải bằng `curl -fL "<url>" -o ./input/<slug>.pdf` và kiểm tra 5 byte đầu là `%PDF-`. Nếu gặp trang HTML, yêu cầu đăng nhập hoặc CAPTCHA → **dừng ngay**, nhờ khách tự tải file `.pdf` bỏ vào `input/`.
   - **Chỉ có tên sách:** Tìm bản **nguồn mở / public domain hợp pháp** (tuyệt đối không tải sách vi phạm bản quyền); báo lại nguồn & ấn bản cho khách xác nhận trước khi tải về `input/`.
   - **Chạy gọn để tiết kiệm quota Antigravity:** Chạy 1 lệnh `.venv/bin/docdao-pdf translate "<duong-dan.pdf>" --out ./output` (không đọc từng đoạn sách vào ngữ cảnh chat; máy khách chỉ tách/dựng PDF còn biên dịch + QA chạy trên máy chủ Đọc Dạo bằng API key trong `.env`).
   - Sách `> 120` trang tự động tách chương → dùng 1 glossary chung → dịch từng chương → ghép kèm bookmark `100%` trang. PDF scan ảnh cài thêm OCR qua `./setup.sh --with-ocr`.
   - Chỉ đọc `<ten-sach>-vi.audit.md` và gửi link clickable file PDF thành phẩm kèm tổng kết ngắn gọn cho khách.
