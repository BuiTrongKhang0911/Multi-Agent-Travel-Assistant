# Composer

CLI gọi `compose_answers()` với câu hỏi và câu trả lời cuối của từng agent. Model
trả `answer_task_ids` theo thứ tự xuất hiện, kèm `intro` và `transitions` nếu cần.
Runner chèn nguyên văn `result.answer` theo từng ID. Chỉ Tour Guide đủ điều kiện
trùng nội dung với Recommendation mới có thể vắng khỏi danh sách.

## Hàm `compose()` dùng cho schema kết quả cũ

Model chỉ viết mô tả ngữ nghĩa và ghi chú giới hạn; code ghép câu trả lời cuối.
Prompt nằm trong `semantic_prompt.txt`, được nối với chính sách suy luận tiện ích
chung ở `recommendation/evidence_policy.py`.

Output model:

```json
{
  "sections": [
    {
      "task_id": "task_1",
      "items": [{"poi_id": "selected_id", "description": "Mô tả có căn cứ."}],
      "note": ""
    }
  ]
}
```

Mỗi task có đúng một section. Model chỉ dùng ID đã được chọn, giữ thứ tự và có
thể bỏ một POI không đáp ứng yêu cầu khi kiểm tra lại. Không thêm POI để bù số lượng.
`note` giải thích danh sách thiếu hoặc nhu cầu chưa đáp ứng bằng ngôn ngữ của khách.

`presentation.py` lấy trực tiếp tên, địa chỉ, giá và điều kiện áp dụng, lịch mở cửa,
rating theo từng nguồn, điện thoại và `official_website` từ hồ sơ POI gốc. Trường
thiếu được bỏ qua. Giờ qua nửa đêm ghi rõ ngày kế tiếp. Model không viết lại những
dòng thông tin này.

Cuối toàn bộ câu trả lời có tối đa ba link tham khảo, bỏ trùng, ưu tiên Google Maps.
Link chỉ lấy từ rating source URL, web và official_website đã lưu, không sinh URL
tìm kiếm hoặc suy đoán địa chỉ website. Website chính thức còn hiện ở từng POI.

Audit mỗi câu do runner lưu:

- `composer_input.json`: hồ sơ được gửi cho model, không có tọa độ hoặc URL.
- `composer_raw_output.json`: các section model thực sự trả.
- `composer_output.json`: câu trả lời cuối đã ghép bằng code.
- `answer.md`: bản Markdown để đọc.

Chạy kiểm tra cục bộ từ thư mục `backend`.

```powershell
python -X utf8 -m unittest travel_agent.composer.test_direct_answer -q
```
