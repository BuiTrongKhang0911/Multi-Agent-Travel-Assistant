# Dạo Sài Gòn · AI Travel Assistant

**Dạo Sài Gòn** là ứng dụng Android giúp người dùng khám phá TP.HCM và lên lịch đi chơi qua hội thoại tiếng Việt. Người dùng có thể tìm quán quanh một địa danh, hỏi thêm về một điểm trong danh sách, rồi đưa điểm đó vào lịch trình mà không cần nhập lại tên hay các điều kiện đã nêu.

Dự án kết hợp **Gemini** để hiểu yêu cầu, **Typesense** để tìm địa điểm theo tên và địa chỉ, cùng **Google OR-Tools CP-SAT** để xếp lịch theo các ràng buộc về thời gian, chi phí và điểm ghé.

## Chức năng chính

| Chức năng | Người dùng có thể làm gì? |
| --- | --- |
| Khám phá địa điểm | Tìm điểm tham quan, quán ăn, quán cà phê và nơi lưu trú theo khu vực, bán kính, giá, giờ mở cửa hoặc tiện ích. |
| Tra cứu và thuyết minh | Hỏi về lịch sử, địa chỉ hay thông tin tham quan. Khi có nhiều chi nhánh phù hợp, người dùng có thể chọn từ danh sách hoặc trả lời bằng lời. |
| Lập lịch trình | Lên kế hoạch cho một hoặc nhiều ngày, chỉ định số người, ngân sách, nơi bắt buộc ghé, bữa ăn và chỗ ở. |
| Hội thoại nhiều lượt | Sửa một điều kiện, quay lại chủ đề cũ hoặc dùng kết quả trước làm mốc cho yêu cầu mới. |
| Bản đồ và chỉnh lịch | Xem các điểm ghé theo ngày, tự đổi thứ tự, so sánh tuyến đường và xem trước tác động của việc thay một địa điểm. |
| Tài khoản và lưu trữ | Đăng ký, đăng nhập, lưu cuộc trò chuyện và mở lại lịch trình. Khách có thể lưu lịch trên thiết bị. |

## Một cuộc trò chuyện mẫu

| Lượt | Người dùng | Hệ thống xử lý |
| --- | --- | --- |
| 1 | Giới thiệu giúp mình về Chợ Bến Thành. | Xác định địa điểm và lưu mã địa điểm để dùng ở lượt sau. |
| 2 | Gợi ý 3 quán cà phê trong bán kính 2 km quanh chợ đó. | Dùng tọa độ Chợ Bến Thành làm tâm tìm kiếm và giữ thứ tự danh sách kết quả. |
| 3 | Quán thứ hai nằm ở đâu? | Tra cứu đúng quán ở vị trí thứ hai trong danh sách vừa trả. |
| 4 | Lập lịch một ngày thứ Bảy cho 2 người lớn, bắt buộc ghé Chợ Bến Thành và Dinh Độc Lập. | Xếp lịch và kiểm tra hai điểm bắt buộc. |
| 5 | Đổi lịch sang Chủ nhật, giữ các yêu cầu còn lại. | Dùng lại yêu cầu lập lịch ở lượt 4, đổi ngày và kiểm tra lại tính khả thi. |

## Các agent và cách phối hợp

Hệ thống có **ba agent chuyên môn**. Orchestrator điều phối công việc, Context Manager quản lý ngữ cảnh và Composer tổng hợp câu trả lời.

| Thành phần | Vai trò |
| --- | --- |
| [Orchestrator](backend/travel_agent/orchestrator/) | Router tách câu hỏi thành các tác vụ, giữ điều kiện của từng yêu cầu và xác định quan hệ phụ thuộc. Khi có kết quả nguồn, Orchestrator chọn riêng tập địa điểm cần chuyển cho từng tác vụ tiếp theo. |
| [Context Manager](backend/travel_agent/orchestrator/context/README.md) | Phân biệt yêu cầu mới, sửa yêu cầu cũ, truy xuất kết quả trước và trả lời câu hỏi đang chờ. Theo dõi cả những yêu cầu tạm hoãn khi người dùng đổi chủ đề. |
| [Recommendation](backend/travel_agent/recommendation/) | Chuyển yêu cầu thành điều kiện tìm kiếm, lọc ứng viên và xếp hạng các địa điểm phù hợp. Có thể dùng vị trí hiện tại hoặc một địa điểm đã xác định làm mốc. |
| [Tour Guide](backend/travel_agent/place_lookup/) | Xác định địa điểm được hỏi, tận dụng địa điểm đã được bàn giao và tra cứu thêm tên mới nếu cần. Cung cấp thông tin hoặc yêu cầu làm rõ khi chưa xác định được địa điểm. |
| [Planning](backend/travel_agent/planning/) | Chuyển yêu cầu tự nhiên thành tập ràng buộc có cấu trúc (DSL). CP-SAT chọn điểm, sắp thứ tự và giờ ghé. Bộ kiểm tra đối chiếu lịch với các điều kiện đã khai báo. |
| [Composer](backend/travel_agent/composer/) | Tổ chức câu trả lời, viết lời dẫn và câu nối. Mã ứng dụng chèn nội dung của từng agent vào đúng vị trí. Phần thuyết minh có thể được lược bỏ khi trùng với nội dung gợi ý. |

