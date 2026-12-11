import { mkdirSync } from "node:fs";
import { test, expect, json } from "./mocks";

// Desktop only (the studio runs on the restaurant PC). The tab "Xác nhận món" with one real clip and
// one clip an AI made: the AI clip is hidden and counted in the line under the progress bar.
// Screenshot: W2_SHOT_DIR, else test-results/w2-labelblock.
test.use({ viewport: { width: 1280, height: 800 } });

const SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="9" height="16"><rect width="9" height="16" fill="#334155"/></svg>';

const frames = (id: string) => [1, 2, 3].map((n) => ({ scene_id: `${id}-s${n}`, url: `/api/media/${id}-f${n}` }));

const clip = (id: string, caption: string) => ({
  source_id: id,
  caption,
  scene_count: 3,
  scenes_labeled: 0,
  scene_overrides: 0,
  status: "todo",
  sample_frames: frames(id),
  label: null,
  suggestions: [],
  text_dishes: [],
  origin: null,
  origin_label: null,
});

test("Xác nhận món: clip AI bị ẩn, có dòng đếm riêng dưới thanh tiến độ", async ({ page }) => {
  test.setTimeout(60_000);
  const aiId = "clip-ai-1";
  const realId = "clip-real-1";
  const items = [clip(realId, "quay-quan-1.mp4")];

  await page.route(/\/api\/media\/.*/, (r) => r.fulfill({ status: 200, contentType: "image/svg+xml", body: SVG }));
  await page.route(/\/api\/brand\/menu-items(\?.*)?$/, (r) =>
    r.fulfill(json([{ id: "m1", canonical_name: "Cá kho tộ", aliases: [], status: "verified", evidence_ref: null }])),
  );
  // Progress and the list count real footage only; the AI clip is reported as one number.
  await page.route(/\/api\/dish-labels\/summary(\?.*)?$/, (r) =>
    r.fulfill(json({ clips_total: 1, clips_done: 0, clips_partial: 0, clips_todo: 1, clips_reconfirm: 0, scenes_covered: 0, scenes_total: 3, orphaned_labels: 0, ai_clips: 1 })),
  );
  await page.route(/\/api\/dish-labels\/clips(\?.*)?$/, (r) =>
    r.fulfill(json({ items, total: items.length, limit: 25, offset: 0 })),
  );

  await page.goto("/sources?tab=dishes");

  await expect(page.locator(`[data-testid="clip-row"][data-source-id="${aiId}"]`)).toHaveCount(0);
  await expect(page.locator(`[data-testid="clip-row"][data-source-id="${realId}"]`)).toBeVisible();
  await expect(page.getByText("Đã xác nhận 0/1")).toBeVisible();
  await expect(page.getByText("1 clip do AI tạo không cần xác nhận món.")).toBeVisible();
  await expect(page.getByText("Cảnh do AI tạo")).toHaveCount(0);

  const dir = process.env.W2_SHOT_DIR ?? "test-results/w2-labelblock";
  mkdirSync(dir, { recursive: true });
  await page.screenshot({ path: `${dir}/xac-nhan-mon-clip-ai.png`, fullPage: true });
});
