/**
 * U14: các màn chính của studio phải vừa đúng một màn hình 1440x900, không cuộn trang (`scrollHeight <= innerHeight`).
 * Chạy: `pnpm e2e` (trong apps/web). Ảnh chụp từng màn ghi vào `U14_SHOTS_DIR` (mặc định `test-results/u14`).
 *
 * Dữ liệu là GIẢ (bộ giả `editorFixtures` + vài câu trả lời dựng tay), mọi lời gọi /api đều bị chặn ở trình duyệt:
 * không chạm máy chủ hay cơ sở dữ liệu thật. Lần đầu vào màn biên tập thẻ hướng dẫn còn hiện (bộ nhớ trình duyệt trống),
 * đây là trường hợp chật nhất nên kiểm luôn ở trạng thái đó.
 */
import path from "node:path";
import { test, expect, json } from "./mocks";
import type { Page, Route } from "@playwright/test";
import { GUIDE_SEEN_KEY } from "../../apps/web/src/features/editor/editorText";
import { FIXTURE_IDS, makeEditorTimeline, transitionRulesFixture } from "../../apps/web/src/features/editor/editorFixtures";
import { findTextProblems } from "./textCheck";

const SHOTS = process.env.U14_SHOTS_DIR ?? "test-results/u14";
const VIEWPORT = { width: 1440, height: 900 };
const TIMELINE_ID = FIXTURE_IDS.timeline;
const RENDER_ID = FIXTURE_IDS.render;
const CONCEPT_ID = FIXTURE_IDS.concept;
const TIME = "2026-12-10T09:00:00Z";

/** Kịch bản giả đã dựng xong, chờ người duyệt, có lời đọc (để màn "Dựng & duyệt" có đủ ba cột). */
function builtTimeline() {
  const detail = makeEditorTimeline({ render_id: RENDER_ID, render_status: "awaiting_human_review" });
  detail.data.tracks.audio.voiceover = { enabled: true, script: "Lời đọc thử", voice_profile_id: "voice-2", start_ms: null, max_duration_ms: 8000 };
  return detail;
}

const claims = [
  { index: 0, text: "Câu thử có tên món 1", kind: "dish_name", dish_name: "Món thử 1", evidence: [], human_review: false, approved: true, blocking: false },
  { index: 1, text: "Câu thử có tên món 2", kind: "dish_name", dish_name: "Món thử 2", evidence: [], human_review: true, approved: false, blocking: true },
];

const voices = [
  { id: "voice-1", display_name: "Giọng thử 1", active: true, has_sample: true, sample_url: "/api/media/sample-1", language: "vi", provider: "gemini", voice: "thu-1" },
  { id: "voice-2", display_name: "Giọng thử 2", active: true, has_sample: true, sample_url: "/api/media/sample-2", language: "vi", provider: "gemini", voice: "thu-2" },
];

const review = {
  id: RENDER_ID,
  timeline_id: TIMELINE_ID,
  title: "Video thử cho màn biên tập",
  status: "awaiting_human_review",
  hook: "Món ngon chờ bạn",
  caption: "Ghé quán thử nhé",
  hashtags: ["#viantest"],
  preview_url: "/api/media/preview",
  review_url: "/api/media/review",
  download_url: null,
  caption_url: null,
  cover_url: null,
  updated_at: TIME,
  warnings: [],
  technical: {},
  editorial: null,
  lineage: { clips: [], timeline_id: TIMELINE_ID },
  history: [],
  last_error: null,
};

const concept = {
  id: CONCEPT_ID,
  summary: "Ý tưởng thử: món nóng hổi lúc quán đông khách",
  status: "shortlisted",
  pillar: "food_craving",
  format: "story",
  created_at: TIME,
  score: 0.8,
  shot_count: 5,
  duration_seconds: 15,
  coverage_ok: false,
  coverage_missing: 2,
  cover_url: null,
};

/**
 * Bảng phân cảnh giả đúng kiểu API (`StoryboardOut`): 5 cảnh; `covered=false` thì 2 cảnh chưa có trong kho (kèm khung đề nghị
 * bổ sung). Bộ giả `makeStoryboardMissing` của editorFixtures cũ hơn API (thiếu index / suggestions / warnings, `review: []`)
 * nên không dùng ở đây.
 */
