# Recommendation theo nhãn POI

Luồng Recommendation gồm Planner, bộ truy xuất lọc và xếp POI theo rating,
rồi Recommendation viết phần giới thiệu. Với `--direct-recommendation`, câu hỏi vào
thẳng Planner. Planner tạo một mục `searches` cho mỗi danh sách người dùng yêu cầu.

## Đầu ra của Planner

`LabelSearchPlan` chứa mảng `searches`. Mỗi mục là một danh sách có số lượng và
bộ lọc riêng. Ví dụ tìm quán cà phê có giá món đại diện tối đa 100.000 đồng:

```json
{
  "searches": [
    {
      "target": "meal",
      "requested_count": 3,
      "count_explicit": true,
      "filter": {
        "tags": ["quan_ca_phe"],
        "exclude_tags": [],
        "new_tags": [],
        "match": "all"
      },
      "location": null,
      "time": null,
      "cost": {
        "exact_amount": null,
        "min_amount": null,
        "max_amount": 100000,
        "currency_code": "VND"
      }
    }
  ]
}
```

- `target` nhận `meal`, `hotel`, hoặc `sight`. `requested_count` mặc định là 5.
  `count_explicit` cho biết người dùng có yêu cầu số POI cho danh sách đó hay không.
- `filter.tags` chứa nhãn yêu cầu. `match` là `all` hoặc `any`. Một nhãn xác nhận
  `D` trong `exclude_tags` làm loại POI hoặc hạng phòng tương ứng. `new_tags`
  khai báo `key`, `vi` và `definition`, rồi key được tham chiếu từ một trong hai danh sách.
- `hotel_star` nhận `min` và `max`, còn `room_capacity_min` là sức chứa người lớn
  tối thiểu của một phòng. Cả hai áp dụng cho `hotel`.
- `location` sử dụng địa giới, GPS hoặc mốc POI. `time` kiểm tra giờ mở cửa
  theo dữ liệu và ngày tham chiếu của ứng dụng.

Recommendation và Planning đọc cùng bộ polygon trong
`travel_agent/shared/administrative_boundaries/hcm_administrative_boundaries.jsonl`. Bộ tra nhận tên chuẩn và alias
như `Quận Một`, `Quận Nhất`, `Q. Tân Bình` và `P. Bến Thành`. Tọa độ POI được so
với polygon đã xác định. Nếu tên khu vực chưa xác định được, BM25 xếp các tên
gợi ý để người dùng làm rõ. Khung sáng, trưa, chiều và tối vẫn do `check_time` áp dụng.

## Gán nhãn và lọc giá

API và CLI có `--mongo` đọc POI từ MongoDB. Chế độ đọc tệp ghép nhãn gốc từ
`tags.mongo.jsonl` với hồ sơ trong `pois.mongo.jsonl`. Recommendation và Planning
dùng chung [bộ gán nhãn](../shared/labels/). Nhãn mới được đánh giá trên toàn bộ
POI cùng loại trước khi lọc khu vực, thời gian và giá. MongoDB lưu định nghĩa
trong `labels` và kết quả trong `tags`. Bộ lọc chỉ chấp nhận quan hệ `D`.

| `target` | Giá dùng để lọc |
| --- | --- |
| `meal` | Trung vị giá các mục `food_item` có giá VND hợp lệ. Mục ghi khoảng giá dùng điểm giữa. |
| `hotel` | Một hạng phòng phải thỏa cùng lúc giá, sức chứa và nhãn cấp phòng. |
| `sight` | Giá vé người lớn áp dụng vào ngày xét. Khi gợi ý công viên nước, code kiểm trường `covers` của gói vé. |

Code giữ các mức vé người lớn và hạng phòng đạt trong `eligible_ticket_options`
và `eligible_rooms`.
Bộ truy xuất chuyển thẳng tối đa `requested_count` POI có điểm rating cao nhất
của mỗi danh sách để viết mô tả, mặc định là 5. Code hiển thị đủ các phương án
đạt và chỉ báo số lượng thiếu khi `count_explicit` là `true`. `search_results`
lưu từng danh sách cùng số POI qua bộ lọc trước khi lấy top. `matched_price`
là giá tham chiếu của phương án đạt có giá thấp nhất.

## Chạy từ CLI

Chạy lệnh sau từ thư mục `backend`.

```powershell
python -X utf8 run_pipeline.py --query 'Gợi ý 2 bảo tàng ở Quận 1, vé tối đa 100.000 đồng' --out results/recommendation
```

Planner theo nhãn nằm trong `planner/label_planner.py`. Điểm vào của luồng là `recommendation.label_search.recommend_by_labels`.
