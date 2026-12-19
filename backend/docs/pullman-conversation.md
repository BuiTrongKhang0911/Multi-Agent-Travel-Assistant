# Từ yêu cầu tìm khách sạn đến lịch hai ngày tại TP.HCM

Ghi nhận ngày 19/12/2026 trên phiên bản `94bc713`. Ba lượt đầu thuộc cùng cuộc hội thoại đã lưu. Các hướng sửa bên dưới chưa được triển khai.

## Lượt 1 — Recommendation bỏ sót điều kiện xa trung tâm

> Tuần sau tôi muốn đi du lịch ở thành phố hồ chí minh gợi ý cho tôi 1 chỗ ở cách xa khu vực trung tâm nhưng phải có nhiều chỗ vui chơi.

Router giữ yêu cầu. Recommendation trả Pullman Saigon Centre dù chính phần mô tả nói khách sạn gần khu trung tâm Phạm Ngũ Lão.

Kế hoạch tìm kiếm chỉ giới hạn theo TP.HCM, thiếu mốc trung tâm và khoảng cách tối thiểu. Với vế “nhiều chỗ vui chơi”, hệ thống tạo nhãn runtime `khu_vui_choi` cho nhóm lưu trú. MongoDB ghi nhận 361 khách sạn đã được đánh nhãn, gồm 46 D, 109 S và 206 U. Pullman nhận D. Nhãn này không cho biết có bao nhiêu điểm vui chơi, tên gì và cách khách sạn bao xa.

## Lượt 2 — Tour Guide thiếu căn cứ để so sánh di chuyển

> Ở địa điểm này thì tôi có những ưu điểm về việc di chuyển tới các địa điểm vui chơi nêu trên.

Lượt này có tham chiếu đến Pullman nhưng trạng thái là `skipped_dependency`. Ứng dụng báo thiếu dữ liệu về khoảng cách và thời gian di chuyển. Lượt đầu chưa cung cấp danh sách điểm vui chơi cụ thể để đối chiếu. Cần kiểm tra quyết định bàn giao để xác định chính xác vì sao task bị bỏ qua.

## Lượt 3 — Planning hiểu khách sạn là điểm tham quan

> Lên kế hoạch đi chơi trong 2 ngày với khách sạn bạn đã nêu trên.

Planning nhận đúng Pullman qua `ref_1`. Spec lưu trong phiên có ràng buộc bắt buộc `visit` với `params = {"name":"ref_1"}`. Khi thiếu `target`, grounding và solver mặc định dùng `sight`.

Đối chứng bằng cách chạy lại Spec đã lưu, giữ nguyên 722 POI đầu vào, hai người lớn, hai ngày từ thứ Bảy và không gọi Gemini.

| Biến thể | CP-SAT | Kết quả |
| --- | --- | --- |
| Giữ nguyên Spec | INFEASIBLE | Xung đột ở ràng buộc khách sạn |
| Chỉ thêm `"target":"hotel"` | FEASIBLE | Đạt 1/1 ràng buộc, Pullman một phòng một đêm, tổng chuyến đi 5.981.154đ |

Đối chứng xác nhận tác động của trường bị thiếu. Chưa có phản hồi Gemini thô để phân biệt lỗi sinh DSL với lỗi xử lý Spec. Lịch khả thi vẫn sử dụng khách sạn sai khu vực từ lượt đầu.

## Cuộc chat khác — Lời dẫn khiến người dùng tưởng đã đặt phòng

Người thử nghiệm báo Gemini viết lời dẫn với ý “tôi đã đặt lịch cho bạn trong khách sạn Pullman”. Chưa tìm thấy nguyên văn trong các câu trả lời đã lưu có chữ Pullman. Ứng dụng chỉ đề xuất lịch và chi phí, không thực hiện giao dịch đặt phòng.

Trong `travel_agent/planning/pipeline.py`, bước kiểm tra lịch chạy trước `write_narration`. Một lịch hợp lệ vẫn có thể đi kèm lời dẫn sai.

## Thứ tự xử lý đề xuất

1. **Ngăn xác nhận giao dịch sai.** So sánh phương án bỏ hẳn intro với thay Gemini bằng mẫu lấy từ lịch đã kiểm tra, ví dụ “Lịch trình đề xuất trong 2 ngày, dự kiến lưu trú tại Pullman Saigon Centre. Ứng dụng chưa thực hiện đặt phòng.” Kiểm tra cả phần giải thích nếu vẫn dùng Gemini. Thử lịch có khách sạn, lịch trong ngày và lịch bất khả thi. Không được khẳng định đã đặt phòng, mua vé hay thanh toán.
2. **Kiểm tra kiểu POI trước khi giải lịch.** Với `visit` tham chiếu trực tiếp đến nơi lưu trú, suy ra `hotel` từ `planning_role=lodging` khi thiếu trường. Nếu vai trò mâu thuẫn, yêu cầu sửa Spec trước khi gọi solver. Kiểm thử thêm điểm tham quan và bữa ăn.
3. **Mở rộng JSON của Recommendation theo hướng DSL.** Hỗ trợ khoảng cách tối thiểu tới mốc, bán kính và số POI lân cận theo loại. Hỏi lại khi chưa rõ “trung tâm”, “xa” hoặc “nhiều”, hoặc công khai giả định để người dùng điều chỉnh. Không âm thầm bỏ điều kiện. Chỉ tạo New Tag cho thuộc tính phù hợp của POI.
4. **Dùng chung truy vấn không gian với Tour Guide.** Lưu ID các điểm lân cận và khoảng cách theo từng khách sạn để lượt sau truy xuất. Phân biệt bán kính đường thẳng với quãng đường và thời gian theo tuyến. Giữ schema Tour Guide hiện tại trước khi cân nhắc DSL riêng.
5. **Chạy lại toàn bộ hội thoại.** Thử thêm trường hợp không có khách sạn thỏa điều kiện, mở lại chat đã lưu và đổi ngày. Đối chiếu ID khách sạn xuyên suốt các lượt, danh sách điểm vui chơi và nội dung hiển thị cuối cùng.