function storyboard(covered: boolean) {
  const shot = (index: number, role: string, content: string, over: Record<string, unknown> = {}) => ({
    index,
    role,
    source: "library",
    scene_id: FIXTURE_IDS.scenes[index],
    keyframe_url: `/api/media/keyframe-${index + 1}`,
    content,
    on_screen_text: null,
    look: null,
    effect: null,
    transition: "dissolve",
    duration_ms: 3000,
    suggestions: [],
    warnings: [],
    ...over,
  });
  const absent = covered ? {} : { source: "pending", scene_id: null, keyframe_url: null };
  const shots = [
    shot(0, "hook", "Cận cảnh hơi nóng bốc lên từ bát", { on_screen_text: "Món ngon chờ bạn", duration_ms: 2500 }),
    shot(1, "food", "Thìa đầu tiên được múc lên", { effect: "push_in", duration_ms: 3500 }),
    shot(2, "food", "Khách ăn và cười", { ...absent, duration_ms: 3500 }),
    shot(3, "experience", "Toàn cảnh quán lúc đông khách", { ...absent, transition: "cut" }),
    shot(4, "cta", "Cảnh cuối mời khách ghé quán", { on_screen_text: "Ghé quán nhé", transition: "cut", duration_ms: 2500 }),
  ];
  const offers = [
    { action: "upload", label: "Bổ sung clip", note: "Quay hoặc tải thêm clip cho các cảnh thiếu, rồi kiểm kho lại.", needs_confirm: false },
    { action: "animated", label: "Dùng cảnh hoạt hoạ", note: "Miễn phí: tạo clip hoạt hoạ cho từng cảnh thiếu.", needs_confirm: false },
    { action: "flow", label: "Tạo bằng AI Flow", note: "Tốn lượt: chỉ chạy khi bạn đồng ý dùng lượt.", needs_confirm: true },
    { action: "edit_idea", label: "Sửa ý tưởng", note: "Bỏ hoặc đổi các cảnh thiếu trong ý tưởng.", needs_confirm: false },
  ];
  const line = (i: number) => ({ shot_index: i, description: shots[i].content, shot_query: shots[i].content });
  return {
    concept_id: CONCEPT_ID,
    status: "shortlisted",
    pillar: "food_craving",
    format: "story",
    concept_summary: concept.summary,
    summary: "Video ngắn giới thiệu quán, mở bằng cảnh hơi nóng.",
    shots,
    duration_ms: shots.reduce((sum, item) => sum + item.duration_ms, 0),
    visual_plan: null,
    coverage: {
      ok: covered,
      covered: (covered ? [0, 1, 2, 3, 4] : [0, 1, 4]).map((i) => ({ ...line(i), scene_id: FIXTURE_IDS.scenes[i], score: 0.82 })),
      missing: (covered ? [] : [2, 3]).map((i) => ({ ...line(i), reason: "no_match", best_score: null })),
      unverified_dishes: [],
      offers: covered ? [] : offers,
    },
    approved: false,
    approve_blocked: null,
    review: null,
  };
}

/** 1 điểm ảnh, để ảnh cảnh trong màn có hình thay vì ảnh vỡ. */
const PIXEL = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");

/** Bảng phân cảnh nào được trả cho ý tưởng: thiếu cảnh hay đủ cảnh (test đổi giữa chừng). */
const boardState = new WeakMap<Page, { covered: boolean }>();

