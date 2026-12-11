import type { Page } from "@playwright/test";
import { test, expect, json } from "./mocks";

test.describe("Quy trình duyệt video của nhân viên nhà hàng (Review Flow)", () => {
  async function mockApprovableVideo(page: Page) {
    let status = "awaiting_human_review";
    const created = "2026-10-29T15:00:00Z";
    const summary = () => ({
      id: "tl-001",
      concept_id: "concept-001",
      script_id: "sc-001",
      title: "Video TikTok Phở Thố Đá",
      hook: "Bạn có biết bí mật nước phở trong vắt suốt 12 tiếng?",
      duration_ms: 25000,
      validation_status: "valid",
      needs_claim_review: false,
      featured: false,
      created_at: created,
      render_id: "render-001",
      render_status: status,
    });
    await page.route(/\/api\/timelines(\?.*)?$/, (route) => route.fulfill(json({ items: [summary()], total: 1, limit: 200, offset: 0 })));
    await page.route(/\/api\/timelines\/tl-001(\?.*)?$/, (route) =>
      route.fulfill(json({ ...summary(), caption: "Phở bò thố đá Vị An", hashtags: ["#PhoViAn"], data: {}, validation_report: null, lineage: { clips: [], warnings: [] } }))
    );
    await page.route(/\/api\/reviews\/render-001(\?.*)?$/, (route) =>
      route.fulfill(
        json({
          id: "render-001",
          timeline_id: "tl-001",
          title: "Video TikTok Phở Thố Đá",
          status,
          hook: "Bạn có biết bí mật nước phở trong vắt suốt 12 tiếng?",
          caption: "Trải nghiệm phở bò thố đá tại Vị An #PhoviAn",
          hashtags: ["#PhoviAn"],
          preview_url: "/api/media/preview-001",
          review_url: "/api/media/render-001",
          download_url: status === "approved" ? "/api/reviews/render-001/video" : null,
          caption_url: status === "approved" ? "/api/reviews/render-001/caption" : null,
          cover_url: status === "approved" ? "/api/reviews/render-001/cover" : null,
          updated_at: created,
          warnings: [],
          technical: { review: { status: "passed", findings: [], metrics: { width: 1080 } } },
          editorial: null,
          lineage: { clips: [], warnings: [] },
          history: [],
          last_error: null,
        })
      )
    );
    await page.route(/\/api\/reviews\/render-001\/approve(\?.*)?$/, async (route) => {
      expect(route.request().postDataJSON()).toEqual({});
      status = "approved";
      await route.fulfill(json({ render_id: "render-001", review_id: "rev-001", status: "approved", job_id: null }));
    });
  }

  test("Video của tôi: mở video chờ duyệt -> xem video -> duyệt -> tải về ở MỘT khối", async ({ page }) => {
    await mockApprovableVideo(page);
    await page.goto("/videos?tab=cho-duyet");
    await page.getByRole("link", { name: "Mở video: Video TikTok Phở Thố Đá" }).click();
    await expect(page).toHaveURL(/timeline=tl-001/);
    await expect(page.getByTestId("review-video-player")).toBeVisible();
    await page.getByRole("button", { name: "Duyệt", exact: true }).click();
    await expect(page.getByRole("link", { name: "Video (MP4)" })).toHaveAttribute("href", "/api/reviews/render-001/video");
    await expect(page.getByRole("button", { name: "Duyệt", exact: true })).toHaveCount(0);
  });

  test("chưa đăng nhập hiển thị form -> đăng nhập đúng vào màn hình chính -> đăng xuất quay lại form", async ({
    page,
  }) => {
    let session = {
      authenticated: false,
      display_name: null as string | null,
      user_id: null as string | null,
      csrf_token: null as string | null,
      expires_at: null as string | null,
    };

    await page.route(/\/api\/session(\?.*)?$/, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(session),
      });
    });

    await page.route(/\/api\/auth\/login(\?.*)?$/, async (route) => {
      const data = route.request().postDataJSON();
      expect(data.display_name).toBe("Bếp Trưởng Vị An");
      session = {
        authenticated: true,
        display_name: "Bếp Trưởng Vị An",
        user_id: "staff-1",
        csrf_token: "csrf-token-live",
        expires_at: "2026-10-31T00:00:00Z",
      };
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(session),
      });
    });

    await page.route(/\/api\/auth\/logout(\?.*)?$/, async (route) => {
      session = {
        authenticated: false,
        display_name: null,
        user_id: null,
        csrf_token: null,
        expires_at: null,
      };
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ok: true }),
      });
    });

    await page.route(/\/api\/sources(\?.*)?$/, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], total: 0, limit: 10, offset: 0 }),
      });
    });

    await page.route(/\/api\/jobs(\?.*)?$/, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], total: 0, limit: 10, offset: 0 }),
      });
    });

    await page.route(/\/api\/reviews(\?.*)?$/, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], total: 0, limit: 10, offset: 0 }),
      });
    });

    await page.goto("/");

    // 1. Thấy form đăng nhập, không thấy khung lỗi 401
    await expect(page.getByRole("heading", { name: /đăng nhập/i })).toBeVisible();
    await expect(page.getByText(/yêu cầu api thất bại/i)).not.toBeVisible();

    // 2. Điền tên và đăng nhập
    await page.getByLabel(/tên hiển thị/i).fill("Bếp Trưởng Vị An");
    await page.getByRole("button", { name: /bắt đầu làm việc|đăng nhập/i }).click();

    // 3. Vào giao diện thành công: thấy tên và nút đăng xuất
    await expect(page.getByText("Bếp Trưởng Vị An")).toBeVisible();
    await expect(page.getByRole("button", { name: /đăng xuất/i })).toBeVisible();

    // 4. Bấm đăng xuất -> quay lại form đăng nhập
    await page.getByRole("button", { name: /đăng xuất/i }).click();
    await expect(page.getByRole("heading", { name: /đăng nhập/i })).toBeVisible();
  });

  test("nhân viên có thể nhập clip từ máy lên hệ thống tại trang nguồn clip", async ({
    page,
  }) => {
    await page.route(/\/api\/jobs(\?.*)?$/, (route) => route.fulfill(json({ items: [], total: 0, limit: 1, offset: 0 })));
    // 1. Mock session & settings
    await page.route(/\/api\/session(\?.*)?$/, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          authenticated: true,
          display_name: "Bếp Trưởng Vị An",
          user_id: "staff-1",
          csrf_token: "csrf-token-live",
        }),
      });
    });

    await page.route(/\/api\/settings(\?.*)?$/, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          effective: { upload_max_video_bytes: 500000000 },
        }),
      });
    });

    let sourcesFetchedCount = 0;
    await page.route(/\/api\/sources(\?.*)?$/, async (route) => {
      sourcesFetchedCount++;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: "src-existing-1",
              platform: "tiktok",
              platform_video_id: "tt_001",
              url: null,
              caption: "Clip nguồn có sẵn từ TikTok",
              duration_ms: 30000,
              source_quality: "1080p",
              import_status: "eligible",
              scene_count: 3,
              created_at: "2026-10-30T08:00:00Z",
              published_at: null,
              last_error: null,
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        }),
      });
    });

    let importCalled = false;
    await page.route(/\/api\/sources\/import(\?.*)?$/, async (route) => {
      importCalled = true;
      const headers = route.request().headers();
      expect(headers["content-type"]).toContain("video/mp4");
      expect(headers["x-csrf-token"]).toBe("csrf-token-live");

      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          id: "job-import-007",
          kind: "source_import",
          status: "queued",
          attempt: 1,
          max_attempts: 3,
          created_at: "2026-10-30T10:00:00Z",
          started_at: null,
          finished_at: null,
          last_error: null,
          result: null,
        }),
      });
    });

    // 2. Mở trang nguồn clip
    await page.goto("/sources");

    await expect(page.getByRole("heading", { level: 1, name: "Kho clip" })).toBeVisible();
    await expect(page.getByText("Clip nguồn có sẵn từ TikTok")).toBeVisible();

    // 3. Nút "Nhập clip từ máy" hiện diện
    const uploadBtn = page.getByRole("button", { name: /nhập clip từ máy/i });
    await expect(uploadBtn).toBeVisible();

    // 4. Chọn file mp4 để tải lên
    const fileInput = page.locator('input[type="file"]');
    await fileInput.setInputFiles({
      name: "pho_bo_tho_da.mp4",
      mimeType: "video/mp4",
      buffer: Buffer.from("fake-mp4-stream-data-ftypisom"),
    });

    // 5. Kiểm tra hiển thị tiến độ và kết quả xếp hàng
    await expect(page.getByText(/tiến độ tải clip từ máy/i)).toBeVisible();
    await expect(page.getByText("pho_bo_tho_da.mp4")).toBeVisible();
    await expect(page.getByText("Đã xếp hàng", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "Xem tiến độ" })).toHaveAttribute("href", /^\/jobs\/job-import-007\/?$/);

    expect(importCalled).toBe(true);
    // Danh sách nguồn được tự động làm mới sau khi hoàn thành tải
    expect(sourcesFetchedCount).toBeGreaterThanOrEqual(2);
  });

});
