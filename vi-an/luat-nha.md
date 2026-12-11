# Luật nhà Vị An (luật cho mọi video của quán)

Các luật này **nằm trong mã studio**, không nằm trong cơ sở dữ liệu hay Cài đặt, nên không cần "nạp".
Bảng số liệu máy đọc được ở `luat-nha.json`; một bài test (`tests/unit/tools/test_luat_nha.py`)
báo lỗi nếu file đó lệch khỏi hằng số trong mã.

## Luật do máy tự giữ (studio cắt bớt rồi ghi lại điều đã sửa, không từ chối kịch bản)

| Luật | Giá trị | Nơi trong mã |
|---|---|---|
| Cảnh rung (shake): tối đa mỗi video | 2 | `planning/effects.py` `MAX_SHAKES` |
| Đen trắng nở màu: tối đa mỗi video | 1 | `planning/effects.py` `MAX_BW_REVEALS` |
| Thẻ ảnh nghiêng (polaroid): tối đa mỗi video | 1 | `planning/effects.py` `MAX_POLAROIDS` |
| Đứng hình rồi đẩy vào (freeze_push): tối đa mỗi video | 1 | `planning/effects.py` `MAX_FREEZE_PUSHES` |
| Đổi tốc độ (speed_ramp): tối đa mỗi video | 1 | `planning/effects.py` `MAX_SPEED_RAMPS` |
| Chiếu đi chiếu lại (boomerang): tối đa mỗi video | 1 | `planning/effects.py` `MAX_BOOMERANGS` |
| Màn trập (shutter): tối đa mỗi video | 1 | `planning/effects.py` `MAX_SHUTTERS` |
| Chữ gạch nhấn (marker): tối đa mỗi video, cái sau thành chữ sáng | 2 | `planning/effects.py` `MAX_MARKERS` |
| Thẻ kính (glass_tag): tối đa số cảnh mỗi video | 2 | `planning/effects.py` `MAX_GLASS_TAGS` |
| Hơi nóng (steam): tối đa số cảnh mỗi video | 2 | `planning/effects.py` `MAX_STEAMS` |
| Sticker: tối đa mỗi video | 2 | `planning/effects.py` `MAX_STICKERS` |
| Hai sticker bắt đầu cách nhau ít nhất (ms) | 8000 | `planning/effects.py` `STICKER_GAP_MS` |
| Hai hiệu ứng lớn bắt đầu cách nhau ít nhất (ms) | 5000 | `planning/effects.py` `BIG_EFFECT_GAP_MS` |
| Chuyển cảnh mạnh: tối đa mỗi video (còn lại là chuyển cảnh nhẹ) | 2 | `planning/effects.py` `MAX_STRONG_TRANSITIONS` |
| Các chuyển cảnh nhẹ (không tính vào mức tối đa) | cut, match_cut, dissolve, fade_black, blur | `planning/effects.py` `SOFT_TRANSITIONS` |
| Chữ trên hình: thời gian đọc mỗi từ (ms) | 300 | `planning/effects.py` `READ_MS_PER_WORD` |
| Chữ trên hình: thời gian đọc tối thiểu (ms) | 1000 | `planning/effects.py` `READ_MIN_MS` |
| Câu mở đầu (hook): tối đa số từ | 14 | `planning/schemas.py` `MAX_HOOK_WORDS` |
| Lời đọc: thời gian cho mỗi từ (ms) | 250 | `planning/schemas.py` `VOICEOVER_MS_PER_WORD` |
| Cỡ chữ nhỏ nhất trên video (px) | 48 | `rendering/subtitles.py` `MIN_READABLE_SIZE` |
| Kiểm kỹ thuật: video ngắn nhất (ms) | 13500 | `config.py` `Settings.qc_min_duration_ms` |
| Kiểm kỹ thuật: video dài nhất (ms) | 61500 | `config.py` `Settings.qc_max_duration_ms` |
| Kiểm kỹ thuật: khung đen kéo dài quá mức này là lỗi (ms) | 500 | `config.py` `Settings.qc_black_min_ms` |

## Luật tên món (nghiêm)

- Tên món chỉ hiện trên video khi **chính chữ/lời của clip** chứng minh (chữ in trên hình, lời nói) và khớp thực đơn đã duyệt, hoặc khi chủ quán đã **xác nhận món** cho cảnh đó (màn "Xác nhận món").
- Món chưa xác nhận thì **không hiện tên**.
- Một tên món trong thực đơn mà chữ của clip không thể hiện (ví dụ "Bún") chỉ được nói như một từ chung.
- Khi nhân viên bấm "Báo sai" cho một cảnh, tên món bị báo sai không còn được coi là bằng chứng cho cảnh đó (trừ khi chủ quán xác nhận lại sau đó). Cảnh bị báo "cắt ghép sai" bị hạ thứ hạng khi tìm cảnh.
- Phiên bản prompt: `planning/prompts.py`; kiểm: `planning/claims.py`.

## Luật âm thanh và nhạc

- Video xuất ra **không có nhạc nền**: nhân viên thêm nhạc xu hướng ngay trong app TikTok/Reels khi đăng. Bật bằng `VIAN_RENDER_SOURCE_AUDIO=mute` và `VIAN_RENDER_ALLOW_SILENT=true` trong `.env` (xem `docs/operations.md`).
- Âm thanh gốc của clip có thể là nhạc có bản quyền, nên chế độ `mute` bỏ hẳn âm thanh clip nguồn.
- Meme, sticker (chỉ hình, không tiếng) được dùng.

## Luật hình ảnh chủ quán đã quyết

- Cảnh có chữ in sẵn vẫn dùng được nhưng bị **hạ ưu tiên**.
- Cảnh có người rõ mặt (khách, người review, nhân viên): dùng tự do, không cần xác nhận từng cảnh.
- Mỗi video tối đa 2 chuyển cảnh mạnh; giữa đó dùng đều hiệu ứng nhẹ.
- Cỡ chữ nhỏ nhất 48 px, chữ nằm trong vùng an toàn (tránh nút bấm của TikTok).
- Quán có hai cơ sở (145 Hoàng Cầu, 37 Quang Trung): nội dung phải ghi đúng cơ sở của cảnh quay; không rõ thì không ghi.

Đề xuất gốc kèm lập luận: `quy-chuan-video-mon-an.md`.
