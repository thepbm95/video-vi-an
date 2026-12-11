import { test, expect, json } from "./mocks";

// Desktop only (the studio runs on the restaurant PC).
test.use({ viewport: { width: 1280, height: 800 } });

const created = "2026-11-07T03:00:00Z";
const EMPTY = {
  saved: false,
  display_name: "",
  branches: [],
  hotline: null,
  invite: null,
  map_upload_id: null,
  map_url: null,
  updated_by: null,
  updated_at: null,
  max_card_branches: 2,
};

test("Cài đặt > Thông tin nhà hàng: nhập, xem trước, lưu", async ({ page }) => {
  let saved: unknown = null;
  await page.route(/\/api\/settings(\?.*)?$/, (r) => r.fulfill(json({ effective: {}, overrides: {}, editable: [], secrets_configured: {} })));
  await page.route(/\/api\/music(\?.*)?$/, (r) => r.fulfill(json([])));
  await page.route(/\/api\/brand\/snapshots(\?.*)?$/, (r) => r.fulfill(json({ items: [], total: 0, limit: 10, offset: 0 })));
  await page.route(/\/api\/restaurant-info(\?.*)?$/, (r) => {
    if (r.request().method() === "PUT") {
      saved = r.request().postDataJSON();
      return r.fulfill(json({ ...EMPTY, ...(saved as object), saved: true, updated_by: "Bếp Trưởng Vị An", updated_at: created }));
    }
    return r.fulfill(json(EMPTY));
  });

  await page.goto("/settings");
  const section = page.getByRole("region", { name: "Thông tin nhà hàng" });
  await expect(section.getByText("Chưa nhập thông tin: video sẽ không có thẻ kết thúc.")).toBeVisible();
  await section.getByLabel("Tên hiển thị").fill("Nhà hàng Vị An");
  await section.getByLabel("Tên cơ sở 1").fill("Cơ sở 1");
  await section.getByLabel("Địa chỉ cơ sở 1").fill("12 Phố Huế, Hà Nội");
  await section.getByLabel(/Hotline/).fill("0912 345 678");
  await expect(section.getByTestId("end-card-preview").getByText("Cơ sở 1: 12 Phố Huế, Hà Nội")).toBeVisible();
  await section.getByRole("button", { name: "Lưu" }).click();
  await expect(section.getByText("Đã lưu thông tin nhà hàng.")).toBeVisible();
  expect(saved).toEqual({
    display_name: "Nhà hàng Vị An",
    branches: [{ name: "Cơ sở 1", address: "12 Phố Huế, Hà Nội" }],
    hotline: "0912 345 678",
    invite: null,
    map_upload_id: null,
  });
});

test("bước ③: dải cảnh ghi hiệu ứng bằng lời thường và có thẻ kết thúc", async ({ page }) => {
  const summary = {
    id: "tl-001",
    concept_id: "concept-1",
    script_id: "sc-tl-001",
    title: "Top 3 món nóng hổi",
    hook: "Top 3 món nóng hổi",
    duration_ms: 6000,
    validation_status: "valid",
    needs_claim_review: false,
    featured: false,
    created_at: created,
    render_id: null,
    render_status: null,
  };
  const detail = {
    ...summary,
    caption: "Bạn chọn món nào?",
    hashtags: [],
    data: {
      end_card: true,
      tracks: {
        video: [
          { scene_id: "scene-1", motion: "zoom_in" },
          { scene_id: "scene-2", layout: "split3", panels: [{ scene_id: "scene-8" }, { scene_id: "scene-9" }] },
        ],
        text: [{ text: "Top 3 món nóng hổi", start_ms: 0, end_ms: 2500, style: "hook_primary", animation: "pop" }],
        audio: { voiceover: { enabled: false, script: null } },
      },
    },
    validation_report: null,
    lineage: {
      timeline_id: "tl-001",
      clips: [0, 1].map((index) => ({
        index,
        scene_id: `scene-${index + 1}`,
        duration_ms: 3000,
        source_in_ms: 0,
        source_out_ms: 3000,
        timeline_in_ms: index * 3000,
        scene: { id: `scene-${index + 1}`, start_ms: 0, end_ms: 3000, keyframe_urls: [], transcript: null, dishes: [] },
        source: null,
      })),
    },
  };
  await page.route(/\/api\/brand\/menu-items(\?.*)?$/, (r) =>
    r.fulfill(json([{ id: "m1", canonical_name: "Cá kho tộ", aliases: [], status: "verified" }]))
  );
  await page.route(/\/api\/timelines\/tl-001(\?.*)?$/, (r) => r.fulfill(json(detail)));
  await page.route(/\/api\/timelines\/tl-001\/claims(\?.*)?$/, (r) => r.fulfill(json([])));
  await page.route(/\/api\/concepts(\?.*)?$/, (r) =>
    r.fulfill(json([{ id: "concept-1", pillar: "food_craving", summary: "Top 3\nHook: Nóng hổi\nTóm tắt", status: "validated", score: 0.9, created_at: created }]))
  );
  await page.route(/\/api\/timelines(\?.*)?$/, (r) => r.fulfill(json({ items: [summary], total: 1, limit: 200, offset: 0 })));

  await page.goto("/?timeline=tl-001&step=script");
  await expect(page.getByRole("heading", { name: "Xem kịch bản" })).toBeVisible();
  const strip = page.getByRole("list", { name: "Các cảnh trong kịch bản" });
  const cards = strip.getByTestId("scene-card");
  await expect(cards.nth(0).getByTestId("effect-label")).toHaveText(["Phóng chậm", "Bật lên"]);
  await expect(cards.nth(1).getByTestId("effect-label")).toHaveText(["Ba ô"]);
  await expect(strip.getByTestId("end-card")).toContainText("Thẻ kết thúc");
  await expect(strip).not.toContainText(/zoom_in|split3|end_card|pop/);
});
