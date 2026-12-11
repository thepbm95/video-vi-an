import { render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import SystemSettingsSection from "./SystemSettingsSection";
import * as api from "@/lib/api";
import type { SettingsOut } from "@/lib/api";

vi.mock("@/lib/api");

const baseSettings: SettingsOut = {
  editable: ["tiktok_channel_url"],
  effective: {
    tiktok_channel_url: "https://www.tiktok.com/@nhahangvian",
    render_fps: 30,
    tts_provider: "manual",
    render_source_audio: "mute",
    render_allow_silent: true,
  },
  overrides: {},
  secrets_configured: { gemini_api_key: false },
};

const NEW_URL = "https://www.tiktok.com/@other";

describe("SystemSettingsSection (chỉ sửa khoá worker thật sự dùng)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("khoá sửa được có ô nhập; các khoá khác chỉ đọc kèm chú thích 'chỉ đọc'", () => {
    render(<SystemSettingsSection settings={baseSettings} />);

    expect(screen.getByLabelText(/kênh tiktok/i)).toHaveValue("https://www.tiktok.com/@nhahangvian");
    expect(screen.queryByLabelText(/số bản nháp mỗi ngày/i)).not.toBeInTheDocument();

    const fps = screen.getByText("render_fps").closest("[data-readonly-key]") as HTMLElement;
    expect(within(fps).getByText("30")).toBeInTheDocument();
    expect(within(fps).getByText(/chỉ đọc/i)).toBeInTheDocument();
    expect(within(fps).queryByRole("textbox")).not.toBeInTheDocument();
    expect(within(fps).queryByRole("spinbutton")).not.toBeInTheDocument();
  });

  it("khoá nguồn AI (ai_provider...) không lặp lại ở danh sách chỉ đọc vì đã có khối riêng", () => {
    const withAi: SettingsOut = {
      ...baseSettings,
      effective: { ...baseSettings.effective, ai_provider: "claude", ai_provider_label: "Claude", ai_provider_experimental: false },
    };
    render(<SystemSettingsSection settings={withAi} />);
    expect(screen.getByText("render_fps")).toBeInTheDocument();
    for (const key of ["ai_provider", "ai_provider_label", "ai_provider_experimental"]) {
      expect(screen.queryByText(key)).not.toBeInTheDocument();
    }
  });

  it("hiện chế độ âm thanh hiện hành (chỉ đọc) kèm chú thích xuất không nhạc", () => {
    render(<SystemSettingsSection settings={baseSettings} />);
    const panel = screen.getByRole("region", { name: /chế độ âm thanh/i });
    expect(within(panel).getByText("mute")).toBeInTheDocument();
    expect(within(panel).getByText(/cho phép xuất không nhạc: có/i)).toBeInTheDocument();
    expect(
      within(panel).getByText(/video xuất không nhạc; thêm nhạc trend lúc đăng/i)
    ).toBeInTheDocument();
    expect(within(panel).queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("không có khoá âm thanh trong API -> không dựng khung chế độ âm thanh", () => {
    const { render_source_audio, render_allow_silent, ...rest } = baseSettings.effective as Record<string, unknown>;
    void render_source_audio;
    void render_allow_silent;
    render(<SystemSettingsSection settings={{ ...baseSettings, effective: rest }} />);
    expect(screen.queryByRole("region", { name: /chế độ âm thanh/i })).not.toBeInTheDocument();
  });

  it("chưa đổi gì -> không gọi API", async () => {
    render(<SystemSettingsSection settings={baseSettings} />);
    fireEvent.click(screen.getByRole("button", { name: /lưu cài đặt/i }));
    expect(await screen.findByText(/chưa có thay đổi/i)).toBeInTheDocument();
    expect(api.validateSettings).not.toHaveBeenCalled();
    expect(api.updateSettings).not.toHaveBeenCalled();
  });

  it("kiểm tra (validate) trước rồi mới lưu (PUT) bằng giá trị đã chuẩn hoá", async () => {
    const saved: SettingsOut = {
      ...baseSettings,
      effective: { ...baseSettings.effective, tiktok_channel_url: NEW_URL },
      overrides: { tiktok_channel_url: NEW_URL },
    };
    vi.mocked(api.validateSettings).mockResolvedValue({
      valid: true,
      errors: [],
      normalized: { tiktok_channel_url: NEW_URL },
    });
    vi.mocked(api.updateSettings).mockResolvedValue(saved);
    const onSaved = vi.fn();
    render(<SystemSettingsSection settings={baseSettings} onSaved={onSaved} />);

    fireEvent.change(screen.getByLabelText(/kênh tiktok/i), { target: { value: NEW_URL } });
    fireEvent.click(screen.getByRole("button", { name: /lưu cài đặt/i }));

    await waitFor(() =>
      expect(api.updateSettings).toHaveBeenCalledWith({ values: { tiktok_channel_url: NEW_URL } })
    );
    expect(api.validateSettings).toHaveBeenCalledWith({ values: { tiktok_channel_url: NEW_URL } });
    expect(vi.mocked(api.validateSettings).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(api.updateSettings).mock.invocationCallOrder[0]
    );
    expect(onSaved).toHaveBeenCalledWith(saved);
    expect(await screen.findByText(/đã lưu cài đặt/i)).toBeInTheDocument();
  });

  it("validate báo lỗi -> hiện lỗi theo khoá và KHÔNG gọi PUT", async () => {
    vi.mocked(api.validateSettings).mockResolvedValue({
      valid: false,
      errors: [{ key: "tiktok_channel_url", message: "phải có dạng https://www.tiktok.com/@kênh" }],
      normalized: {},
    });
    render(<SystemSettingsSection settings={baseSettings} />);

    fireEvent.change(screen.getByLabelText(/kênh tiktok/i), { target: { value: "https://example.com/abc" } });
    fireEvent.click(screen.getByRole("button", { name: /lưu cài đặt/i }));

    expect(await screen.findByText(/phải có dạng https:\/\/www\.tiktok\.com\/@kênh/)).toBeInTheDocument();
    expect(api.updateSettings).not.toHaveBeenCalled();
  });

  it("PUT bị server từ chối (422 invalid_settings) -> hiện thông báo của server", async () => {
    vi.mocked(api.validateSettings).mockResolvedValue({
      valid: true,
      errors: [],
      normalized: { tiktok_channel_url: NEW_URL },
    });
    vi.mocked(api.updateSettings).mockRejectedValue(
      Object.assign(new Error("Thiết lập không hợp lệ."), { status: 422, code: "invalid_settings" })
    );
    render(<SystemSettingsSection settings={baseSettings} />);

    fireEvent.change(screen.getByLabelText(/kênh tiktok/i), { target: { value: NEW_URL } });
    fireEvent.click(screen.getByRole("button", { name: /lưu cài đặt/i }));

    expect(await screen.findByText("Thiết lập không hợp lệ.")).toBeInTheDocument();
    expect(screen.queryByText(/đã lưu cài đặt/i)).not.toBeInTheDocument();
  });
});
