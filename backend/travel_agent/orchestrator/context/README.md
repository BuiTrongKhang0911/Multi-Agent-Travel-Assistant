# Hội thoại nhiều lượt

Lượt đầu sử dụng Router và schema một lượt. Từ lượt sau, ContextManager dựng danh sách task từ các lượt thuộc cùng người dùng và cùng cuộc chat. Router nhận tối đa 4 tin nhắn gần nhất, bản tóm tắt 30 task gần nhất, chỉ mục tối đa 70 task cũ hơn và các câu hỏi còn mở. Mỗi task có mã dạng `t2_task_1`. Mã `ref_1` chỉ có nghĩa trong gói POI của từng task.

## Định tuyến

- `source_tasks` là số thứ tự của các nguồn trong lượt hiện tại.
- `history_sources` trỏ tới kết quả đã hoàn tất. Runner tải lại POI theo ID từ MongoDB rồi dùng cùng bước chọn POI bằng Gemini như luồng một lượt.
- `modify_task` trỏ tới phiên bản cần sửa. Planning dùng lại spec, ID đã xác định và danh sách điểm của lịch trước. Recommendation giữ những field ngoài `change_fields`. Khi chỉ thay bán kính, mốc cũ được giữ nguyên.
- `clarification_id` xác định câu hỏi đang chờ. Với nút chọn, ứng dụng gửi thêm `selected_place_id`. Backend kiểm tra ID thuộc danh sách ứng viên đó trước khi chạy. Với câu trả lời tự nhiên, Router có thể chọn thứ tự trong danh sách hoặc chuyển câu sửa tên cho agent.
- `accept_partial` cho phép chấp nhận kết quả chưa đủ số lượng khi có một yêu cầu thiếu kết quả. `cancel_clarifications` đóng các câu hỏi được chỉ định.

- Khi người dùng tạm hoãn hoặc hỏi việc khác, giữ câu hỏi mở. Router phải trích lời hủy vào `cancel_quote`, lời đồng ý lấy danh sách thiếu vào `accept_quote`. Chỉ chấp nhận danh sách cũ nếu không thay đổi tiêu chí tìm kiếm. Mốc của từng nhóm được giữ khi chấp nhận.
- Khi sửa lịch, Router chỉ thêm `history_sources` nếu có trích dẫn `new_reference_quote` yêu cầu lấy POI mới. Đổi ngày, số người hoặc giữ điểm cũ dùng lại ràng buộc đã có.
- `auto_resume` liệt kê các agent đang bị chặn trực tiếp bởi yêu cầu chưa giải quyết. Nếu thao tác đồng ý bị gắn vào agent phụ thuộc, hệ thống chỉ chuyển về Recommendation khi xác định được duy nhất một quan hệ phù hợp.

Khi giải quyết một task đang chờ, runner nối lại các task bị chặn theo quan hệ phụ thuộc. Với nhiều nguồn, phải có đủ kết quả từ các nhánh còn lại. Các task độc lập đã hoàn thành không cần chạy lại.

## Lưu trữ

Chat tạm theo vòng đời của TravelJobs. Chat đã lưu dùng khóa nội bộ `_memory` trong `chat_turns.payload` của PostgreSQL. Mỗi lượt ghi phần thay đổi, không sao chép toàn bộ lịch sử. API loại khóa này trước khi trả dữ liệu cho ứng dụng. Không cần migration mới. Chat cũ chỉ có thể khôi phục các trường còn trong payload, chẳng hạn lịch, tên và ID POI.

## Kiểm tra

Từ thư mục backend chạy `python -B -X utf8 -m unittest tests.test_context tests.test_conversations tests.test_travel tests.test_api`. Các test PostgreSQL dùng schema riêng. Khi kiểm tra bằng Gemini, đối chiếu ID và ràng buộc trong kết quả từng task, vì trạng thái hoàn thành của job vẫn có thể đi kèm một lịch nới điều kiện.
