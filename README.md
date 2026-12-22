# MC Host

Bảng điều khiển dựng server Minecraft ngay trên máy, kiểu các dịch vụ thuê server
(Pterodactyl, Crafty Controller, MCSManager...). Chỉ dùng Python có sẵn, không cần cài thêm gì.

## Mở app

```
~/mc-host/mc-host.sh          # bật app rồi mở trình duyệt (http://localhost:8765)
~/mc-host/mc-host.sh status   # xem app và các server
~/mc-host/mc-host.sh clean    # dọn file thừa, hỏi y/N từng mục
~/mc-host/mc-host.sh stop     # tắt app (server game vẫn chạy)
```

Hoặc mở **MC Host** trong menu ứng dụng.

Server game chạy tách khỏi app: tắt hay khởi động lại app không làm tắt server.
App chỉ tắt server khi bạn bấm nút Tắt hoặc lịch tự động do bạn tạo.

## Các loại server

| Nhóm | Loại | Nguồn tải |
|---|---|---|
| Gốc | Vanilla | Mojang |
| Plugin | Paper, Purpur, Folia | PaperMC / Purpur API |
| Plugin | Spigot | build bằng BuildTools trên máy (cần git, khoảng 10 phút; mã nguồn tải bằng git thường cho nhanh) |
| Mod | Fabric, Quilt | Fabric / Quilt meta + installer |
| Mod | Forge, NeoForge | installer chính chủ từ Maven |
| Proxy | Velocity, Waterfall, BungeeCord | PaperMC / Jenkins của SpigotMC |
| Bedrock | Bedrock Dedicated Server | API tải chính thức của Minecraft |
| Khác | Jar tuỳ ý | tự tải jar lên (Mohist, Arclight, bản cũ...) |

Ngoài ra còn tạo server từ:
- **map .zip**: app soi kỹ map trước khi thêm (phiên bản, datapack, resource pack, file lạ), rồi xoá file zip gốc trong thư mục tải về nếu bạn chọn;
- **modpack Modrinth**: tìm trên Modrinth hoặc dùng file `.mrpack`, app cài loader, tải mod phía server, chép overrides;
- **thư mục server có sẵn**: app tự nhận loại, phiên bản, cách chạy và resource pack đang phát.

App tự chọn bản Java phù hợp từ các Java mà Prism đã tải (và Java hệ thống).

## Quản lý mỗi server

Trang chủ **Tất cả server** hiện mọi server dạng thẻ (trạng thái, người chơi, CPU, RAM, bật/tắt nhanh).
Menu **⋯** ở đầu trang server: đổi tên, nhân bản, đổi icon, reset world, **xoá server** (hỏi Có/Không từng thứ còn sót).

- **Cài đặt game**: toàn bộ server.properties có nhãn tiếng Việt, giải thích, công tắc/ô chọn, chia nhóm, ô tìm kiếm;
  MOTD có xem trước màu + bảng mã màu; icon server (ảnh bất kỳ, app tự cắt về 64×64); resource pack.
- **Gamerule**: đọc thẳng từ world (cả bản 26.x lẫn bản cũ), đổi lúc đang chạy là có tác dụng ngay; đổi lúc tắt thì app tự áp khi server bật xong.
- **Khởi động**: loại/phiên bản/build, báo khi có build mới, thanh kéo RAM, Java, cờ Aikar, tham số JVM, tự bật, tự bật lại khi crash, xem trước lệnh khởi chạy.
- **World**: dung lượng từng chiều, xoá Nether/End riêng, tải world về (.zip), thay world bằng file zip, reset.

- **Tổng quan**: bật / tắt / khởi động lại / buộc tắt, CPU, RAM, dung lượng, người chơi, biểu đồ, địa chỉ để gửi bạn bè.
- **Console**: log trực tiếp có tô màu, lọc dòng, xoá màn hình, tải log, gõ lệnh (↑↓ xem lệnh cũ).
- **Tệp**: duyệt, sửa file chữ, tải lên/tải về, đổi tên, xoá, nén, giải nén.
- **Plugin / Mod / Datapack**: tìm và cài từ Modrinth (tự cài phụ thuộc), bật/tắt, gỡ, kiểm tra cập nhật, tải file lên.
- **Người chơi**: đang online, OP, whitelist/allowlist, ban, kick. Server tắt vẫn sửa được OP/whitelist/ban.
- **Sao lưu**: sao lưu cả khi đang chạy (tạm dừng ghi world lúc nén), khôi phục, tải về, tự xoá bản cũ.
- **Tự lưu khi tắt**: bật trong tab Sao lưu của từng server. Sau khi tắt bình thường bằng app hoặc `/stop`, cập nhật một file `autosave.zip`, riêng với các bản thủ công/theo lịch. Bản cũ chỉ được thay sau khi bản mới nén và kiểm tra thành công. App MC Host cần đang chạy; crash hoặc buộc tắt giữ bản tự lưu tốt trước đó.
- **Lịch**: sao lưu, khởi động lại (báo trước người chơi), tắt, bật, chạy lệnh, gửi thông báo, theo giờ trong ngày hoặc mỗi N phút.

Cài đặt chung: mật khẩu, cho máy khác trong LAN mở app (bắt buộc có mật khẩu), cổng app.

## Lưu ý

- **Tường lửa**: mở cổng server cho LAN. Java dùng TCP; Bedrock dùng TCP + UDP cùng số cổng
  (thêm UDP 7551 để hiện trong mục LAN); resource pack dùng cổng phát pack (TCP).
- **IP máy đổi** khi đang chạy server có resource pack: app sẽ cảnh báo, cần khởi động lại server.
  Nên đặt IP cố định cho máy trong router.
- **Forge 26.2** (bản 65.1.7) hiện tự crash khi chạy server riêng do lỗi của chính Forge;
  Forge các bản khác (1.21.1, 26.1.2...) và NeoForge 26.2 chạy bình thường.
- Forge / NeoForge cho bản 1.x được cài bằng Java 8 (installer của chúng chỉ khớp mã kiểm tra với Java cũ),
  rồi chạy server bằng Java đúng yêu cầu.
- CurseForge chưa hỗ trợ vì cần khoá API riêng.
- Đã chạy thử thật cả 14 loại server (tạo → cài → bật → gửi lệnh → tắt → tháo) cùng map, modpack,
  thư mục có sẵn, sao lưu/khôi phục, lịch, crash + tự bật lại, đăng nhập.

## Dữ liệu

```
~/mc-host/data/maps/<id>/      mỗi server: meta.json, config.json, state.json, server/, rp/, source.zip
~/mc-host/data/backups/<id>/   bản sao lưu
~/mc-host/data/jars/           server jar gốc của Mojang (dùng chung)
~/mc-host/data/tools/          BuildTools, Quilt installer
```