### Ví dụ điều phối trong một lượt

> Giới thiệu Chợ Bến Thành, tìm 2 quán cà phê trong bán kính 2 km quanh chợ và lập lịch một ngày bắt buộc ghé chợ đó cùng Dinh Độc Lập.

```mermaid
flowchart TD
    A["Câu hỏi và ngữ cảnh hội thoại"] --> B["Router tách 3 tác vụ"]
    B --> C["Tour Guide xác định Chợ Bến Thành"]
    C --> D["Orchestrator chọn địa điểm cho từng tác vụ"]
    D --> E["Recommendation tìm 2 quán quanh chợ"]
    D --> F["Planning xếp lịch có chợ và Dinh Độc Lập"]
    C --> G["Composer tổng hợp câu trả lời"]
    E --> G
    F --> G
    G --> H["Ứng dụng hiển thị thông tin, bản đồ và lịch"]
```

Hai nhánh tìm quán và lập lịch có thể chạy song song sau khi xác định được chợ. **Hai quán cà phê không tự động trở thành điểm bắt buộc** vì người dùng chỉ yêu cầu ghé chợ và Dinh Độc Lập.

Nếu một địa điểm có nhiều chi nhánh phù hợp, các tác vụ cần địa điểm đó sẽ chờ người dùng chọn. Các tác vụ độc lập vẫn có thể hoàn thành. Khi người dùng trả lời, hệ thống tiếp tục những phần đang chờ.

## Kiến trúc và dữ liệu

- **Ứng dụng di động** dùng React Native, Expo, TypeScript và MapLibre để hiển thị hội thoại, bản đồ và lịch trình.
- **Backend** dùng Python và FastAPI. API, nghiệp vụ tài khoản, quản lý lịch và các agent được tổ chức thành các module trong cùng một ứng dụng.
- **PostgreSQL** lưu tài khoản, cuộc trò chuyện đã lưu và lịch trình theo tài khoản.
- **MongoDB** lưu dữ liệu địa điểm (POI), định nghĩa nhãn và kết quả gán nhãn. Recommendation và Planning dùng chung nhãn theo nhóm ăn uống, lưu trú và tham quan.
- **Typesense** tìm ứng viên theo tên, bí danh, địa chỉ và khu vực. Ba agent dùng chung [bộ định danh địa điểm](backend/travel_agent/shared/poi_resolver/) để đối chiếu ứng viên với yêu cầu.

## Phạm vi hiện tại

Dữ liệu tập trung vào TP.HCM. Giá, thời gian di chuyển và giờ mở cửa mang tính tham khảo. Khi **đổi địa điểm trên bản đồ**, ứng dụng giữ thứ tự các điểm còn lại và kiểm tra lại giờ ghé. Nếu điểm mới không phù hợp với giờ mở cửa hoặc bữa ăn đã xếp, ứng dụng sẽ giải thích lý do và chưa cho áp dụng. Chế độ này chưa tự tối ưu lại toàn bộ ngày bằng CP-SAT.

## Chạy dự án trên Android

1. Làm theo [hướng dẫn backend](backend/README.md) để cấu hình môi trường, khởi động các dịch vụ dữ liệu và chạy API.
2. Chuẩn bị Android SDK, JDK và mở máy ảo theo [hướng dẫn frontend](frontend/README.md).
3. Từ thư mục gốc, chạy các lệnh sau trong PowerShell.

```powershell
Set-Location .\frontend
npm.cmd ci --ignore-scripts
npm.cmd run android
```

Trên máy ảo, ứng dụng kết nối API tại `http://10.0.2.2:8765`.

## Tài liệu dành cho nhà phát triển

- [Backend và dữ liệu](backend/README.md) hướng dẫn cấu hình môi trường, khởi động các dịch vụ, nhập dữ liệu và tạo chỉ mục tìm kiếm.
- [Ứng dụng Android](frontend/README.md) hướng dẫn chạy ứng dụng trên máy ảo hoặc thiết bị thật và thử các tính năng.
- [Hội thoại nhiều lượt](backend/travel_agent/orchestrator/context/README.md) mô tả cách lưu ngữ cảnh, truy xuất kết quả cũ và tiếp tục tác vụ sau khi làm rõ.
