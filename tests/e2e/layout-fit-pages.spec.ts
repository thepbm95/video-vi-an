/**
 * U-polish: các màn TRANG (Cài đặt, Video của tôi, Kho clip) dùng bảng màu nâu v3 và bề rộng tối đa 1100px; màn biên tập toàn màn
 * (cột phải 420px, chế độ Đơn giản gom cụm vào giữa); chữ phụ >= 12px và đủ tương phản. Ảnh chụp ghi vào `U14_SHOTS_DIR` (mặc định test-results/u14).
 * Dữ liệu là GIẢ, mọi lời gọi /api đều bị chặn ở trình duyệt (mocks.ts).
 */
import path from "node:path";
import { test, expect, json } from "./mocks";
import type { Page, Route } from "@playwright/test";
import { GUIDE_SEEN_KEY } from "../../apps/web/src/features/editor/editorText";
import { FIXTURE_IDS, makeEditorTimeline, transitionRulesFixture } from "../../apps/web/src/features/editor/editorFixtures";
import { findTextProblems } from "./textCheck";
import { mockMore, storyboard, type MockOpts } from "./pageMocks";

const SHOTS = process.env.U14_SHOTS_DIR ?? "test-results/u14";
test.use({ viewport: { width: 1440, height: 900 } });

const TIMELINE_ID = FIXTURE_IDS.timeline;
const RENDER_ID = FIXTURE_IDS.render;

function built(renderStatus: string | null) {
  const detail = makeEditorTimeline({ render_id: renderStatus ? RENDER_ID : null, render_status: renderStatus ?? undefined });
  detail.updated_at = "2026-12-10T03:00:00Z";
  detail.data.tracks.audio.voiceover = { enabled: true, script: "Lời đọc thử", voice_profile_id: "voice-2", start_ms: null, max_duration_ms: 8000 };
  return detail;
}

async function mockPages(page: Page, renderStatus: string | null = "awaiting_human_review", opts: MockOpts = {}): Promise<void> {
  const answer = (pattern: RegExp, body: unknown) =>
    page.route(pattern, (route: Route) => (route.request().method() !== "GET" ? route.fallback() : route.fulfill(json(body))));
  const detail = built(renderStatus);
  await answer(new RegExp(`/api/timelines/${TIMELINE_ID}(\\?.*)?$`), detail);
  await answer(new RegExp(`/api/timelines/${TIMELINE_ID}/claims(\\?.*)?$`), [
    { index: 0, text: "Câu thử có tên món 1", kind: "dish_name", dish_name: "Món thử 1", evidence: [], human_review: false, approved: true, blocking: false },
    { index: 1, text: "Câu thử có tên món 2", kind: "dish_name", dish_name: "Món thử 2", evidence: [], human_review: true, approved: false, blocking: true },
  ]);
  await answer(/\/api\/formats\/story\/transitions(\?.*)?$/, {
    format: "story",
    name: "Kể chuyện",
    max_strong: transitionRulesFixture.maxStrong,
    transitions: transitionRulesFixture.softTransitions.map((id) => ({ id, label: id, strong: false })),
  });
  await answer(/\/api\/voices\/samples(\?.*)?$/, []);
  await answer(/\/api\/voices(\?.*)?$/, []);
  await answer(/\/api\/brand\/menu-items(\?.*)?$/, [{ id: "m1", canonical_name: "Món thử", aliases: [], status: "verified" }]);
  await answer(/\/api\/jobs(\?.*)?$/, { items: [], total: 0, limit: 20, offset: 0 });
  await answer(/\/api\/music(\?.*)?$/, []);
  await answer(/\/api\/restaurant-info(\?.*)?$/, { display_name: "Quán thử", branches: [], hotline: "", invite: "", map_upload_id: null, map_url: null, max_card_branches: 2 });
  await answer(/\/api\/settings(\?.*)?$/, {
    editable: [],
    effective: { ai_provider: "claude", ai_provider_label: "Claude", ai_provider_experimental: false },
    overrides: {},
    secrets_configured: {},
  });
  await answer(/\/api\/timelines(\?.*)?$/, { items: [detail], total: 1, limit: 200, offset: 0 });
  await answer(/\/api\/sources(\?.*)?$/, { items: [], total: 0, limit: 50, offset: 0 });
  await mockMore(page, detail, renderStatus, opts);
  // Mẫu hoạt hoạ: lý do khoá là câu thật của máy chủ (sources/animated.py), kết thúc bằng cụm nội bộ "Thiếu ở nguồn".
  const tpl = (id: string, label: string, extra: Record<string, unknown> = {}) => ({ id, label, note: "", needs_dish: false, available: true, reason: null, dishes: [], ...extra });
  await answer(/\/api\/animated\/templates(\?.*)?$/, {
    enabled: true,
    label: "Cảnh hoạt hoạ do máy dựng",
    seconds: [2, 3, 5],
    templates: [
      tpl("dish_title", "Thẻ tên món", { needs_dish: true, dishes: ["Món thử"], note: "Tên món lấy từ thực đơn đã duyệt." }),
      tpl("logo3d", "Logo 3D"),
      tpl("dish_carousel", "Ảnh món bay 3D", { available: false, reason: "Chưa món nào có đủ hai cảnh đã xác nhận đúng món và không dính chữ trong kho: Thiếu ở nguồn." }),
      tpl("price_card", "Thẻ giá", { needs_dish: true, dishes: ["Món thử"] }),
      tpl("place_card", "Thẻ địa chỉ quán", { available: false, reason: "Chưa nhập thông tin nhà hàng trong Cài đặt: Thiếu ở nguồn." }),
      tpl("intro_card", "Thẻ mở đầu"),
    ],
  });
}

