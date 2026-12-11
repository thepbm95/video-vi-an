/**
 * Cờ tính năng của giao diện web. Đọc lúc dựng (`NEXT_PUBLIC_*` được Next nhúng vào bản xuất ra).
 * Ở nhánh giai đoạn B các cờ BẬT mặc định; đặt biến môi trường bằng "0" khi chạy `pnpm build` / `pnpm dev` để quay về màn cũ.
 */
export interface FeatureFlags {
  /**
   * Nút "Gửi AI sửa tất cả" ở chân màn Biên tập (task U9) gọi `POST /timelines/{id}/revise-batch`.
   * BẬT từ U13 vì máy viết lại đã đọc góp ý gom (E2b). Tắt (`NEXT_PUBLIC_EDITOR_BATCH_REVISE=0`): nút gửi khoá.
   */
  editorBatchRevise: boolean;
  /**
   * Màn Tạo video v3 (task U10-U11) thay màn cũ ở "/". Tắt (`NEXT_PUBLIC_CREATE_V3=0`): "/" là màn 4 bước cũ;
   * màn mới luôn mở được ở "/tao". Giữ màn cũ cho tới khi chủ bảo xoá (quyết định 19 của Opus).
   */
  createV3: boolean;
  /**
   * Phần "Khói nóng" ở panel cảnh (R1e-web): hỏi "Vung mở ở giây nào?" cho cảnh có nồi đậy vung và khoá nút bật khói tới khi có mốc.
   * TẮT: bật cùng lúc với việc dò nồi / vung của máy chủ (`import_regions`); khi dò tắt thì chẳng cảnh nào cần mốc.
   */
  steamLid: boolean;
  /**
   * Màn Biên tập thay bước ③ Xem kịch bản và ④ Dựng & tải của màn cũ (task U13): mở một video (từ "Video của tôi",
   * từ bảng phân cảnh) là vào `/edit`; "Cần sửa" mở thẳng tab "AI báo". Tắt (`NEXT_PUBLIC_EDITOR_V3=0`): các đường
   * dẫn cũ `/?timeline=` ở lại màn cũ.
   */
  editorV3: boolean;
  /**
   * Màn con "Dựng & duyệt" mới (task U-render, theo mock của Neon) thay màn cũ ③④ nhúng trong màn Biên tập
   * (`LegacyBuild`). Tắt (`NEXT_PUBLIC_EDITOR_BUILD_V3=0`): quay về màn cũ nhúng. Giữ màn cũ cho tới khi chủ bảo xoá.
   */
  editorBuildV3: boolean;
}

/** Bật trừ khi biến môi trường được đặt đúng "0". */
const on = (value: string | undefined): boolean => value !== "0";

export const featureFlags: FeatureFlags = {
  editorBatchRevise: on(process.env.NEXT_PUBLIC_EDITOR_BATCH_REVISE),
  createV3: on(process.env.NEXT_PUBLIC_CREATE_V3),
  editorV3: on(process.env.NEXT_PUBLIC_EDITOR_V3),
  steamLid: process.env.NEXT_PUBLIC_STEAM_LID === "1",
  editorBuildV3: on(process.env.NEXT_PUBLIC_EDITOR_BUILD_V3),
};
