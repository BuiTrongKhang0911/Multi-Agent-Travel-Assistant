# Planning

Planning chuyển yêu cầu thành ràng buộc và dùng CP-SAT để xếp lịch. API và CLI có `--mongo` đọc POI từ MongoDB. Chế độ đọc tệp dùng bản sao trong `backend/data/`. Địa giới nằm trong `travel_agent/shared/administrative_boundaries/`.

Với MongoDB, tên mới được khai báo trong `named_places` bằng khóa `place_N`. Địa điểm do Orchestrator bàn giao giữ khóa `ref_N`. Địa giới của mốc thuộc khai báo của mốc. Phạm vi lịch nằm trong `filter.area`. Để chỉ ghé hai điểm cụ thể, dùng hai `visit` và một `only` với cả hai khóa trong `filter.names`, `match` là `any`. Nếu cho phép ghé thêm điểm khác, chỉ cần hai `visit`.

## Luồng một lượt

```
tin nhắn ─► spec/parser (LLM) ─► spec/model.decide ─► grounding ─► feasibility ─► candidates ─► solver (CP-SAT) ─► verify ─► present
              mẫu ràng buộc        hỏi lại hay lập     tên, nhãn mới,  xung đột sớm,    rút gọn ứng viên   một mô hình cho cả   kiểm lại độc  câu trả lời
              có kiểu              lịch, giả định      ngày, đoàn      lựa chọn nới     (code, không LLM)  chuyến                lập            từ dữ kiện
```

| Module | Việc |
|---|---|
| `spec/templates.py` | 16 mẫu ràng buộc có kiểu (`count`, `only`, `avoid`, `visit`, `timing`, `price_cap`, `budget`, `hotel_star`, `hotel_has`, `near`, `day_window`, `order`, `travel_limit`, `meal_slot`, `prefer`, `optimize`) và mẫu lối thoát `custom`. Khu vé (`khu_nuoc`, `khu_kho`) ghi qua `zones`, `forbid_zones` hoặc `filter.zones`. Tài liệu trong prompt sinh từ đây |
| `custom_dsl.py` | Lối thoát cho yêu cầu không vừa mẫu nào: biểu thức DSL (bộ thông dịch an toàn của `planning/dsl`), không đưa vào solver, chấm trên lịch đã giải. Trượt thì cấm đúng lịch đó và giải lại, tối đa `CUSTOM_RESOLVE_ROUNDS` lần |
| `spec/parser.py`, `spec/prompt.md` | LLM viết spec. Code kiểm tra schema, tag có trong taxonomy, `source_text` là trích nguyên văn, và chặn bỏ ràng buộc (`anti_drop`). Gọi lại tối đa 2 lần kèm danh sách lỗi |
| `spec/model.py` | Kiểm tra spec, chính sách hỏi lại (chỉ hỏi số ngày; hỏi số người khi có ngân sách), mặc định kèm giả định |
| `grounding.py` | Ngày và khung giờ, bữa cần xếp, đoàn người, tra tên địa điểm, tạo nhãn mới, đếm số POI hỗ trợ mỗi yêu cầu |
| [Nhãn dùng chung](../shared/labels/) | Gemini đánh giá từng lô POI cùng loại. Mức D cần bằng chứng và xác minh lần hai. MongoDB lưu kết quả cho cả Planning và Recommendation. |
| `feasibility.py` | Kiểm tra rẻ trước khi giải: tên không tìm thấy, thiếu POI cho quota, sức chứa nhịp đi, mâu thuẫn tránh/bắt buộc, cận dưới ngân sách. Trả xung đột kèm lựa chọn |
| `candidates.py` | Rút gọn ứng viên: lọc tĩnh (tránh, "chỉ", trần giá, sao, tiện ích, gần), gói vé hợp lệ cho cả đoàn theo ngày, quán phủ quanh điểm tham quan, tối đa 5 phương án khách sạn hoặc 8 khi nới điều kiện |
| `solver.py` | Một mô hình CP-SAT: chọn khách sạn, điểm và gói vé theo ngày, thứ tự (circuit), giờ và thời lượng, bữa ở quán hoặc trong khu, chi phí, mọi mẫu ràng buộc qua literal. Khi không khả thi: tìm tập xung đột nhỏ nhất (unsat core rồi lọc bỏ dần, mỗi bước kiểm bằng mô hình strict) rồi giải bản nới. `day_window`, `meal_slot`, `price_cap`, `hotel_star`, `hotel_has`, `near` khách sạn đều có thể nằm trong tập xung đột |
| `verify.py` | Chấm lại từng yêu cầu (đạt / chưa đạt / chưa kiểm chứng, kèm bằng chứng) và ràng buộc môi trường, đọc lại từ dữ liệu |
| `present.py` | Câu trả lời dựng từ dữ kiện: lịch, giá (ghi rõ giá ước tính), bảng kiểm tra, giả định, phần chưa hỗ trợ, phương án khác |
| `kb/travel.py`, `kb/build_matrix.py` | Thời gian đi lại: ma trận OSRM tính sẵn nếu có, nếu không thì đường chim bay × 1,35 theo tốc độ khung giờ |