async function shot(page: Page, name: string): Promise<void> {
  await page.addStyleTag({ content: "nextjs-portal { display: none !important; }" });
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`) });
}

test.beforeEach(async ({ page }) => {
  await mockPages(page);
});

for (const [slug, url, heading] of [
  ["cai-dat", "/settings", "Cài đặt"],
  ["video-cua-toi", "/videos", "Video của tôi"],
  ["kho-clip", "/sources", "Kho clip"],
] as const) {
  test(`màn trang ${heading}: nền nâu v3, bề rộng <= 1100px, chữ đủ cỡ và tương phản`, async ({ page }) => {
    await page.goto(url);
    await expect(page.getByRole("heading", { name: heading }).first()).toBeVisible();
    await page.waitForLoadState("networkidle");
    const look = await page.evaluate(() => {
      const main = document.querySelector("main") as HTMLElement;
      return { bg: getComputedStyle(document.body).backgroundColor, mainWidth: Math.round(main.getBoundingClientRect().width), overflowX: document.documentElement.scrollWidth - window.innerWidth };
    });
    await shot(page, `page-${slug}`);
    expect(look.bg, "nền trang").toBe("rgb(22, 18, 16)");
    expect(look.mainWidth, "bề rộng vùng nội dung").toBeLessThanOrEqual(1100);
    expect(look.overflowX, "trang cuộn ngang").toBeLessThanOrEqual(0);
    const problems = await findTextProblems(page);
    expect(problems.map((p) => `${p.why}: "${p.text}" ${p.where}`), "chữ quá nhỏ hoặc mờ").toEqual([]);
  });
}

// K4: Cài đặt là trang dài theo thiết kế (nhiều mục cấu hình), nên KHÔNG ép vừa 900px; không có kiểm cuộn dọc cho trang này.
test("màn Cài đặt: ảnh chụp cả trang", async ({ page }) => {
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Cài đặt" }).first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  await page.addStyleTag({ content: "nextjs-portal { display: none !important; }" });
  await page.screenshot({ path: path.join(SHOTS, "page-cai-dat-ca-trang.png"), fullPage: true });
});

async function openEditor(page: Page, tab: string, mode: "Đơn giản" | "Đầy đủ"): Promise<void> {
  await page.addInitScript((key) => window.localStorage.setItem(key, "1"), GUIDE_SEEN_KEY);
  await page.goto(`/edit?timeline=${TIMELINE_ID}&tab=${tab}`);
  const modes = page.getByRole("group", { name: "Chế độ hiển thị" });
  await expect(modes).toBeVisible();
  await modes.getByRole("button", { name: mode }).click();
  await page.waitForLoadState("networkidle");
}

for (const mode of ["Đơn giản", "Đầy đủ"] as const) {
  test(`Lời & chữ (${mode}): cột phải 420px, thanh lưu ghim cuối cột, sửa chữ rồi hiện một nút 'Lưu chữ đã sửa'`, async ({ page }) => {
    await openEditor(page, "chu", mode);
    await page.getByRole("button", { name: "Thêm chữ" }).click();
    const aside = page.getByRole("complementary", { name: "Chữ và lời trên video" });
    await expect(aside).toBeVisible();
    const box = await aside.boundingBox();
    expect(box?.width, "cột phải 420px").toBeGreaterThanOrEqual(419);
    expect(box?.width).toBeLessThanOrEqual(421);
    const save = aside.getByRole("button", { name: "Lưu chữ đã sửa" });
    await expect(save).toBeEnabled();
    const saveBox = await save.boundingBox();
    expect((saveBox?.y ?? 0) + (saveBox?.height ?? 0), "nút lưu nằm trong cột phải, không thò quá đáy").toBeLessThanOrEqual((box?.y ?? 0) + (box?.height ?? 0) + 1);
    await expect(page.getByRole("button", { name: /^Lưu chữ$/ })).toHaveCount(0);
    if (mode === "Đơn giản") {
      const stage = await page.getByTestId("stage").boundingBox();
      const gap = (box?.x ?? 0) - ((stage?.x ?? 0) + (stage?.width ?? 0));
      expect(gap, "khung 9:16 và cột phải gom lại gần nhau (chế độ Đơn giản)").toBeLessThan(120);
      expect(stage?.x ?? 0, "cụm nằm giữa màn, không dính mép trái").toBeGreaterThan(200);
    }
    await shot(page, `editor-chu-sua-${mode === "Đơn giản" ? "don-gian" : "day-du"}`);
    const problems = await findTextProblems(page);
    expect(problems.map((p) => `${p.why}: "${p.text}" ${p.where}`), "chữ quá nhỏ hoặc mờ").toEqual([]);
  });
}

test("Dựng & duyệt khi chưa dựng: chụp màn", async ({ page }) => {
  await page.unroute(/\/api\/timelines\/[^/]+(\?.*)?$/);
  await mockPages(page, null);
  await openEditor(page, "dung", "Đầy đủ");
  await expect(page.getByRole("button", { name: "Dựng video" })).toBeVisible();
  await shot(page, "editor-dung-chua-dung");
  const problems = await findTextProblems(page);
  expect(problems.map((p) => `${p.why}: "${p.text}" ${p.where}`), "chữ quá nhỏ hoặc mờ").toEqual([]);
});

test("Dựng & duyệt: hộp Báo sai có nút đóng ×, Huỷ nhạt hơn, nhắc nhở không tô vàng cảnh báo", async ({ page }) => {
  await openEditor(page, "dung", "Đầy đủ");
  await page.getByRole("button", { name: "Báo sai" }).click();
  const dialog = page.getByRole("dialog", { name: "Báo sai" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Đóng hộp báo sai" })).toBeVisible();
  await shot(page, "editor-bao-sai");
  const problems = await findTextProblems(page);
  expect(problems.map((p) => `${p.why}: "${p.text}" ${p.where}`), "chữ quá nhỏ hoặc mờ").toEqual([]);
  await dialog.getByRole("button", { name: "Đóng hộp báo sai" }).click();
  await expect(dialog).toHaveCount(0);
});

test("Thêm cảnh > Hoạt hoạ: ô mẫu có khung minh hoạ, lý do khoá dễ hiểu (không 'Thiếu ở nguồn'), có nhãn Độ dài", async ({ page }) => {
  await openEditor(page, "canh", "Đầy đủ");
  await page.getByRole("button", { name: "Thêm cảnh vào giữa cảnh 1 và 2" }).click();
  await page.getByRole("button", { name: "Hoạt hoạ" }).click();
  const group = page.getByRole("group", { name: "Mẫu hoạt hoạ" });
  await expect(group).toBeVisible();
  await expect(group.getByRole("button", { name: /Ảnh món bay 3D/ })).toContainText("Cần ít nhất 2 cảnh thật đã xác nhận đúng món và không dính chữ");
  await expect(group.getByRole("button", { name: /Thẻ địa chỉ quán/ })).toContainText("Chưa nhập địa chỉ quán trong Cài đặt");
  await expect(group).not.toContainText("Thiếu ở nguồn");
  await expect(page.getByText("Độ dài", { exact: true })).toBeVisible();
  await expect(page.getByTestId("template-art")).toHaveCount(6);
  await shot(page, "editor-hoat-hoa");
  const problems = await findTextProblems(page);
  expect(problems.map((p) => `${p.why}: "${p.text}" ${p.where}`), "chữ quá nhỏ hoặc mờ").toEqual([]);
});

const noProblems = async (page: Page) => {
  await page.waitForTimeout(400); // chờ các hiệu ứng chuyển màu (transition) xong để đo màu thật
  const problems = await findTextProblems(page);
  expect(problems.map((p) => `${p.why}: "${p.text}" ${p.where}`), "chữ quá nhỏ hoặc mờ").toEqual([]);
};

test("Cài đặt và Kho clip không còn 'not mocked' (Bài học, Tiến độ xử lý clip đã có dữ liệu giả)", async ({ page }) => {
  for (const url of ["/settings", "/sources"]) {
    await page.goto(url);
    await page.waitForLoadState("networkidle");
    await expect(page.getByText("not mocked")).toHaveCount(0);
  }
});

test("Dựng & duyệt: chọn 'Duyệt bản này' thì nút Chốt duyệt là xanh rêu #2F7A4D (đủ tương phản)", async ({ page }) => {
  await openEditor(page, "dung", "Đầy đủ");
  await page.getByRole("button", { name: /Duyệt bản này/ }).click();
  const approve = page.getByRole("button", { name: "Chốt duyệt video này" });
  await expect(approve).toBeVisible();
  await expect(approve).toHaveCSS("background-color", "rgb(47, 122, 77)");
  await shot(page, "editor-dung-chot-duyet");
  await noProblems(page);
});

test("Dựng & duyệt đã duyệt: thẻ Tải về, gợi ý 3D Đã dùng có Gỡ ra, từ khoá có #, Chưa có ảnh bìa ở dòng riêng", async ({ page }) => {
  await mockPages(page, "approved");
  await openEditor(page, "dung", "Đầy đủ");
  await expect(page.getByRole("region", { name: "Tải về" })).toBeVisible();
  await page.getByText("Chú thích đăng bài").click();
  await expect(page.getByText("#viantest")).toBeVisible();
  await expect(page.getByRole("button", { name: "Gỡ ra" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Mở bản mới" })).toBeVisible();
  await shot(page, "editor-dung-da-duyet");
  await noProblems(page);
});

test("Dựng & duyệt báo lỗi khi dựng: khung giữa báo lỗi, thanh đáy 'Chưa có bản dựng' và khoá tải", async ({ page }) => {
  await mockPages(page, "failed");
  await openEditor(page, "dung", "Đầy đủ");
  await expect(page.getByText("Chưa dựng được bản xem thử")).toBeVisible();
  await expect(page.getByText("Chưa có bản dựng", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Tải bản xem thử" })).toBeDisabled();
  await shot(page, "editor-dung-loi-dung");
  await noProblems(page);
});

// Khói nóng đã bị bỏ: cờ NEXT_PUBLIC_STEAM_LID tắt, phần này không hiện nữa.
test.skip("Khói nóng: trước và sau khi đặt mốc vung mở", async ({ page }) => {
  await mockPages(page, "awaiting_human_review", { steam: true });
  await openEditor(page, "canh", "Đầy đủ");
  const section = page.getByRole("region", { name: "Khói nóng của cảnh này" });
  await expect(section).toBeVisible();
  await expect(section.getByText(/Hãy chọn giây vung mở/)).toBeVisible();
  await shot(page, "editor-khoi-nong-truoc");
  await noProblems(page);
  await section.getByRole("button", { name: "Đặt mốc tại đây" }).click();
  await expect(section.getByRole("button", { name: "Đổi mốc tại đây" })).toBeVisible();
  await expect(section.getByRole("button", { name: "Xoá mốc" })).toBeVisible();
  await shot(page, "editor-khoi-nong-sau");
  await noProblems(page);
});

test("Cài đặt: nguồn AI bị khoá khi có việc AI chạy, hộp lỗi kết nối chỉ tô màu tiêu đề", async ({ page }) => {
  await mockPages(page, "awaiting_human_review", { jobsRunning: true, aiHealthBad: true });
  await page.goto("/settings");
  const section = page.getByRole("region", { name: "Nguồn AI viết kịch bản" });
  await expect(section.getByText("AI đang làm việc khác, hãy đổi nguồn sau khi xong.")).toBeVisible();
  await section.getByRole("button", { name: /Kiểm tra kết nối/ }).click();
  await expect(page.getByTestId("ai-health")).toBeVisible();
  await section.scrollIntoViewIfNeeded();
  await page.addStyleTag({ content: "nextjs-portal { display: none !important; }" });
  await section.screenshot({ path: path.join(SHOTS, "settings-nguon-ai-khoa-loi.png") });
  await noProblems(page);
});

test("Chỉnh cảnh: cột trái có gợi ý 3D Đã dùng với ✓ và Gỡ ra, dòng giải thích trên nút Mở bản mới", async ({ page }) => {
  await mockPages(page, "approved");
  await openEditor(page, "canh", "Đầy đủ");
  await expect(page.getByRole("button", { name: "Gỡ ra" })).toBeVisible();
  const line = page.getByText("Đã tạo bản mới có hiệu ứng 3D, bản đã duyệt giữ nguyên.");
  await expect(line).toBeVisible();
  await shot(page, "editor-canh-goi-y-3d");
  await noProblems(page);
});

test("Hộp thiếu cảnh: sau khi bấm Dùng cảnh hoạt hoạ hiện lưới 6 mẫu, ô đang chọn tách màu, nhãn Miễn phí không rớt chữ", async ({ page }) => {
  await page.goto(`/tao?concept=${FIXTURE_IDS.concept}`);
  // Cảnh thiếu của bảng cũng có nút cùng tên (K4-animcover): lấy nút trong nhóm "Cách bổ sung cảnh thiếu".
  const choice = page.getByRole("group", { name: "Cách bổ sung cảnh thiếu" }).getByRole("button", { name: /Dùng cảnh hoạt hoạ/ });
  await expect(choice).toBeVisible();
  await choice.click();
  const grid = page.getByRole("group", { name: "Mẫu hoạt hoạ" });
  await expect(grid).toBeVisible();
  await expect(page.getByTestId("template-art")).toHaveCount(6);
  await expect(choice).toHaveAttribute("aria-pressed", "true");
  await shot(page, "02-dung-canh-hoat-hoa");
  await noProblems(page);
});

/**
 * K4-animcover: cảnh thiếu (pending) của bảng phân cảnh làm được thẻ hoạt hoạ ngay trên hàng. Bảng thử có 1 cảnh pending;
 * bấm Dùng cảnh hoạt hoạ trên hàng đó, chọn Thẻ mở đầu, tạo: trình duyệt gửi board_shot_index của chính cảnh đó, máy chủ (giả)
 * nhận thẻ vào cảnh, bảng đọc lại không còn cảnh thiếu và nút OK mở khoá.
 */
test("K4 cảnh pending: bấm Dùng cảnh hoạt hoạ trên cảnh thiếu, tạo thẻ, bảng duyệt được", async ({ page }) => {
  const base = storyboard();
  const CONCEPT = FIXTURE_IDS.concept;
  const SOURCE = "00000000-0000-4000-8000-0000000000a1";
  const JOB = "00000000-0000-4000-8000-0000000000a2";
  let attached = false;
  let posted: Record<string, unknown> | null = null;
  const covered = { ok: true, covered: [], missing: [], unverified_dishes: [], offers: [] };
  const board = () => ({
    ...base,
    coverage: covered,
    approve_blocked: attached ? null : "Kho clip còn thiếu 1 cảnh của bảng này: cần quay hoặc nhập thêm clip rồi mới duyệt được.",
    shots: base.shots.map((s) => {
      if (s.index === 2) return { ...s, source: "library", scene_id: FIXTURE_IDS.scenes[2], keyframe_url: "/api/media/keyframe-3" };
      if (s.index === 3 && attached) return { ...s, source: "library", scene_id: "scene-card", keyframe_url: "/api/media/keyframe-4" };
      return s;
    }),
  });
  await page.route(new RegExp(`/api/concepts/${CONCEPT}/storyboard(\\?.*)?$`), (route) => route.fulfill(json(board())));
  await page.route(new RegExp(`/api/concepts/${CONCEPT}/coverage(\\?.*)?$`), (route) => route.fulfill(json({ concept_id: CONCEPT, status: "shortlisted", has_storyboard: true, coverage: covered })));
  await page.route(new RegExp(`/api/concepts/${CONCEPT}/recheck$`), (route) => {
    attached = true;
    return route.fulfill(json({ concept_id: CONCEPT, status: "shortlisted", has_storyboard: true, coverage: covered }));
  });
  await page.route(/\/api\/animated\/scenes$/, (route) => {
    posted = JSON.parse(route.request().postData() ?? "{}") as Record<string, unknown>;
    return route.fulfill(json({ id: JOB, kind: "source_import", status: "queued", attempt: 0, max_attempts: 3, created_at: "2026-12-10T09:00:00Z" }, 202));
  });
  await page.route(new RegExp(`/api/jobs/${JOB}$`), (route) =>
    route.fulfill(json({ id: JOB, kind: "source_import", status: "succeeded", attempt: 1, max_attempts: 3, created_at: "2026-12-10T09:00:00Z", result: { source_id: SOURCE } }))
  );
  await page.route(new RegExp(`/api/sources/${SOURCE}$`), (route) =>
    route.fulfill(json({ id: SOURCE, import_status: "indexed", scene_count: 1, scenes: [{ id: "scene-card", blocked: false, start_ms: 0, end_ms: 3000, keyframe_urls: [] }] }))
  );

  await page.goto(`/tao?concept=${CONCEPT}`);
  const pendingRow = page.locator('[data-row="3"]');
  await expect(pendingRow).toBeVisible();
  // Ý tưởng thử đã có kịch bản nên chân bảng hiện "Mở màn biên tập"; việc duyệt được thể hiện bằng số cảnh thiếu về 0.
  const missingNote = page.getByText(/1 cảnh thiếu/);
  await expect(missingNote).toBeVisible();
  await expect(pendingRow).toHaveAttribute("data-missing", "true");
  // Kiểm kho của ý báo đủ nhưng bảng còn cảnh pending: khối cảnh báo (không xanh "Đủ cảnh").
  await expect(page.getByRole("heading", { name: "Còn 1 cảnh chưa có clip" })).toBeVisible();
  await expect(page.getByText(/Đủ cảnh, kho có đủ/)).toHaveCount(0);
  await pendingRow.getByRole("button", { name: "Dùng cảnh hoạt hoạ" }).click();
  await expect(page.getByRole("group", { name: "Mẫu hoạt hoạ" })).toBeVisible();
  await page.getByRole("button", { name: /Thẻ mở đầu/ }).click();
  await pendingRow.scrollIntoViewIfNeeded();
  await shot(page, "K4-hoat-hoa-pending");
  await noProblems(page);
  await page.getByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" }).click();
  await expect(missingNote).toHaveCount(0, { timeout: 20000 });
  await expect(pendingRow).not.toHaveAttribute("data-missing", "true");
  await expect(page.getByRole("heading", { name: "Còn 1 cảnh chưa có clip" })).toHaveCount(0);
  await expect(page.getByText(/Đủ cảnh, kho có đủ/)).toBeVisible(); // hết pending thì xanh trở lại
  expect(posted).toMatchObject({ template: "intro_card", concept_id: CONCEPT, board_shot_index: 3 });
  expect(posted).not.toHaveProperty("shot_index");
  await expect(pendingRow.getByRole("button", { name: "Dùng cảnh hoạt hoạ" })).toHaveCount(0);
  await shot(page, "K4-hoat-hoa-pending-sau");
});

test("Lời & chữ: lưu chữ có câu báo của máy chủ thì hiện “trích nội dung” · cảnh N, tách dòng riêng", async ({ page }) => {
  await mockPages(page, "awaiting_human_review", { overlayWarning: true });
  await openEditor(page, "chu", "Đầy đủ");
  await page.getByRole("button", { name: /^Chữ trên cảnh/ }).click();
  await page.getByRole("textbox", { name: "Nội dung" }).fill("Nóng hổi từng thìa nhé");
  await page.getByRole("button", { name: "Lưu chữ đã sửa" }).click();
  await expect(page.getByText("Đã lưu chữ lên video.")).toBeVisible();
  await expect(page.getByText(/“Nóng hổi từng thìa” · cảnh 2: chữ đang xoay/)).toBeVisible();
  await shot(page, "editor-chu-canh-bao-sau-luu");
  await noProblems(page);
});

test("Tạo video: lỗi tải ý tưởng chỉ hiện một khối báo lỗi", async ({ page }) => {
  await mockPages(page, "awaiting_human_review", { conceptsFail: true });
  await page.goto("/tao");
  await expect(page.getByRole("alert").first()).toBeVisible();
  await expect(page.getByText(/Chưa có ý tưởng/)).toHaveCount(0);
  await shot(page, "01-tao-video-loi-tai");
  await noProblems(page);
});

/**
 * K4: các màn trang và màn dựng phải vừa một màn hình 1440x900, không cuộn dọc (`scrollHeight <= innerHeight`).
 * Ảnh chụp ghi trước khi đo để lỗi vẫn có ảnh xem.
 */
async function noVerticalScroll(page: Page, shot: string): Promise<void> {
  await page.waitForLoadState("networkidle");
  await page.addStyleTag({ content: "nextjs-portal { display: none !important; }" });
  await page.screenshot({ path: path.join(SHOTS, `${shot}.png`) });
  const box = await page.evaluate(() => ({
    scrollHeight: (document.scrollingElement ?? document.documentElement).scrollHeight,
    innerHeight: window.innerHeight,
  }));
  expect(box.scrollHeight, `${shot}: trang cuộn dọc (${box.scrollHeight} > ${box.innerHeight})`).toBeLessThanOrEqual(box.innerHeight);
}

test("K4 Kho clip trống: không cuộn dọc ở 1440x900", async ({ page }) => {
  await page.goto("/sources");
  await expect(page.getByRole("heading", { name: "Kho clip" }).first()).toBeVisible();
  await expect(page.getByText("Kho clip nguồn đang trống")).toBeVisible();
  await noVerticalScroll(page, "k4-kho-clip-trong");
});

test("K4 Kho clip có clip: không cuộn dọc ở 1440x900", async ({ page }) => {
  await page.unroute(/\/api\/sources(\?.*)?$/);
  const base = { platform: "local", platform_video_id: null, url: null, media_url: null, duration_ms: 30000, source_quality: "1080p", scene_count: 0, published_at: null, last_error: null };
  const items = [
    { ...base, id: "k4-src-1", caption: "Món phở bò thố đá sôi sùng sục gia truyền", import_status: "eligible", scene_count: 5, created_at: "2026-10-25T10:00:00Z" },
    { ...base, id: "k4-src-2", caption: "Bí quyết pha nước mắm chấm nem chuẩn vị Hà Thành", import_status: "analyzing", created_at: "2026-10-26T14:30:00Z" },
    { ...base, id: "k4-src-3", caption: "Góc quay quầy bếp mở đón khách cuối tuần", import_status: "failed", last_error: "Lỗi định dạng codec video không hợp lệ", created_at: "2026-10-27T09:15:00Z" },
  ];
  await page.route(/\/api\/sources(\?.*)?$/, (route: Route) =>
    route.request().method() !== "GET" ? route.fallback() : route.fulfill(json({ items, total: items.length, limit: 50, offset: 0 })),
  );
  await page.goto("/sources");
  await expect(page.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeVisible();
  await noVerticalScroll(page, "k4-kho-clip-co-clip");
});

test("K4 Video của tôi: không cuộn dọc ở 1440x900", async ({ page }) => {
  await page.goto("/videos");
  await expect(page.getByRole("heading", { name: "Video của tôi" }).first()).toBeVisible();
  await noVerticalScroll(page, "k4-video-cua-toi");
});

for (const mode of ["Đơn giản", "Đầy đủ"] as const) {
  const slug = mode === "Đơn giản" ? "don-gian" : "day-du";
  test(`K4 Dựng & duyệt đã duyệt (${mode}): không cuộn dọc ở 1440x900`, async ({ page }) => {
    await mockPages(page, "approved");
    await openEditor(page, "dung", mode);
    await expect(page.getByRole("region", { name: "Tải về" })).toBeVisible();
    await noVerticalScroll(page, `k4-dung-da-duyet-${slug}`);
  });

  test(`K4 Dựng & duyệt lỗi dựng (${mode}): không cuộn dọc ở 1440x900`, async ({ page }) => {
    await mockPages(page, "failed");
    await openEditor(page, "dung", mode);
    await expect(page.getByText("Chưa dựng được bản xem thử")).toBeVisible();
    await noVerticalScroll(page, `k4-dung-loi-dung-${slug}`);
  });
}
