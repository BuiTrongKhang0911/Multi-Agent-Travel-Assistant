# Dạo Sài Gòn

App Android dùng Expo, React Native, MapLibre và OpenFreeMap. Frontend nằm trong `frontend/` và gọi FastAPI trong `backend/` qua HTTP. Lịch mẫu dùng ca E2E 033 và có sẵn ma trận chặng để demo đổi thứ tự khi API tắt. Bản đồ nền cần mạng.

## Cấu trúc frontend

- `src/app/` chứa route và layout của Expo Router. `src/TravelApp.tsx` điều phối các màn hình và truyền phiên đăng nhập.
- `src/features/chat/` quản lý hỏi đáp, tiến độ và lịch sử. `src/features/itinerary/` hiển thị, so sánh và chỉnh tuyến. `src/features/saved-trips/` quản lý lịch lưu. `src/features/account/` quản lý xác thực và phiên đăng nhập.
- `src/shared/` chứa HTTP client, kiểu dữ liệu và thành phần giao diện dùng chung.

## Chạy trên Android

Khởi động API theo [hướng dẫn backend](../backend/README.md). PostgreSQL lưu tài khoản, cuộc trò chuyện đã lưu và lịch theo tài khoản. Giữ khóa Gemini ở phía backend.

Mở emulator và đặt `ANDROID_HOME` và `JAVA_HOME` phù hợp với Android SDK và JDK. Trong terminal thứ hai ở thư mục gốc, chạy lệnh sau.

```powershell
Set-Location .\frontend
npm.cmd ci --ignore-scripts
npm.cmd run typecheck
npm.cmd run android
```

Dùng Node 24 nếu Node mặc định của máy không chạy được. Lần build đầu cần SDK theo Expo, Android NDK và CMake. Bản phát triển trên emulator dùng API tại `http://10.0.2.2:8765`. Trên thiết bị thật hoặc API đã triển khai, đặt `EXPO_PUBLIC_API_URL` trước khi mở Metro hoặc build. Bản phát hành yêu cầu URL HTTPS.

## Thử các luồng

- **Hỏi đáp** hỗ trợ gợi ý, tra địa điểm, lập lịch, lựa chọn chi nhánh và hỏi tiếp. App giữ mã lượt đang chờ khi mở lại. API giữ lịch sử lượt hỏi trong bộ nhớ tối đa 24 giờ khi tiến trình còn chạy.
- **Lịch mẫu → Tự xếp tuyến → So sánh với Planning**. Chọn ngày, dùng tay nắm hoặc mũi tên đổi thứ tự và chạm điểm trên bản đồ. Nút **Vẽ theo đường phố** cần API và dịch vụ OSRM. Các chỉ số dùng cùng một ma trận cho cả hai tuyến.
- **Đổi địa điểm** có trong danh sách điểm ghé. Tìm theo tên hoặc xem gợi ý cùng loại, rồi xem trước tuyến, thời gian và chi phí. Bản xem trước giữ điểm và thứ tự còn lại, kiểm tra lịch rồi mới cho áp dụng. Lịch đã lưu được cập nhật khi xác nhận. Lịch cũ thiếu ràng buộc gốc sẽ có ghi chú về phạm vi kiểm tra.
- **Tài khoản** hỗ trợ đăng ký, đăng nhập và đăng xuất. Người dùng nêu ngân sách, nhịp độ và các điều kiện chuyến đi trực tiếp trong chat.
- **Lịch đã lưu** của khách nằm trên thiết bị. Khi đăng nhập, lịch mới được lưu theo tài khoản trên API.
- **Đặt lại mật khẩu** cần cấu hình `TRAVEL_SMTP_HOST` và `TRAVEL_SMTP_FROM`. Các biến tùy chọn gồm `TRAVEL_SMTP_PORT`, `TRAVEL_SMTP_MODE` (`starttls` hoặc `ssl`), `TRAVEL_SMTP_USER` và `TRAVEL_SMTP_PASSWORD`. Khi thử cục bộ có thể đặt `TRAVEL_RESET_OUTBOX` trỏ tới thư mục riêng để đọc mã thử.

Phần so sánh kiểm tra giờ mở cửa, khung bữa và giờ về khi có dữ liệu. Kết quả dựa trên các giả định của Planning về ô tô, thời lượng ghé và thời gian đón xe. Những ràng buộc riêng của chuyến cần chấm lại bằng bộ kiểm tra Planning khi muốn đánh giá toàn bộ lịch đã chỉnh.

Ảnh Bưu điện Trung tâm Sài Gòn của Daderot, CC0. [Nguồn ảnh](https://commons.wikimedia.org/wiki/File:Saigon_Central_Post_Office_-_Ho_Chi_Minh_City,_Vietnam_-_DSC01151.JPG)
