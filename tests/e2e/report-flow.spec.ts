import { test, expect, json } from "./mocks";

// Desktop only (the studio runs on the restaurant PC).
test.use({ viewport: { width: 1280, height: 800 } });

test("Báo sai món ở bước ③ rồi Gửi và làm lại: kịch bản mới của cùng ý tưởng tự mở", async ({ page }) => {
  test.setTimeout(60_000);
  const created = "2026-11-07T03:00:00Z";
  let redone = false;
  const jobOut = (status: string) => ({ id: "job-redo-1", kind: "concept_generate", status, attempt: 1, max_attempts: 3, created_at: created });
  const summary = (id: string, title: string) => ({
    id,
    concept_id: "concept-1",
    script_id: `sc-${id}`,
    title,
    hook: title,
    duration_ms: 6000,
    validation_status: "valid",
    needs_claim_review: false,
    featured: false,
    created_at: created,
    render_id: null,
    render_status: null,
  });
  const detail = (id: string, title: string) => ({
    ...summary(id, title),
    caption: title,
    hashtags: [],
    data: { tracks: { text: [], audio: { voiceover: { enabled: false, script: null } } } },
    validation_report: null,
    lineage: {
      timeline_id: id,
      clips: [0, 1].map((index) => ({
        index,
        scene_id: `scene-${index + 1}`,
        duration_ms: 3000,
        source_in_ms: 0,
        source_out_ms: 3000,
        timeline_in_ms: index * 3000,
        scene: { id: `scene-${index + 1}`, start_ms: 0, end_ms: 3000, keyframe_urls: [], transcript: null, dishes: index === 0 ? ["Cá kho tộ"] : [] },
        source: null,
      })),
    },
  });

  await page.route(/\/api\/brand\/menu-items(\?.*)?$/, (r) =>
    r.fulfill(json([
      { id: "m1", canonical_name: "Canh chua cá lóc", aliases: [], status: "verified" },
      { id: "m2", canonical_name: "Cá kho tộ", aliases: [], status: "verified" },
    ]))
  );
  await page.route(/\/api\/timelines\/tl-001(\?.*)?$/, (r) => r.fulfill(json(detail("tl-001", "Cá kho tộ nóng hổi"))));
  await page.route(/\/api\/timelines\/tl-002(\?.*)?$/, (r) => r.fulfill(json(detail("tl-002", "Canh chua chua thanh"))));
  await page.route(/\/api\/timelines\/tl-00[12]\/claims(\?.*)?$/, (r) => r.fulfill(json([])));
  await page.route(/\/api\/timelines\/tl-001\/feedback(\?.*)?$/, (r) => {
    expect(r.request().postDataJSON()).toEqual({
      kind: "wrong_dish",
      reason: "Cảnh 1 là canh chua, không phải cá kho",
      scenes: [{ scene_id: "scene-1", right_dish: "Canh chua cá lóc" }],
      action: "redo",
    });
    redone = true;
    return r.fulfill(json({ feedback: { id: "fb-1", created_at: created, created_by: "Bếp Trưởng Vị An", kind: "wrong_dish", reason: "x", active: true, scenes: [] }, job: jobOut("queued"), deleted: false }, 201));
  });
  await page.route(/\/api\/jobs\/job-redo-1(\?.*)?$/, (r) => r.fulfill(json(jobOut("succeeded"))));
  await page.route(/\/api\/concepts(\?.*)?$/, (r) =>
    r.fulfill(json([{ id: "concept-1", pillar: "food_craving", summary: "Món kho\nHook: Nóng hổi\nTóm tắt", status: "validated", score: 0.9, created_at: created }]))
  );
  await page.route(/\/api\/timelines(\?.*)?$/, (r) =>
    r.fulfill(json({ items: redone ? [summary("tl-002", "Canh chua chua thanh"), summary("tl-001", "Cá kho tộ nóng hổi")] : [summary("tl-001", "Cá kho tộ nóng hổi")], total: redone ? 2 : 1, limit: 200, offset: 0 }))
  );

  await page.goto("/?timeline=tl-001&step=script");
  await expect(page.getByRole("heading", { name: "Xem kịch bản" })).toBeVisible();
  await page.getByRole("button", { name: "Báo sai" }).click();
  const dialog = page.getByRole("dialog", { name: "Báo sai" });
  await dialog.getByRole("button", { name: "Sai món" }).click();
  await dialog.getByLabel("Lý do (bắt buộc)").fill("Cảnh 1 là canh chua, không phải cá kho");
  await dialog.getByRole("button", { name: "Cảnh 1" }).click();
  await expect(dialog.getByText("Đang được coi là: Cá kho tộ")).toBeVisible();
  await dialog.getByLabel("Món đúng của cảnh 1").selectOption("Canh chua cá lóc");
  await dialog.getByRole("button", { name: "Gửi và làm lại" }).click();

  await expect(page).toHaveURL(/timeline=tl-002/);
  await expect(page.getByText("Canh chua chua thanh").first()).toBeVisible();
  expect(redone).toBe(true);
});