/** Trả lời các lời gọi /api mà các màn dưới đây cần; thứ gì không có ở đây rơi xuống 404 "chưa giả" của mocks.ts. */
async function mockStudio(page: Page): Promise<void> {
  const state = { covered: false };
  boardState.set(page, state);
  const answer = (pattern: RegExp, body: unknown) =>
    page.route(pattern, (route: Route) => {
      if (route.request().method() !== "GET") return route.fallback();
      return route.fulfill(json(typeof body === "function" ? (body as () => unknown)() : body));
    });
  await page.route(/\/api\/media\/keyframe-/, (route: Route) => route.fulfill({ status: 200, contentType: "image/png", body: PIXEL }));
  await answer(new RegExp(`/api/timelines/${TIMELINE_ID}(\\?.*)?$`), builtTimeline());
  await answer(new RegExp(`/api/timelines/${TIMELINE_ID}/claims(\\?.*)?$`), claims);
  await answer(new RegExp(`/api/reviews/${RENDER_ID}(\\?.*)?$`), review);
  await answer(/\/api\/formats\/story\/transitions(\?.*)?$/, {
    format: "story",
    name: "Kể chuyện",
    max_strong: transitionRulesFixture.maxStrong,
    transitions: [
      ...transitionRulesFixture.softTransitions.map((id) => ({ id, label: id, strong: false })),
      { id: "zoom", label: "zoom", strong: true },
      { id: "whip", label: "whip", strong: true },
    ],
  });
  await answer(/\/api\/voices\/samples(\?.*)?$/, voices);
  await answer(/\/api\/brand\/menu-items(\?.*)?$/, [{ id: "m1", canonical_name: "Món thử", aliases: [], status: "verified" }]);
  await answer(/\/api\/jobs(\?.*)?$/, { items: [], total: 0, limit: 20, offset: 0 });
  await answer(/\/api\/concepts(\?.*)?$/, [concept]);
  await answer(/\/api\/timelines(\?.*)?$/, { items: [], total: 0, limit: 200, offset: 0 });
  await answer(new RegExp(`/api/concepts/${CONCEPT_ID}/storyboard(\\?.*)?$`), () => storyboard(state.covered));
  await answer(new RegExp(`/api/concepts/${CONCEPT_ID}/coverage(\\?.*)?$`), () => ({
    concept_id: CONCEPT_ID,
    status: "shortlisted",
    has_storyboard: true,
    coverage: storyboard(state.covered).coverage,
  }));
}

/** Chờ màn dựng xong, đo trang có cuộn không rồi chụp ảnh (chụp trước khi kiểm để lỗi vẫn có ảnh xem). */
async function checkFits(page: Page, shot: string, ready: () => Promise<unknown>): Promise<void> {
  await ready();
  const box = await page.evaluate(() => {
    const el = document.scrollingElement ?? document.documentElement;
    // Phần tử thò quá đáy mà vẫn làm trang cuộn: bị cắt bởi khung cha có `overflow` thì không tính, trừ phần tử định vị tuyệt đối
    // (khung cha không định vị thì không cắt được nó). Để báo lỗi chỉ ra chỗ gây cuộn.
    const clipped = (node: Element): boolean => {
      const absolute = getComputedStyle(node).position === "absolute";
      for (let up = node.parentElement; up && up !== document.body; up = up.parentElement) {
        const style = getComputedStyle(up);
        if (style.position === "fixed") return true;
        if (style.overflowY !== "visible" && (!absolute || style.position !== "static")) return true;
      }
      return false;
    };
    const spill = [...document.body.querySelectorAll("*")]
      .filter((node) => {
        const rect = node.getBoundingClientRect();
        return rect.height > 0 && rect.bottom > window.innerHeight + 1 && getComputedStyle(node).position !== "fixed" && !clipped(node);
      })
      .slice(0, 5)
      .map((node) => `<${node.tagName.toLowerCase()} class="${String(node.getAttribute("class")).slice(0, 80)}"> bottom=${Math.round(node.getBoundingClientRect().bottom)}`);
    // Khung có thanh cuộn riêng mà nội dung dài hơn khung: không làm trang cuộn nên không tính lỗi, chỉ ghi lại để người xem ảnh biết.
    const inner = [...document.querySelectorAll("main, aside, section, div")]
      .filter((node) => ["auto", "scroll"].includes(getComputedStyle(node).overflowY) && node.scrollHeight > node.clientHeight + 1)
      .map((node) => `${node.tagName.toLowerCase()}${node.getAttribute("aria-label") ? ` "${node.getAttribute("aria-label")}"` : ""} ${node.scrollHeight}/${node.clientHeight}px`);
    return { inner, scrollHeight: el.scrollHeight, scrollWidth: el.scrollWidth, innerHeight: window.innerHeight, innerWidth: window.innerWidth, spill };
  });
  if (box.inner.length > 0) test.info().annotations.push({ type: "cuộn trong khung", description: `${shot}: ${box.inner.join("; ")}` });
  // Chấm tròn "N" của máy chủ dev (chỉ có ở `next dev`) che góc ảnh: ẩn đi cho ảnh sạch.
  await page.addStyleTag({ content: "nextjs-portal { display: none !important; }" });
  await page.screenshot({ path: path.join(SHOTS, `${shot}.png`) });
  expect(box.scrollHeight, `${shot}: trang cuộn dọc (${box.scrollHeight} > ${box.innerHeight}); thò quá đáy: ${box.spill.join(" | ") || "không thấy"}`).toBeLessThanOrEqual(box.innerHeight);
  expect(box.scrollWidth, `${shot}: trang cuộn ngang (${box.scrollWidth} > ${box.innerWidth})`).toBeLessThanOrEqual(box.innerWidth);
  // Chữ phụ cỡ từ 12px và tương phản >= 4.5:1 (U-polish mục 1).
  const problems = await findTextProblems(page);
  expect(problems.map((p) => `${p.why}: "${p.text}" ${p.where}`), `${shot}: chữ quá nhỏ hoặc mờ`).toEqual([]);
}

