import { test, expect, json } from "./mocks";

const created = "2026-11-06T03:00:00Z";
const jobOut = (id: string, kind: string, status: string) => ({ id, kind, status, attempt: 1, max_attempts: 3, created_at: created });

test("menu Tạo video và logo đưa về bước ① khi đang ở giữa luồng", async ({ page }) => {
  await page.route(/\/api\/brand\/menu-items(\?.*)?$/, (r) =>
    r.fulfill(json([{ id: "m1", canonical_name: "Phở Bò Thố Đá", aliases: [], status: "verified" }]))
  );
  await page.route(/\/api\/concepts(\?.*)?$/, (r) => r.fulfill(json([])));
  await page.route(/\/api\/concepts\/generate(\?.*)?$/, (r) => r.fulfill(json(jobOut("job-gen-1", "concept_generate", "queued"), 202)));
  await page.route(/\/api\/jobs\/job-gen-1(\?.*)?$/, (r) => r.fulfill(json(jobOut("job-gen-1", "concept_generate", "running"))));
  await page.route(/\/api\/timelines(\?.*)?$/, (r) => r.fulfill(json({ items: [], total: 0, limit: 200, offset: 0 })));

  const toStepIdeas = async () => {
    await page.getByRole("button", { name: "Lên ý tưởng" }).click();
    await expect(page.getByRole("heading", { name: "Chọn ý tưởng" })).toBeVisible();
    await expect(page).toHaveURL(/step=ideas/);
  };
  const expectStepDescribe = async () => {
    await expect(page.getByRole("button", { name: "① Mô tả" })).toHaveAttribute("aria-current", "step");
    await expect(page.getByRole("button", { name: "Lên ý tưởng" })).toBeVisible();
    expect(new URL(page.url()).search).toBe("");
  };

  await page.goto("/");
  await toStepIdeas();
  await page.getByRole("navigation", { name: "Menu chính" }).getByRole("link", { name: "Tạo video" }).click();
  await expectStepDescribe();

  await toStepIdeas();
  await page.getByRole("link", { name: /Vị An/ }).first().click();
  await expectStepDescribe();
});

test("menu Kho clip từ tab Tìm cảnh về tab Clip", async ({ page }) => {
  await page.goto("/sources?tab=search");
  await expect(page.getByRole("tab", { name: "Tìm cảnh" })).toHaveAttribute("aria-selected", "true");
  await page.getByRole("navigation", { name: "Menu chính" }).getByRole("link", { name: "Kho clip" }).click();
  await expect(page.getByRole("tab", { name: "Clip" })).toHaveAttribute("aria-selected", "true");
  expect(new URL(page.url()).search).toBe("");
});
