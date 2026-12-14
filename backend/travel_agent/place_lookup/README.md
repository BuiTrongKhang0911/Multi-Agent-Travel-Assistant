# Tìm địa điểm theo tên và thuyết minh

Tour Guide dùng luồng `fix3` với danh mục POI dành riêng cho thuyết minh.

## Tour Guide

Orchestrator chuyển câu hỏi về một địa điểm sang `tour_guide`. Agent tách tên
và chi tiết nhận diện như chi nhánh, đường hoặc quận. Tên được giữ nguyên như
người dùng gõ, kể cả lỗi chính tả; tỉnh, thành phố hoặc nước khác TP.HCM viết sau
tên được đưa vào `location_hint`. Nếu agent cắt một tên thành nhiều phần, code
ghép lại khi phần ghép trùng đúng một tên hoặc alias trong dữ liệu. Danh mục tra cứu
Tour Guide loại các POI thuộc `convenience_store` và `convenience_food_store`.
Retriever lấy 10 ứng viên đầu và bổ sung ứng viên ngoài top 10 khi tên hoặc alias
có đủ bằng chứng khớp tên. Agent định danh nhận danh sách này để chọn các ID phù hợp.

- **Một POI**. Agent thuyết minh đọc hồ sơ của địa điểm đã xác định để trả lời
  chủ đề người dùng hỏi. Nếu thiếu dữ kiện, câu trả lời nêu rõ phần còn thiếu.
- **Nhiều POI**. Hỏi người dùng muốn địa điểm nào và liệt kê đầy đủ các lựa chọn
  phù hợp, kèm tên và địa chỉ trong dữ liệu. Người dùng có thể hỏi lại kèm địa chỉ
  của lựa chọn.
- **Không có POI**. Báo “Cơ sở dữ liệu của tôi chưa có thông tin về …”. Tên khớp
  nhưng địa chỉ hoặc thành phố người dùng nêu mâu thuẫn cũng tính là không có.

Sau agent định danh, code (`location_conflict` trong `retriever.py`) bỏ các ID có
địa chỉ và tên không chứa tên đường/khu vực trong `location_hint`, hoặc khác số nhà
trên cùng con đường. Code bỏ qua số nhà đứng riêng, từ chỉ loại địa chỉ (đường,
phường, quận…), tên thành phố (Sài Gòn, TP.HCM) và gợi ý tương đối (gần, cạnh…).
Trace ghi `place_lookup.location_filtered` khi có ID bị bỏ.

Trước bước lọc đó, code kiểm tra tên (`check_names` trong `resolver.py`, chỉ bật cho
Tour Guide). Khi agent định danh trả `[]` nhưng có ứng viên chứa mọi từ của tên được
hỏi (cờ `covers` do `rank_names` tính), code trả các ứng viên đó: nhiều ứng viên thì
hỏi lại người dùng, một ứng viên chỉ khi tên của nó không có thêm từ riêng nào (cờ
`mutual`). Một từ gõ sai được tính là có khi dài từ 4 chữ, cùng chữ đầu và lệch tối đa
một chữ; từ riêng phải nằm ở phần tên chuỗi, không phải phần đường của "Brand - Đường".
Code không đổi lựa chọn khác `[]` của agent. Trace ghi `place_lookup.name_checked`.

Ví dụ chạy từ thư mục `backend`.

```sh
python run_pipeline.py --query "Kể lịch sử Bưu điện Trung tâm Sài Gòn"
```

## Mốc tìm kiếm trong Recommendation

Luồng Recommendation khi Planner trả `location.mode = near_place`:

1. Lọc phạm vi hành chính dùng để phân biệt mốc nếu có.
2. Retriever đối chiếu tên/alias: chuẩn hóa dấu, token trùng có trọng số và độ
   tương đồng ký tự; lấy tối đa 10 ứng viên. Tên còn được so ở phần trước dấu
   `-`/`–`/`(` (tên chuỗi), so khi bỏ khoảng trắng (`Family Mart` = `FamilyMart`,
   `K.F.C` = `KFC`), cho token sai chính tả nhẹ (`Lotterria`, `highland cofee`), và
   thử thêm dạng truy vấn bỏ “cửa hàng/quán/ks/khách sạn” ở đầu và “Sài Gòn/TP.HCM”.
   Gợi ý vị trí cộng điểm theo token địa chỉ hiếm; tên thành phố không được tính.
   Không tìm bằng mô tả trải nghiệm, không cộng điểm rating và không coi việc nhắc
   tới địa điểm lân cận là tên mốc.
3. Một agent `gemini-3.5-flash-lite` trả `poi_ids` và lý do, không được trả tọa độ:
   chắc chắn đúng một địa điểm thì trả 1 ID; tên rộng hoặc không chắc thì trả 3 ID
   khớp nhất; không có thì trả danh sách rỗng. Code quyết định: đúng 1 ID là tìm được;
   0 ID là `not_found`; từ 2 ID là `ambiguous` (coi như không tìm được, giữ tên các
   ứng viên trong `PlaceLookupError.matches` để liệt kê cho người dùng).
4. Code kiểm tra ID thuộc tập ứng viên, đọc tọa độ từ POI gốc và lọc bán kính.
   Mặc định 3.000 m nếu không có bán kính cụ thể. GPS ứng dụng không bị ghi đè.
5. Lọc tiếp theo nhãn, giờ và giá. Bộ truy xuất chuyển các POI có điểm rating cao
   nhất trong phạm vi đã lọc cho người dùng.

Không có ứng viên thì không gọi agent định danh. Không tìm được mốc, còn mơ hồ
hoặc thiếu tọa độ thì dừng task Recommendation. Câu trả lời cuối nêu tên mốc không
tìm được hoặc yêu cầu làm rõ chi nhánh; không tự chọn địa điểm thay thế. Lỗi API
và ID do model bịa vẫn là lỗi thực thi, không bị đổi thành một kết quả thành công.

Các file audit trong folder task: `place_lookup_input.json`,
`place_lookup_candidates.json`, `place_lookup_raw_output.json`,
`place_lookup_output.json`, `place_lookup_coordinates.json` (chỉ khi phân giải được).

Kiểm tra cục bộ từ thư mục gốc, không gọi API:

```powershell
python -X utf8 -m unittest travel_agent.place_lookup.test_lookup -q
```

Chạy lại bằng folder kết quả mới vì code và ba câu easy đã thay đổi. Không trộn
với lượt chạy cũ rồi dùng resume khi fingerprint đầu vào khác.