/**
 * U14-fit: khung video 9:16 (khung xem, sân khấu chữ, video bản thử) phải nằm trọn trong vùng thân: đáy khung (và phần đi kèm
 * bên dưới: nút "Vùng an toàn", nút phát) không thấp hơn đỉnh dải cảnh, đỉnh khung không cao hơn đỉnh thân.
 * Khung nhận ra bằng tỉ lệ rộng/cao ~9:16 và cao từ 150px (ảnh nhỏ trong dải cảnh bị loại vì ở ngoài thân).
 */
async function checkFrameInBody(page: Page, shot: string, requireFrame: boolean): Promise<void> {
  const found = await page.evaluate(() => {
    const strip = document.querySelector('section[aria-label="Các cảnh"]');
    const body = document.querySelector("main");
    if (!body) return { missing: true as const };
    const bodyRect = body.getBoundingClientRect();
    // Màn "Dựng & duyệt" có khung riêng, không có dải cảnh: giới hạn là đáy thân.
    const stripTop = strip ? strip.getBoundingClientRect().top : bodyRect.bottom;
    const visible = (node: Element) => {
      const rect = node.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0 && getComputedStyle(node).visibility !== "hidden";
    };
    const frames = [...body.querySelectorAll("div, video, img, p")]
      .filter((node) => {
        const rect = node.getBoundingClientRect();
        return visible(node) && rect.height >= 150 && Math.abs(rect.width / rect.height - 9 / 16) < 0.012;
      })
      // chỉ giữ khung ngoài cùng (con của khung đã là khung thì bỏ)
      .filter((node, _i, all) => !all.some((other) => other !== node && other.contains(node)))
      .map((node) => {
        const rect = node.getBoundingClientRect();
        return { name: `<${node.tagName.toLowerCase()}>`, top: Math.round(rect.top), bottom: Math.round(rect.bottom), width: Math.round(rect.width), height: Math.round(rect.height) };
      });
    // Phần đi kèm dưới khung: nút "Vùng an toàn" (sân khấu chữ), nút Phát/Tạm dừng (xem video).
    const under = [...body.querySelectorAll("button")]
      .filter((node) => visible(node) && /^(Vùng an toàn|Phát|Tạm dừng)$/.test(node.getAttribute("aria-label") ?? node.textContent?.trim() ?? ""))
      .map((node) => ({ name: node.getAttribute("aria-label") ?? node.textContent?.trim() ?? "", bottom: Math.round(node.getBoundingClientRect().bottom) }));
    return { missing: false as const, stripTop: Math.round(stripTop), bodyTop: Math.round(bodyRect.top), frames, under };
  });
  expect(found.missing, `${shot}: không thấy thân của màn`).toBe(false);
  if (found.missing) return;
  if (requireFrame) expect(found.frames.length, `${shot}: không thấy khung video 9:16`).toBeGreaterThan(0);
  for (const frame of found.frames) {
    expect(frame.bottom, `${shot}: khung ${frame.name} ${frame.width}x${frame.height} thò quá đỉnh dải cảnh / đáy thân (đáy ${frame.bottom} > ${found.stripTop})`).toBeLessThanOrEqual(found.stripTop);
    expect(frame.top, `${shot}: khung ${frame.name} cao hơn đỉnh thân (${frame.top} < ${found.bodyTop})`).toBeGreaterThanOrEqual(found.bodyTop);
  }
  for (const item of found.under) {
    expect(item.bottom, `${shot}: "${item.name}" thò quá đỉnh dải cảnh (đáy ${item.bottom} > ${found.stripTop})`).toBeLessThanOrEqual(found.stripTop);
  }
}

