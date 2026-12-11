/**
 * Các màn con của màn Biên tập (task U13): đi trên đường dẫn bằng `?tab=` để mở thẳng một màn (vd "Cần sửa" mở "AI báo").
 * Thuần: không React.
 */
export type EditorView = "canh" | "chu" | "xem" | "ai-bao" | "dung";

export const EDITOR_VIEWS: readonly { value: EditorView; label: string }[] = [
  { value: "canh", label: "Chỉnh cảnh" },
  { value: "chu", label: "Lời & chữ" },
  { value: "xem", label: "Xem & góp ý" },
  { value: "ai-bao", label: "AI báo" },
  { value: "dung", label: "Dựng & duyệt" },
];

export const DEFAULT_EDITOR_VIEW: EditorView = "canh";
export const EDITOR_VIEWS_ARIA = "Màn biên tập";

/** Màn con của đường dẫn; thiếu hoặc lạ thì null (nơi gọi dùng màn mặc định). */
export function parseEditorView(raw: string | null | undefined): EditorView | null {
  return EDITOR_VIEWS.find((view) => view.value === raw)?.value ?? null;
}

/** Đường dẫn mở một video ở màn Biên tập (xuất tĩnh: mã video đi bằng query), tuỳ chọn mở thẳng một màn con. */
export function editorHref(timelineId: string, view?: EditorView | null): string {
  const base = `/edit?timeline=${encodeURIComponent(timelineId)}`;
  return view && view !== DEFAULT_EDITOR_VIEW ? `${base}&tab=${view}` : base;
}
