import { test, expect, json } from "./mocks";

// Staff use phones on the restaurant LAN.
test.use({ viewport: { width: 390, height: 844 } });

test("Kiểu Top 3 món + Tự chọn clip: chọn clip thật, gửi đúng danh sách, thẻ ý tưởng ghi kiểu video", async ({ page }) => {
  const created = "2026-11-06T03:00:00Z";
  const jobOut = (status: string) => ({ id: "job-gen-9", kind: "concept_generate", status, attempt: 1, max_attempts: 3, created_at: created });
  const clip = (id: string, caption: string) => ({
    id,
    platform: "manual",
    caption,
    source_quality: "original",
    import_status: "indexed",
    scene_count: 5,
    created_at: "2026-11-05T02:00:00Z",
    thumbnail_url: null,
  });
  let generated: unknown = null;
  let polls = 0;
  const sourceQueries: string[] = [];

  await page.route(/\/api\/brand\/menu-items(\?.*)?$/, (r) =>
    r.fulfill(json([{ id: "m1", canonical_name: "Phở Bò Thố Đá", aliases: [], status: "verified" }]))
  );
  await page.route(/\/api\/sources(\?.*)?$/, (r) => {
    sourceQueries.push(new URL(r.request().url()).search);
    return r.fulfill(json({ items: [clip("src-1", "Chả cá lăng"), clip("src-2", "Phở bò"), clip("src-3", "Bún chả")], total: 3, limit: 200, offset: 0 }));
  });
  await page.route(/\/api\/concepts\/generate(\?.*)?$/, (r) => {
    generated = r.request().postDataJSON();
    return r.fulfill(json(jobOut("queued"), 202));
  });
  await page.route(/\/api\/jobs\/job-gen-9(\?.*)?$/, (r) => {
    polls += 1;
    return r.fulfill(json(jobOut(polls >= 2 ? "succeeded" : "running")));
  });
  await page.route(/\/api\/concepts(\?.*)?$/, (r) =>
    r.fulfill(
      json([
        {
          id: "concept-9",
          pillar: "food_craving",
          format: "top3",
          summary: "Ba món nên thử\nHook: 3 món khách gọi nhiều nhất\nChả cá, phở, bún chả.",
          status: "proposed",
          score: 0.8,
          created_at: "2026-11-06T03:00:05Z",
        },
      ])
    )
  );
  await page.route(/\/api\/timelines(\?.*)?$/, (r) => r.fulfill(json({ items: [], total: 0, limit: 200, offset: 0 })));

  // ① Mô tả
  await page.goto("/");
  await page.getByRole("group", { name: "Kiểu video" }).getByLabel("Top 3 món").check();
  await page.getByRole("group", { name: "Nguồn clip" }).getByLabel("Tự chọn clip").check();
  const go = page.getByRole("button", { name: "Lên ý tưởng" });
  await expect(go).toBeDisabled();

  await page.getByRole("button", { name: "Chọn clip" }).click();
  const dialog = page.getByRole("dialog", { name: "Tự chọn clip" });
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Phở bò").check();
  expect(sourceQueries[0]).toContain("ready=true");
  await dialog.getByLabel("Bún chả").check();
  await expect(dialog.getByText("Đã chọn 2 clip")).toBeVisible();
  // the dialog fits the phone: no sideways scroll
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await dialog.getByRole("button", { name: "Xong" }).click();
  await expect(page.getByText("Đã chọn 2 clip: Phở bò, Bún chả")).toBeVisible();

  await expect(go).toBeEnabled();
  await go.click();
  await expect.poll(() => generated).toEqual({ format: "top3", source_scope: { mode: "pick", source_ids: ["src-2", "src-3"] } });

  // ② Chọn ý tưởng: the card says which kind of video it is
  await expect(page.getByRole("heading", { name: "Ý tưởng vừa lên" })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("idea-card").getByText("Top 3 món")).toBeVisible();
});
