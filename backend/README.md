# Backend Dạo Sài Gòn

Backend chạy FastAPI và các agent trong cùng một tiến trình. [app/api](app/api/) nhận yêu cầu, [app/services](app/services/) điều phối nghiệp vụ và [app/repositories](app/repositories/) truy cập dữ liệu.

| Thành phần | Vai trò |
| --- | --- |
| [Orchestrator](travel_agent/orchestrator/) | Quản lý ngữ cảnh, chia task và bàn giao địa điểm cho các task phụ thuộc |
| [Recommendation](travel_agent/recommendation/) | Lọc địa điểm theo điều kiện và xếp hạng kết quả |
| [Tour Guide](travel_agent/place_lookup/) | Xác định địa điểm và thuyết minh |
| [Planning](travel_agent/planning/) | Chuyển yêu cầu thành ràng buộc, xếp lịch bằng CP-SAT và kiểm tra lịch |
| [Composer](travel_agent/composer/) | Ghép câu trả lời và xử lý nội dung trùng |
| [Shared](travel_agent/shared/) | Dùng chung nhãn, địa giới và bộ định danh POI |

## Cài đặt lần đầu

Dùng Python 3.12, Docker Compose và PowerShell. Bắt đầu tại thư mục gốc của repo. Nếu chưa có `.env`, tạo từ mẫu.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Điền `POSTGRES_PASSWORD`, `TYPESENSE_API_KEY` và các khóa Gemini trong `.env`. Orchestrator và Composer dùng chung một khóa. Có thể cấu hình thêm năm khóa cho tác vụ gán nhãn. Giữ `.env` trên máy cá nhân.

```powershell
docker compose --env-file .env -f backend/compose.yaml up -d --wait
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Các lệnh tiếp theo chạy trong `backend/`. Nếu MongoDB đã có dữ liệu, bỏ qua hai lệnh `import_pois.py`. Khi cài mới, kiểm tra bản sao rồi nhập vào database trống. Sau đó tạo chỉ mục địa lý và đồng bộ Typesense.

```powershell
.\.venv\Scripts\python.exe scripts/import_pois.py --prepare-only
.\.venv\Scripts\python.exe scripts/import_pois.py
.\.venv\Scripts\python.exe scripts/setup_poi_search.py
```

## Chạy API

```powershell
docker compose --env-file ../.env -f compose.yaml up -d --wait
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Dùng một worker vì hàng đợi chat và bộ nhớ đệm tính tuyến nằm trong tiến trình. Mở [health](http://127.0.0.1:8765/health) để kiểm tra API hoặc [Swagger UI](http://127.0.0.1:8765/docs) để xem các endpoint. Điểm kiểm tra health chỉ xác nhận API phản hồi.

## Dữ liệu và bảo trì

| Dịch vụ | Cổng local | Dữ liệu |
| --- | --- | --- |
| PostgreSQL | 5433 | Tài khoản, phiên đăng nhập, lịch và hội thoại. [Alembic](migrations/) quản lý schema. |
| MongoDB | 27017 | Database `travel_assistant` chứa hồ sơ địa điểm, định nghĩa nhãn và kết quả gán nhãn. |
| Typesense | 8108 | Chỉ mục tên, bí danh, địa chỉ, khu vực và từ khóa. MongoDB cung cấp hồ sơ theo ID. |

### Sao lưu và khôi phục

Dừng các tác vụ ghi trước khi xuất vì script đọc lần lượt ba collection. Để ghi vào thư mục khác, thêm `--out <thư-mục>`.

```powershell
.\.venv\Scripts\python.exe scripts/export_mongo.py
```

Mỗi dòng trong [data](data/) là một document MongoDB Extended JSON. Khi khôi phục, dùng cả ba tệp cùng phiên bản theo hướng dẫn cài đặt lần đầu. Dữ liệu PostgreSQL cần được sao lưu riêng.

- `pois.mongo.jsonl` lưu hồ sơ POI, tọa độ, giá và phòng. Giữ nguyên `_id` của POI và `room_id` khi cập nhật phòng.
- `labels.mongo.jsonl` lưu nhãn gốc và runtime. Trường `members` giúp planner hiểu nhóm món. Bộ lọc dùng nhãn gắn trực tiếp nên khi đổi thực đơn cần rà cả nhãn món và nhãn nhóm.
- `tags.mongo.jsonl` lưu quan hệ nhãn với POI, phòng và món ăn. Khi có nhãn mới, hai agent dùng chung kết quả gán trên toàn bộ POI cùng loại.

### Cập nhật chỉ mục

Chạy lại `scripts/setup_poi_search.py` khi thêm, sửa, xóa POI hoặc đổi dữ liệu địa giới. Script kiểm tra số bản ghi trước khi chuyển alias `travel_poi_names`. Khởi động lại API sau khi sửa nhãn gốc hoặc địa giới để nạp lại bộ nhớ đệm.

## Kiểm thử

Bật PostgreSQL trước khi chạy. Test tài khoản và hội thoại áp dụng migration trên schema tạm và tự dọn sau mỗi ca.

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s . -t .
```
