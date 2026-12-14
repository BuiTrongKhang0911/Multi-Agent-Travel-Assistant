# Orchestrator

## Luồng nhiều intent

Router đọc câu hỏi và ngữ cảnh của lượt hiện tại, rồi viết lại một yêu cầu cho
mỗi đầu ra người dùng muốn. Code đếm task theo ba agent và lưu `intent_counts`
trong `result.json`. Task nguồn luôn chạy trước task sử dụng kết quả của nó.
Với các task độc lập, thứ tự ưu tiên là Recommendation, Tour Guide, Planning.
Mỗi agent nhận `task.request` cùng dữ kiện từ các nguồn được chỉ định.

Planning dùng pipeline và snapshot của Planning, cùng cấu hình Gemini từ
`--env-file`. `--data` áp dụng cho Recommendation và Tour Guide. Nếu Planning
cần hỏi lại, câu hỏi làm rõ được chuyển đến Composer như một câu trả lời của task.
Chi tiết Planning lưu trong `tasks/<task_id>/`, gồm `response.md` và các file
phân tích hoặc xếp lịch thu được.

### Phụ thuộc giữa các tác vụ

Router ghi vị trí nguồn vào `source_tasks`. Code đổi vị trí thành ID trong
`depends_on`, từ chối vòng lặp và cấp mã `ref_1`, `ref_2`, … cho các dữ kiện nguồn.
Đầu ra cũ dùng `recommendation_sources` vẫn được đọc.

- Planning ghi mã tham chiếu vào spec bên cạnh các ràng buộc mới về ngày, bữa,
  giờ hay giá. Với `linked_sight_lock`, code của Planning khóa đúng tập điểm
  tham quan theo ID.
- Tour Guide chọn hồ sơ đã xác định từ Recommendation hoặc các sự kiện của lịch.
- Recommendation dùng `anchor_ref` để lấy mốc, `time_ref` để lấy khung giờ đã
  xếp và `exclude_refs` để bỏ một quán đã có khi người dùng yêu cầu quán khác.
  Code vẫn áp dụng các điều kiện giá, giờ và phạm vi tìm bổ sung.
- Khi nguồn thiếu kết quả tối thiểu hoặc mốc chưa xác định được, task ghi
  `skipped_dependency` và lý do. Planning chuyển sự kiện khi có lịch có
  cấu trúc, kèm trạng thái lịch. Agent nhận kiểm tra điều kiện phụ thuộc
  trên dữ kiện nguồn trước khi xử lý.

### Soạn câu trả lời cuối

Composer giữ nguyên các câu trả lời có liên kết và lịch đã kiểm tra. Với các
phần cần viết lại, runner kiểm tra có đúng một phần cho mỗi task. Nếu Composer
lỗi hoặc trả thiếu phần, runner ghép bản gốc và lưu `fallback_error_type` trong
`composer_input`. Câu trả lời cuối cũng cho biết task nào xử lý thất bại.

```sh
.venv/bin/python run_pipeline.py --provider gemini \
  --query 'Gợi ý 2 bảo tàng ở Quận 1, lập lịch đi TP.HCM một ngày và kể lịch sử Bưu điện Trung tâm Sài Gòn.' \
  --out /private/tmp/travel_multi_intent
```

## Chạy tiếp

`--resume` dùng lại kết quả hoàn tất trong `result.json`. Các câu lỗi hoặc dở dang được chạy lại, và runner lưu dữ liệu lần trước trong `attempts/`. Kết quả từng yêu cầu và trạng thái chung được lưu tại thư mục chỉ định bằng `--out`.
