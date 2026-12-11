/**
 * Danh sách kiểu chữ và màu nhấn của panel chữ (task U13): mã đúng của máy chủ (`planning/formats.py`: `LookId`, `AccentId`), nhãn
 * tiếng Việt theo `dieu-phoi/giai-doan-b/nhan-B.md` mục E. Mã nào máy chủ không có thì PATCH bị từ chối, nên kiểu của mã được
 * ép khớp `generated.ts` (xem textOptions.test.ts).
 *
 * "Chữ hiện ra" (kiểu hiện) KHÔNG ghi cứng ở đây: mỗi kiểu video dùng một bộ kiểu hiện riêng, nên danh sách lấy từ máy chủ
 * (`GET /formats/{id}/animations`, xem `overlayApi.getFormatAnimations`) rồi đưa vào `textOptions(reveals)`. Chưa có danh sách
 * (video không rõ kiểu, mạng lỗi) thì để trống và panel ẩn phần đó thay vì cho chọn một thứ có thể bị từ chối.
 */
import { findBannedWords } from "@/lib/labels";
import type { components } from "@/lib/generated";
import type { TextOption, TextOptions } from "../editorFixtures.types";

type LookId = NonNullable<components["schemas"]["TextPatch"]["look"]>;
type AccentId = NonNullable<components["schemas"]["TextPatch"]["accent"]>;

type Labeled<Id extends string> = { id: Id; label: string; color?: string };

export const TEXT_LOOK_OPTIONS: readonly Labeled<LookId>[] = [
  { id: "1", label: "Viền chữ dày" },
  { id: "2", label: "Tô màu từ khoá" },
  { id: "3", label: "Thẻ bo tròn mềm" },
  { id: "4", label: "Chữ chuyển màu" },
  { id: "5", label: "Chữ toả sáng" },
  { id: "6", label: "Chữ nổi khối" },
  { id: "7", label: "Nhãn dán chữ" },
  { id: "8", label: "Chữ viết tay" },
  { id: "9", label: "Chữ bật lần lượt" },
  { id: "10", label: "Ký tự rơi dần" },
  { id: "11", label: "Quét gạch chân" },
  { id: "12", label: "Chữ rõ dần" },
  { id: "13", label: "Chữ đóng dấu" },
  { id: "14", label: "Chữ bảng phấn" },
  { id: "15", label: "Chữ giấy xé" },
  { id: "16b", label: "Thẻ vàng thanh lịch" },
  { id: "16c", label: "Huy hiệu sao tròn" },
  { id: "17", label: "Bong bóng bình luận" },
  { id: "18", label: "Ghi chú mũi tên" },
  { id: "19", label: "Chữ viền rỗng" },
  { id: "20", label: "Chữ ánh kim vàng" },
  { id: "21", label: "Chữ đèn rực rỡ" },
  { id: "22", label: "Con dấu đỏ" },
  { id: "23", label: "Kiểu hoá đơn" },
  { id: "24", label: "Chữ hoài cổ" },
  { id: "25", label: "Nét viết hiện dần" },
  { id: "26", label: "Chữ xáo đổi" },
  { id: "27", label: "Lật chữ nổi" },
  { id: "28", label: "Chữ tách trượt" },
  { id: "29", label: "Chữ nảy mềm" },
  { id: "30", label: "Số đếm tăng" },
  { id: "31", label: "Ánh sáng lướt" },
];

/** Màu hiện trên nút chọn = `ACCENT_RGB` của bộ dựng (`rendering/text_looks.py`). */
export const TEXT_ACCENT_OPTIONS: readonly Labeled<AccentId>[] = [
  { id: "vi_an_brown", label: "Nâu Vị An", color: "#6E453B" },
  { id: "earth_brown", label: "Nâu đất", color: "#96623E" },
  { id: "earth_orange", label: "Cam đất", color: "#E08028" },
  { id: "beige", label: "Be", color: "#DFC5AB" },
];

const copy = (options: readonly TextOption[]): TextOption[] => options.map((option) => ({ ...option }));

/** Ba danh sách đưa vào `TextTab`; kiểu hiện do nơi gọi đưa vào (rỗng thì panel ẩn ô "Chữ hiện ra"). */
export function textOptions(reveals: readonly TextOption[] = []): TextOptions {
  return { looks: copy(TEXT_LOOK_OPTIONS), accents: copy(TEXT_ACCENT_OPTIONS), reveals: copy(reveals) };
}

/** Kiểu hiện máy chủ trả → lựa chọn của ô: bỏ mục không có nhãn hoặc nhãn lọt từ cấm (không bao giờ hiện mã thô). */
export function revealsFromAnimations(animations: readonly { id: string; label: string }[] | null | undefined): TextOption[] {
  return (animations ?? []).flatMap((item) =>
    item.label.trim() !== "" && findBannedWords(item.label).length === 0 ? [{ id: item.id, label: item.label }] : []
  );
}
