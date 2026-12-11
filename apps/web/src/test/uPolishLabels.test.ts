/** U-polish: nhãn chữ mới hay đổi phải qua lọc từ cấm (BANNED_WORDS) và không còn các từ vay mượn / cụm nội bộ mà Neon đã chê. */
import { describe, expect, it } from "vitest";
import { findBannedWords } from "@/lib/labels";
import { AI_LOCK_TEXT } from "@/lib/aiProvider";
import { ANIM_DISABLED_TEXT, ANIM_FOOTER, ANIM_LENGTH_LABEL, ANIM_LOCK_CAROUSEL, ANIM_LOCK_PLACE, ANIM_REASON_FALLBACK } from "@/features/editor/addScene/addSceneText";
import { GUIDE_HIDE_LABEL } from "@/features/editor/editorText";
import { DISH_HINT, DISH_TAG_TICK, REBUILD_NOTICE, SUMMARY_VOICE_RECORDING, VOICE_RECORDING_SUMMARY, BLOCK_UPLOADING, MENU_LINK_LABEL, BUILD_HELP_TEXT, blockDishes, durationLabel } from "@/features/editor/build/buildText";
import { AI_REPORT_HELP_TEXT, AI_REPORT_HINT } from "@/features/editor/ai/AiReportTab";
import { LOCK_TEXT } from "@/features/editor/steam/steamText";
import { FONT_SAMPLE_TEXT } from "@/features/editor/plan/planText";
import { BOARD_ABOUT_LABEL, WHOLE_NOTE_PLACEHOLDER } from "@/features/create/storyboard/storyboardText";
import { NO_FILE_TEXT } from "@/components/FilePick";
import { describeOverlayWarning } from "@/features/editor/text/overlayWarnings";

const LABELS: Record<string, string> = {
  ANIM_DISABLED_TEXT, ANIM_FOOTER, ANIM_LENGTH_LABEL, ANIM_LOCK_CAROUSEL, ANIM_LOCK_PLACE, ANIM_REASON_FALLBACK, AI_LOCK_TEXT, GUIDE_HIDE_LABEL,
  DISH_HINT, DISH_TAG_TICK, REBUILD_NOTICE, SUMMARY_VOICE_RECORDING, VOICE_RECORDING_SUMMARY, BLOCK_UPLOADING, MENU_LINK_LABEL, BUILD_HELP_TEXT,
  AI_REPORT_HELP_TEXT, AI_REPORT_HINT, LOCK_TEXT, FONT_SAMPLE_TEXT, BOARD_ABOUT_LABEL, WHOLE_NOTE_PLACEHOLDER, NO_FILE_TEXT,
  blockDishes: blockDishes(2), durationLabel: durationLabel("0:12"),
  overlayWarning: describeOverlayWarning("Chữ số 1: gần mép.", [{ text: "Nóng hổi từng thìa", start_ms: 0, end_ms: 2000, style: "body" } as never], [{ timeline_in_ms: 0, duration_ms: 3000 }]),
};

describe("nhãn mới của U-polish", () => {
  for (const [name, text] of Object.entries(LABELS)) {
    it(`${name}: không có từ cấm`, () => {
      expect(findBannedWords(text)).toEqual([]);
    });
  }

  it("không còn từ vay mượn 'tick' / 'file' và cụm nội bộ 'Thiếu ở nguồn' trong các nhãn chủ quán đọc ở màn Dựng & duyệt và mẫu hoạt hoạ", () => {
    for (const text of [DISH_HINT, DISH_TAG_TICK, VOICE_RECORDING_SUMMARY, SUMMARY_VOICE_RECORDING, BLOCK_UPLOADING, MENU_LINK_LABEL, BUILD_HELP_TEXT, blockDishes(1)]) {
      expect(text).not.toMatch(/\btick\b|\bfile\b|Cài đặt >/i);
    }
    for (const text of [ANIM_LOCK_CAROUSEL, ANIM_LOCK_PLACE, ANIM_REASON_FALLBACK, ANIM_DISABLED_TEXT]) expect(text).not.toContain("Thiếu ở nguồn");
  });
});
