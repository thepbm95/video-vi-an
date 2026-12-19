import { defineConfig } from "@playwright/test";

// E2E_PORT: cổng riêng cho máy chủ dev của lần chạy này (mặc định 3000), tránh dùng nhầm máy chủ dev của bản làm việc khác.
const port = Number(process.env.E2E_PORT ?? 3000);
const baseURL = `http://localhost:${port}`;

export default defineConfig({
  testDir: "../../tests/e2e",
  timeout: 30000,
  expect: {
    timeout: 5000,
  },
  use: {
    baseURL,
  },
  webServer: {
    command: `pnpm dev -p ${port}`,
    url: baseURL,
    reuseExistingServer: true,
    // Khói nóng đã bị bỏ: không bật NEXT_PUBLIC_STEAM_LID (mặc định tắt), phần "Vung mở ở giây nào?" không hiện.
    timeout: 60000,
  },
});
