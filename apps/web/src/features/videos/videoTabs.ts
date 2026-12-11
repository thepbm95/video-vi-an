import type { RenderStatus } from "@/lib/api";
import { editorHref } from "@/features/editor/editorViews";
import { videoStatus } from "@/lib/labels";

export type VideoTab = "y-tuong" | "kich-ban" | "dang-dung" | "cho-duyet" | "can-sua" | "da-xong" | "kho";

export const VIDEO_TABS: readonly { key: VideoTab; label: string; empty: string }[] = [
  { key: "y-tuong", label: "Ý tưởng", empty: "Chưa có ý tưởng nào. Vào Tạo video để lên ý tưởng." },
  { key: "kich-ban", label: "Kịch bản chưa dựng", empty: "Không có kịch bản nào đang chờ dựng." },
  { key: "dang-dung", label: "Đang dựng", empty: "Không có video nào đang dựng." },
  { key: "cho-duyet", label: "Chờ duyệt", empty: "Không có video nào chờ duyệt." },
  { key: "can-sua", label: "Cần sửa", empty: "Không có video nào cần sửa." },
  { key: "da-xong", label: "Đã xong", empty: "Chưa có video nào xong." },
  { key: "kho", label: "Kho", empty: "Chưa có kịch bản nào trong kho. Cất kịch bản vào kho ở tab Kịch bản chưa dựng." },
];

/** Tab of the page address. Unknown or missing: null. */
export function parseVideoTab(raw: string | null): VideoTab | null {
  return VIDEO_TABS.find((tab) => tab.key === raw)?.key ?? null;
}

/** Opens on the first of Kịch bản chưa dựng / Chờ duyệt / Cần sửa that has something, else on Ý tưởng. */
export function defaultVideoTab(counts: Partial<Record<VideoTab, number>>): VideoTab {
  const first = (["kich-ban", "cho-duyet", "can-sua"] as const).find((key) => (counts[key] ?? 0) > 0);
  return first ?? "y-tuong";
}

/** The tab of a script by its video status (a script without a video yet is "Kịch bản chưa dựng"). */
export function videoTab(status: RenderStatus | null | undefined): Exclude<VideoTab, "y-tuong" | "kho"> {
  switch (videoStatus(status)) {
    case "awaiting":
      return "cho-duyet";
    case "needs_fix":
    case "failed":
      return "can-sua";
    case "approved":
    case "rejected":
      return "da-xong";
    case "rendering":
      return "dang-dung";
    default:
      return "kich-ban";
  }
}

/**
 * Chỗ nút "Mở" của một dòng ở tab đó dẫn tới. Với cờ `editorV3` (task U13): "Cần sửa" mở thẳng màn Biên tập, tab "AI báo" (hết
 * ngõ cụt); đang dựng, chờ duyệt, đã xong mở tab "Dựng & duyệt" (tiến độ, duyệt, tải về); kịch bản chưa dựng và kho mở màn Biên tập.
 * Cờ tắt: đường dẫn cũ `/?timeline=`.
 */
export function videoOpenHref(tab: VideoTab, timelineId: string, editorV3: boolean): string {
  if (!editorV3) return `/?timeline=${encodeURIComponent(timelineId)}`;
  if (tab === "can-sua") return editorHref(timelineId, "ai-bao");
  if (tab === "dang-dung" || tab === "cho-duyet" || tab === "da-xong") return editorHref(timelineId, "dung");
  return editorHref(timelineId);
}
