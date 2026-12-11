/** Dữ liệu giả thêm cho các trạng thái U-polish vòng 3 (duyệt, lỗi dựng, Khói nóng, khoá AI, gợi ý 3D, hộp thiếu cảnh, cảnh báo chữ, lỗi tải ý tưởng). */
import { json } from "./mocks";
import type { Page, Route } from "@playwright/test";
import { FIXTURE_IDS } from "../../apps/web/src/features/editor/editorFixtures";

const TIMELINE_ID = FIXTURE_IDS.timeline;
const RENDER_ID = FIXTURE_IDS.render;
const CONCEPT_ID = FIXTURE_IDS.concept;
const TIME = "2026-12-10T09:00:00Z";

export interface MockOpts {
  /** Có việc AI đang chạy: khoá ô chọn nguồn AI ở Cài đặt. */
  jobsRunning?: boolean;
  /** Kiểm kết nối AI báo hỏng. */
  aiHealthBad?: boolean;
  /** Danh sách ý tưởng không tải được. */
  conceptsFail?: boolean;
  /** Cảnh 1 có nồi đậy vung (Khói nóng cần mốc). */
  steam?: boolean;
  /** Lưu chữ trả lời báo kèm câu "Chữ số 2: …". */
  overlayWarning?: boolean;
}

/** Bảng phân cảnh giả (5 cảnh, 2 cảnh thiếu, cảnh 2 có một gợi ý 3D chưa dùng). */
export function storyboard() {
  const shot = (index: number, role: string, content: string, over: Record<string, unknown> = {}) => ({
    index, role, source: "library", scene_id: FIXTURE_IDS.scenes[index], keyframe_url: `/api/media/keyframe-${index + 1}`, content, on_screen_text: null, look: null,
    effect: null, transition: "dissolve", duration_ms: 3000, suggestions: [], warnings: [], ...over,
  });
  const shots = [
    shot(0, "hook", "Cận cảnh hơi nóng bốc lên từ bát", { on_screen_text: "Món ngon chờ bạn", duration_ms: 2500 }),
    shot(1, "food", "Thìa đầu tiên được múc lên", { suggestions: [{ kind: "threejs", value: "sparks2", reason: "Nhịp đảo chảo", used: false }] }),
    shot(2, "food", "Khách ăn và cười", { source: "pending", scene_id: null, keyframe_url: null }),
    shot(3, "experience", "Toàn cảnh quán lúc đông khách", { source: "pending", scene_id: null, keyframe_url: null }),
    shot(4, "cta", "Cảnh cuối mời khách ghé quán", { on_screen_text: "Ghé quán nhé", duration_ms: 2500 }),
  ];
  const offers = [
    { action: "upload", label: "Bổ sung clip", note: "Quay hoặc tải thêm clip cho các cảnh thiếu, rồi kiểm kho lại.", needs_confirm: false },
    { action: "animated", label: "Dùng cảnh hoạt hoạ", note: "Miễn phí: tạo clip hoạt hoạ cho từng cảnh thiếu.", needs_confirm: false },
    { action: "flow", label: "Tạo bằng AI Flow", note: "Tốn lượt: chỉ chạy khi bạn đồng ý dùng lượt.", needs_confirm: true },
    { action: "edit_idea", label: "Sửa ý tưởng", note: "Bỏ hoặc đổi các cảnh thiếu trong ý tưởng.", needs_confirm: false },
  ];
  const line = (i: number) => ({ shot_index: i, description: shots[i].content, shot_query: shots[i].content });
  return {
    concept_id: CONCEPT_ID, status: "shortlisted", pillar: "food_craving", format: "story",
    concept_summary: "Ý tưởng thử: món nóng hổi lúc quán đông khách", summary: "Video ngắn giới thiệu quán, mở bằng cảnh hơi nóng.",
    shots, duration_ms: 15000, visual_plan: { font_pack: "p1" }, approved: false, approve_blocked: null, review: null,
    coverage: {
      ok: false,
      covered: [0, 1, 4].map((i) => ({ ...line(i), scene_id: FIXTURE_IDS.scenes[i], score: 0.82 })),
      missing: [2, 3].map((i) => ({ ...line(i), reason: "no_match", best_score: null })),
      unverified_dishes: [],
      offers,
    },
  };
}

export const CONCEPT = {
  id: CONCEPT_ID, summary: "Ý tưởng thử: món nóng hổi lúc quán đông khách", status: "shortlisted", pillar: "food_craving", format: "story",
  created_at: TIME, score: 0.8, shot_count: 5, duration_seconds: 15, coverage_ok: false, coverage_missing: 2, cover_url: null,
};

export function reviewOf(status: string) {
  const approved = status === "approved";
  return {
    id: RENDER_ID, timeline_id: TIMELINE_ID, title: "Video thử cho màn biên tập", status, hook: "Món ngon chờ bạn", caption: "Ghé quán thử nhé",
    hashtags: ["viantest", "mamcom"], preview_url: "/api/media/preview", review_url: "/api/media/review",
    download_url: approved ? "/api/media/download" : null, caption_url: approved ? "/api/media/caption" : null, cover_url: approved ? "/api/media/cover" : null,
    updated_at: TIME, warnings: [], technical: {}, editorial: null, lineage: { clips: [], timeline_id: TIMELINE_ID }, history: [],
    last_error: status === "failed" ? "Máy chưa dựng được video này." : null,
  };
}