## Hàm mục tiêu (thứ tự ưu tiên qua trọng số)

1. Ràng buộc cứng: luôn đạt (chế độ strict). Ở chế độ nới, mỗi ràng buộc bị vi phạm phạt 5.000.000.
2. Thiếu bữa: phạt 400.000 mỗi bữa.
3. Yêu cầu mềm không đạt: 200.000 × mức ưu tiên. Sở thích `prefer` cộng 8.000 × ưu tiên mỗi mục khớp.
4. Giá trị tham quan: chất lượng (0–100) × phút tham quan, phần vượt quá thời lượng trung bình chỉ tính 40%.
5. Trừ: 40 điểm mỗi phút di chuyển, phạt lặp loại điểm (3.000 cho lần thứ 2, thêm 6.000 cho mỗi lần sau).
6. Cộng chất lượng quán ăn và khách sạn. Khi người dùng muốn rẻ, trừ thêm theo tổng tiền.

Mọi trọng số nằm trong `config.py` và cần hiệu chỉnh sau khi chạy thử.

## Cài đặt và chạy

Chạy các lệnh từ thư mục `backend`. Planning đọc `GEMINI_API_KEY_PLANNING` từ môi trường hoặc `.env` của dự án.

```bash
python3 -m pip install -r requirements.txt
# một câu
python3 -m travel_agent.planning.pipeline --query "Thiết kế lịch 2 ngày 1 đêm ..." --out travel_agent/planning/results/demo
# hội thoại nhiều lượt
python3 -m travel_agent.planning.pipeline --session travel_agent/planning/results/s1 --message "..."
# test offline
python3 -m unittest discover -s travel_agent/planning/tests -t .
```

Mỗi lượt ghi: `spec.json`, `grounding.json`, `feasibility.json`, `candidates.json`, `output.json`, `check.json`, `response.md`, `summary.json`.

## Giới hạn đã biết

- Giờ trong `core` có tính giới hạn (giờ tới, giờ rời thành phố, giờ bắt đầu muộn hơn hoặc kết thúc sớm hơn khung mặc định) được chuyển thành yêu cầu `day_window` mã `core.<slot>` trước khi lập lịch (`spec.model.core_time_requirements`). Solver nới được chúng và nêu tên chúng khi xung đột. Session vẫn giữ spec gốc để lượt sau Gemini thấy đúng `core`.
- Một bữa chỉ là bắt buộc của ngày khi kết thúc trước giờ kết thúc ngày ít nhất `MEAL_RETURN_MARGIN` phút (để còn thời gian về). Nhãn tham quan có trong danh mục nhưng không POI nào mang D không được đưa cho parser; yêu cầu loại đó đi qua nhãn mới.
- Lượt strict hết giờ mà chưa có kết quả (`UNKNOWN`) được giải lại với `STRICT_RETRY_FACTOR` lần thời gian trước khi nới. Presolve tắt probing (probing từng chiếm gần hết thời gian ở mô hình lớn).
- Thời gian đi lại khi chưa có ma trận là ước tính theo đường chim bay. Nên chạy `kb/build_matrix.py` với máy chủ OSRM riêng.
- Solver dùng một giá trị thời gian cho mỗi chặng (khung giờ trung bình), chưa phụ thuộc giờ khởi hành.
- Yêu cầu `custom` chỉ được kiểm tra sau khi giải. Cắt đúng một lịch mỗi vòng là ràng buộc yếu, nên yêu cầu lặp lại thường xuyên nên được chuyển thành mẫu có kiểu.
- Quy tắc "không hoạt động liên tục quá `MAX_CONTINUOUS_ACTIVITY_MINUTES`" chưa được đưa vào mô hình.
- Tập xung đột không gồm ràng buộc đã lọc cứng ở bước ứng viên mà không giữ phương án vi phạm (ví dụ `avoid` loại POI khỏi pool). Mâu thuẫn trực tiếp `avoid`/`count` cùng nhãn được bắt ở `feasibility.py`.