test.use({ viewport: VIEWPORT });

const pageErrors = new WeakMap<Page, string[]>();

test.beforeEach(async ({ page }) => {
  const errors: string[] = [];
  pageErrors.set(page, errors);
  page.on("pageerror", (error) => errors.push(error.message));
  await mockStudio(page);
});

test.afterEach(async ({ page }) => {
  // Màn vỡ (lỗi trong trình duyệt) thì không còn gì để đo: nói rõ lỗi thay vì chỉ báo "không thấy nút".
  expect(pageErrors.get(page) ?? [], "lỗi chạy trong trình duyệt").toEqual([]);
});

test("màn Tạo video và bảng phân cảnh vừa một màn hình", async ({ page }) => {
  await page.goto("/tao");
  await checkFits(page, "01-tao-video", async () => {
    await expect(page.getByText(concept.summary).first()).toBeVisible();
  });

  const boardReady = async () => {
    await expect(page.getByRole("list", { name: "Các cảnh của ý tưởng" })).toBeVisible();
    await page.waitForLoadState("networkidle");
  };
  await page.goto(`/tao?concept=${CONCEPT_ID}`);
  await checkFits(page, "02-bang-phan-canh-thieu-canh", boardReady);

  boardState.get(page)!.covered = true;
  await page.reload();
  await checkFits(page, "03-bang-phan-canh-du-canh", boardReady);
});

const VIEWS = [
  { slug: "canh", tab: "Chỉnh cảnh" },
  { slug: "chu", tab: "Lời & chữ" },
  { slug: "xem", tab: "Xem & góp ý" },
  { slug: "ai-bao", tab: "AI báo" },
  { slug: "dung", tab: "Dựng & duyệt" },
] as const;

const MODES = [
  { slug: "don-gian", label: "Đơn giản" },
  { slug: "day-du", label: "Đầy đủ" },
] as const;

/** Màn nào chắc chắn có khung video 9:16 (các màn còn lại: nếu có khung thì cũng phải nằm trọn). */
const HAS_FRAME = new Set<string>(["chu", "xem"]);

for (const [index, view] of VIEWS.entries()) {
  for (const mode of MODES) {
    for (const guide of [true, false]) {
      const note = guide ? "" : " (đã tắt thẻ hướng dẫn)";
      test(`editor "${view.tab}" chế độ ${mode.label}${note} vừa một màn hình, khung video nằm trọn trong thân`, async ({ page }) => {
        if (!guide) await page.addInitScript((key) => window.localStorage.setItem(key, "1"), GUIDE_SEEN_KEY);
        await page.goto(`/edit?timeline=${TIMELINE_ID}&tab=${view.slug}`);
        const shot = `editor-${index + 1}-${view.slug}-${mode.slug}${guide ? "" : "-khong-the"}`;
        await checkFits(page, shot, async () => {
          const modes = page.getByRole("group", { name: "Chế độ hiển thị" });
          await expect(modes).toBeVisible();
          await modes.getByRole("button", { name: mode.label }).click();
          await expect(modes.getByRole("button", { name: mode.label })).toHaveAttribute("aria-pressed", "true");
          await expect(page.getByRole("group", { name: "Màn biên tập" }).getByRole("button", { name: view.tab })).toHaveAttribute("aria-pressed", "true");
          // Thẻ hướng dẫn lần đầu còn hiện (guide=true): trường hợp chật nhất; tắt rồi thì không còn.
          if (guide) await expect(page.getByLabel("Hướng dẫn lần đầu")).toBeVisible();
          else await expect(page.getByLabel("Hướng dẫn lần đầu")).toHaveCount(0);
          await page.waitForLoadState("networkidle");
        });
        await checkFrameInBody(page, shot, HAS_FRAME.has(view.slug));
      });
    }
  }
}

