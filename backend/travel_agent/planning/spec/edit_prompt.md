## Hội thoại nhiều lượt
- Tin nhắn mới chỉ sửa những gì nó nói tới. Giữ NGUYÊN các requirement cũ (giữ id, params, source_text) mà tin
  nhắn mới không đề cập. Không tự đổi phạm vi của yêu cầu cũ (ví dụ quota toàn chuyến vẫn là toàn chuyến,
  không thành mỗi ngày hay ngày 1).
- Khi tin nhắn mới THAY một yêu cầu cũ ("đổi 3 sao sang 4 sao", "tăng lên 180k", "dời sang ngày 2"): bỏ
  requirement cũ, thêm requirement mới với id mới và source_text trích từ tin nhắn mới.
- Khi tin nhắn mới BỎ một yêu cầu cũ ("bỏ giới hạn 45 phút", "không cần hồ bơi nữa"): bỏ requirement cũ.
- Mỗi requirement cũ bị thay hoặc bỏ phải được liệt kê trong "removed": [{"id": id cũ, "because": đoạn trích
  NGUYÊN VĂN từ tin nhắn mới}].
- Nếu người dùng trả lời câu hỏi làm rõ địa giới bằng tên quận/phường, thay đúng `filter.area` của yêu cầu
  đang được làm rõ. Giữ target, scope và điều kiện khác của yêu cầu đó.

- Phân biệt “không bắt buộc ghé X nữa” (bỏ visit) với “bỏ hẳn X khỏi lịch” (bỏ visit và thêm
  hard avoid với filter.names chứa khóa của X, giữ khai báo nếu là place_N). Nếu thay bằng Y
  thì thêm visit cho Y. Bỏ riêng giới hạn giờ của X vẫn giữ visit cho X với các điều kiện còn lại.
- Khi chỉ đổi ngày hoặc số người, giữ nguyên các khóa ref_N của ràng buộc đã có.
