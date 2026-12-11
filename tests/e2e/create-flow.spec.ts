import { test, expect, json } from "./mocks";

// Staff use phones on the restaurant LAN: run the whole loop at phone size.
test.use({ viewport: { width: 390, height: 844 } });

test("Tạo video trọn vòng trên MỘT trang, không bấm Làm mới: mô tả -> ý tưởng -> kịch bản -> dựng -> duyệt -> tải", async ({ page }) => {
  test.setTimeout(90_000);

  const created = "2026-11-06T03:00:00Z";
  let genPolls = 0;
  let scripted = false;
  let claimApproved = false;
  let renderStatus: string | null = null;
  let reviewStatus = "awaiting_human_review";
  const jobOut = (id: string, kind: string, status: string) => ({ id, kind, status, attempt: 1, max_attempts: 3, created_at: created });

  await page.route(/\/api\/brand\/menu-items(\?.*)?$/, (r) =>
    r.fulfill(json([{ id: "m1", canonical_name: "Phở Bò Thố Đá", aliases: [], status: "verified" }]))
  );
  await page.route(/\/api\/concepts\/generate(\?.*)?$/, (r) => r.fulfill(json(jobOut("job-gen-1", "concept_generate", "queued"), 202)));
  await page.route(/\/api\/jobs\/job-gen-1(\?.*)?$/, (r) => {
    genPolls += 1;
    return r.fulfill(json(jobOut("job-gen-1", "concept_generate", genPolls >= 2 ? "succeeded" : "running")));
  });
  await page.route(/\/api\/concepts(\?.*)?$/, (r) =>
    r.fulfill(
      json([
        {
          id: "concept-1",
          pillar: "food_craving",
          summary: "Phở bò thố đá\nHook: Nóng hổi từng thìa\nNước dùng hầm 12 tiếng.",
          status: scripted ? "validated" : "proposed",
          score: 0.9,
          created_at: "2026-11-06T03:00:05Z",
        },
      ])
    )
  );
  await page.route(/\/api\/concepts\/concept-1\/script(\?.*)?$/, (r) => {
    scripted = true;
    return r.fulfill(json(jobOut("job-script-1", "concept_generate", "queued"), 202));
  });
  await page.route(/\/api\/jobs\/job-script-1(\?.*)?$/, (r) => r.fulfill(json(jobOut("job-script-1", "concept_generate", "succeeded"))));
  const summary = () => ({
    id: "tl-001",
    concept_id: "concept-1",
    script_id: "sc-001",
    title: "Phở bò thố đá",
    hook: "Nóng hổi từng thìa",
    duration_ms: 6000,
    validation_status: "valid",
    needs_claim_review: !claimApproved,
    featured: false,
    created_at: created,
    render_id: renderStatus ? "render-001" : null,
    render_status: renderStatus,
  });
  await page.route(/\/api\/timelines(\?.*)?$/, (r) =>
    r.fulfill(json({ items: scripted ? [summary()] : [], total: scripted ? 1 : 0, limit: 200, offset: 0 }))
  );
  await page.route(/\/api\/timelines\/tl-001(\?.*)?$/, (r) =>
    r.fulfill(
      json({
        ...summary(),
        caption: "Phở bò thố đá Vị An",
        hashtags: ["#ViAn"],
        data: {
          tracks: {
            text: [{ text: "Nóng hổi từng thìa", start_ms: 0, end_ms: 3000, style: "hook_primary" }],
            audio: { voiceover: { enabled: false, script: null } },
          },
        },
        validation_report: null,
        lineage: {
          clips: [
            {
              index: 0,
              scene_id: "scene-1",
              duration_ms: 6000,
              source_in_ms: 0,
              source_out_ms: 6000,
              timeline_in_ms: 0,
              scene: { id: "scene-1", start_ms: 0, end_ms: 6000, keyframe_urls: [], transcript: null },
              source: null,
            },
          ],
          warnings: [],
        },
      })
    )
  );
  const claims = () => [
    {
      index: 0,
      text: "Phở Bò Thố Đá hầm 12 tiếng",
      kind: "dish_name",
      dish_name: "Phở Bò Thố Đá",
      evidence: [],
      human_review: true,
      approved: claimApproved,
      blocking: true,
      approval_note: claimApproved ? "Bếp trưởng xác nhận" : null,
    },
  ];
  await page.route(/\/api\/timelines\/tl-001\/claims(\?.*)?$/, (r) => r.fulfill(json(claims())));
  await page.route(/\/api\/timelines\/tl-001\/claims\/0\/approve(\?.*)?$/, (r) => {
    expect(r.request().postDataJSON()).toEqual({ note: "Bếp trưởng xác nhận" });
    claimApproved = true;
    return r.fulfill(json(claims()));
  });
  let renderRequests = 0;
  await page.route(/\/api\/scripts\/sc-001\/render(\?.*)?$/, (r) => {
    renderRequests += 1;
    renderStatus = "awaiting_human_review";
    return r.fulfill(json(jobOut("job-render-1", "render_preview", "queued"), 202));
  });
  await page.route(/\/api\/jobs\/job-render-1(\?.*)?$/, (r) => r.fulfill(json(jobOut("job-render-1", "render_preview", "succeeded"))));
  const review = () => ({
    id: "render-001",
    timeline_id: "tl-001",
    title: "Phở bò thố đá",
    status: reviewStatus,
    hook: "Nóng hổi từng thìa",
    caption: "Phở bò thố đá Vị An",
    hashtags: ["#ViAn"],
    preview_url: "/api/media/render-001-preview",
    review_url: "/api/media/render-001-review",
    download_url: reviewStatus === "approved" ? "/api/reviews/render-001/video" : null,
    caption_url: reviewStatus === "approved" ? "/api/reviews/render-001/caption" : null,
    cover_url: reviewStatus === "approved" ? "/api/reviews/render-001/cover" : null,
    updated_at: created,
    warnings: [],
    technical: {},
    editorial: null,
    lineage: { clips: [], warnings: [] },
    history: [],
    last_error: null,
  });
  await page.route(/\/api\/reviews\/render-001(\?.*)?$/, (r) => r.fulfill(json(review())));
  await page.route(/\/api\/reviews\/render-001\/approve(\?.*)?$/, (r) => {
    reviewStatus = "approved";
    renderStatus = "approved";
    return r.fulfill(json({ render_id: "render-001", review_id: "rev-1", status: "approved", job_id: null }));
  });

  // ① Mô tả
  await page.goto("/");
  await page.getByLabel("Bạn muốn video thế nào?").fill("Khoe nồi nước dùng phở hầm 12 tiếng");
  await page.getByRole("button", { name: "Lên ý tưởng" }).click();

  // ② Chọn ý tưởng — the page asks for the job status by itself
  await expect(page.getByText("AI đang lên ý tưởng…")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Ý tưởng vừa lên" })).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "Viết kịch bản" }).first().click();

  // ③ Xem kịch bản — dish confirmation is typed by a person; render is manual
  await expect(page.getByRole("heading", { name: "Xem kịch bản" })).toBeVisible({ timeout: 15_000 });
  await expect(page).toHaveURL(/timeline=tl-001/);
  const renderButton = page.getByRole("button", { name: "Dựng video" });
  await expect(renderButton).toBeDisabled();
  await expect(page.getByText("Còn 1 món cần xác nhận ở trên")).toBeVisible();
  await page.getByRole("button", { name: "Đúng: Phở Bò Thố Đá" }).click();
  await page.getByLabel("Ghi chú của bạn (bắt buộc)").fill("Bếp trưởng xác nhận");
  await page.getByRole("button", { name: "Xác nhận", exact: true }).click();
  await expect(renderButton).toBeEnabled();
  expect(renderRequests).toBe(0);
  await renderButton.click();

  // ④ Dựng & tải
  await expect(page.getByTestId("review-video-player")).toBeVisible({ timeout: 15_000 });
  expect(renderRequests).toBe(1);
  await page.getByRole("button", { name: "Duyệt", exact: true }).click();
  await expect(page.getByRole("link", { name: "Video (MP4)" })).toHaveAttribute("href", "/api/reviews/render-001/video");
  await expect(page.getByRole("button", { name: /làm mới/i })).toHaveCount(0);

  // Reload keeps the step
  await page.reload();
  await expect(page.getByRole("link", { name: "Video (MP4)" })).toBeVisible({ timeout: 15_000 });

  // Phone width: nothing makes the page scroll sideways
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