/**
 * K4-endcard: công tắc "Thẻ kết" ở màn "Lời & chữ": không làm trang cuộn (cả khi chưa có thông tin quán: lời nhắc thêm một dòng).
 * Ảnh chụp ghi vào `K4_SHOTS_DIR` (tên K4-the-ket-*.png).
 */
const K4_SHOTS = process.env.K4_SHOTS_DIR ?? "test-results/k4";

for (const saved of [false, true]) {
  test(`editor "Lời & chữ": công tắc thẻ kết ${saved ? "có" : "chưa có"} thông tin quán, vừa một màn hình`, async ({ page }) => {
    await page.addInitScript((key) => window.localStorage.setItem(key, "1"), GUIDE_SEEN_KEY);
    await page.route(/\/api\/restaurant-info(\?.*)?$/, (route) =>
      route.fulfill(json({ saved, display_name: saved ? "Nhà hàng Vị An" : "", branches: [], hotline: null, invite: null, map_upload_id: null, map_url: null, max_card_branches: 2 }))
    );
    let sent: unknown = null;
    await page.route(new RegExp(`/api/timelines/${TIMELINE_ID}/edit(\\?.*)?$`), (route) => {
      if (route.request().method() !== "PATCH") return route.fallback();
      sent = route.request().postDataJSON();
      const next = builtTimeline();
      (next.data as { end_card?: boolean }).end_card = true;
      return route.fulfill(json({ timeline: next, fixes: [], claim_changes: [], invalidated_renders: [], events: 1, event_ids: [] }));
    });
    await page.goto(`/edit?timeline=${TIMELINE_ID}&tab=chu`);
    const toggle = page.getByRole("switch", { name: "Bật thẻ kết" });
    await expect(toggle).toBeVisible();
    if (saved) await expect(toggle).toBeEnabled();
    else {
      await expect(toggle).toBeDisabled();
      await expect(page.getByRole("link", { name: "Thêm thông tin quán trong Cài đặt" })).toBeVisible();
    }
    await page.waitForLoadState("networkidle");
    await page.addStyleTag({ content: "nextjs-portal { display: none !important; }" });
    const tag = saved ? "co-thong-tin" : "chua-co-thong-tin";
    await page.screenshot({ path: path.join(K4_SHOTS, `K4-the-ket-${tag}.png`) });
    if (saved) {
      await toggle.click();
      await expect(page.getByText("Đã lưu. Cần dựng lại để thấy thay đổi trong video.")).toBeVisible();
      await expect(toggle).toHaveAttribute("aria-checked", "true");
      expect(sent).toEqual({ ops: [{ op: "set_end_card", enabled: true }] });
      await page.waitForTimeout(500); // chờ công tắc trượt xong
      await page.screenshot({ path: path.join(K4_SHOTS, "K4-the-ket-da-bat.png") });
    }
    const box = await page.evaluate(() => {
      const el = document.scrollingElement ?? document.documentElement;
      return { scrollHeight: el.scrollHeight, innerHeight: window.innerHeight };
    });
    expect(box.scrollHeight, "trang cuộn dọc khi có công tắc thẻ kết").toBeLessThanOrEqual(box.innerHeight);
    const problems = await findTextProblems(page);
    expect(problems.map((p) => `${p.why}: "${p.text}" ${p.where}`), "chữ quá nhỏ hoặc mờ").toEqual([]);
  });
}