/** Các lời gọi /api mà màn Cài đặt, Kho clip, ý tưởng, duyệt, gợi ý 3D, Khói nóng cần thêm (đăng ký sau nên đè mặc định). */
export async function mockMore(page: Page, detail: unknown, renderStatus: string | null, opts: MockOpts): Promise<void> {
  const answer = (pattern: RegExp, body: unknown) =>
    page.route(pattern, (route: Route) => (route.request().method() !== "GET" ? route.fallback() : route.fulfill(json(body))));
  const runningJob = { id: "job-1", kind: "script_write", status: "running", created_at: TIME, updated_at: TIME, attempts: 1, payload: {}, result: null, last_error: null };
  await page.route(/\/api\/jobs(\?.*)?$/, (route: Route) => {
    const running = opts.jobsRunning && new URL(route.request().url()).searchParams.get("status") === "running";
    return route.fulfill(json({ items: running ? [runningJob] : [], total: running ? 1 : 0, limit: 20, offset: 0 }));
  });
  const counts = { queued: 0, running: 0, succeeded: 4, failed: 0 };
  await answer(/\/api\/jobs\/counts(\?.*)?$/, { source_import: counts, source_analyze: counts, source_index: counts });
  await answer(/\/api\/feedback(\?.*)?$/, { items: [], total: 0, limit: 20, offset: 0 });
  await answer(new RegExp(`/api/reviews/${RENDER_ID}(\\?.*)?$`), reviewOf(renderStatus ?? "awaiting_human_review"));
  await answer(/\/api\/settings\/ai\/health(\?.*)?$/, {
    provider: "claude", label: "Claude", experimental: false, supports_images: !opts.aiHealthBad, ok: !opts.aiHealthBad,
    detail: opts.aiHealthBad ? "Không kết nối được Claude. Hãy mở lại ứng dụng Claude rồi thử lại." : "Kết nối tốt.",
    note: opts.aiHealthBad ? "Khi AI không đọc được ảnh, chất lượng chọn cảnh sẽ kém hơn." : null,
  });
  await answer(new RegExp(`/api/timelines/${TIMELINE_ID}/ai-suggestions(\\?.*)?$`), {
    timeline_id: TIMELINE_ID, asked: true, cost_label: "Miễn phí, chạy tại máy", mode: "copy", storyboard_approved: true, script_approved: true, invalidated_renders: [], copy_timeline_id: "copy-timeline-1",
    suggestions: [
      { index: 0, clip_index: 1, scene_id: FIXTURE_IDS.scenes[1], kind: "overlay_3d", effect: "sparks2", label: "Tia lửa theo nhịp đảo", reason: "Cảnh đảo chảo có lửa.", status: "hop", cost_label: "Miễn phí, chạy tại máy" },
      { index: 1, clip_index: 2, kind: "transition_3d", effect: "swirl", label: "Xoáy chuyển cảnh", reason: "Nối sang cảnh bày món.", status: "new", cost_label: "Miễn phí, chạy tại máy" },
    ],
  });
  await answer(new RegExp(`/api/concepts/${CONCEPT_ID}/storyboard(\\?.*)?$`), storyboard());
  await answer(new RegExp(`/api/concepts/${CONCEPT_ID}/coverage(\\?.*)?$`), { concept_id: CONCEPT_ID, status: "shortlisted", has_storyboard: true, coverage: storyboard().coverage });
  await page.route(new RegExp(`/api/concepts/${CONCEPT_ID}/coverage-resolution$`), (route: Route) =>
    route.fulfill(json({ action: "animated", concept_id: CONCEPT_ID, coverage: storyboard().coverage, has_storyboard: true, message: "Đã ghi: dùng cảnh hoạt hoạ cho 2 cảnh thiếu.", shots: [], status: "shortlisted" }))
  );
  await page.route(/\/api\/concepts(\?.*)?$/, (route: Route) =>
    route.request().method() !== "GET"
      ? route.fallback()
      : opts.conceptsFail
        ? route.abort("failed") // mất kết nối: màn nói bằng câu tiếng Việt dự phòng
        : route.fulfill(json([CONCEPT]))
  );
  await page.route(new RegExp(`/api/timelines/${TIMELINE_ID}/overlay-layout$`), (route: Route) =>
    route.fulfill(json({ clips: opts.steam ? [{ clip_index: 0, steam: false, steam_open_ms: null, steam_needs_lid_time: true }] : [] }))
  );
  await page.route(new RegExp(`/api/timelines/${TIMELINE_ID}/overlays$`), (route: Route) => {
    if (route.request().method() !== "PATCH") return route.fallback();
    const body = JSON.parse(route.request().postData() ?? "{}") as { clips?: unknown };
    const warnings = opts.overlayWarning && !body.clips ? ["Chữ số 2: chữ đang xoay 10 độ nên kiểu hiện “Tô nổi” không dựng được, video sẽ dùng kiểu “Hiện dần”."] : [];
    return route.fulfill(json({ timeline: detail, warnings }));
  });
}
