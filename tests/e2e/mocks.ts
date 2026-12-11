import { test as base, expect, type Page } from "@playwright/test";

export const SESSION = {
  authenticated: true,
  display_name: "Bếp Trưởng Vị An",
  user_id: "staff-1",
  csrf_token: "csrf-token-live",
  expires_at: null,
};

export function json(body: unknown, status = 200) {
  return { status, contentType: "application/json", body: JSON.stringify(body) };
}

/**
 * Registered first, so every later page.route wins over it. Any API call a test did not mock gets a
 * 404 instead of reaching a real server through the dev proxy (127.0.0.1:8000 may be a live one).
 */
export async function mockBase(page: Page): Promise<void> {
  await page.route(/\/api\//, (route) => route.fulfill(json({ error: { code: "not_mocked", message: "not mocked" } }, 404)));
  await page.route(/\/api\/session(\?.*)?$/, (route) => route.fulfill(json(SESSION)));
  await page.route(/\/api\/media\/.*/, (route) => route.fulfill({ status: 200, contentType: "video/mp4", body: "" }));
}

/**
 * Every spec imports `test`/`expect` from here. The auto fixture installs the catch-all 404 before
 * each test body runs, so no spec can reach a real server (127.0.0.1:8000 may be a live one)
 * through the dev proxy, even if it forgets to call mockBase itself.
 */
export const test = base.extend<{ apiGuard: void }>({
  apiGuard: [
    async ({ page }, use) => {
      await mockBase(page);
      await use();
    },
    { auto: true },
  ],
});

export { expect };
