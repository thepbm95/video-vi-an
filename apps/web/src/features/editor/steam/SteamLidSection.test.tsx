import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type TimelineDetail } from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";
import SteamLidSection from "./SteamLidSection";
import * as steamApi from "./steamApi";
import type { SteamClipFlags } from "./steamModel";

vi.mock("./steamApi", () => ({ getSteamClips: vi.fn(), setSteamOpen: vi.fn(), setSteamOn: vi.fn() }));

const flags = (over: Partial<SteamClipFlags> = {}): SteamClipFlags => ({ clip_index: 1, steam: false, steam_needs_lid_time: false, steam_open_ms: null, ...over });
const detail = (updatedAt: string) => ({ id: "t1", updated_at: updatedAt }) as unknown as TimelineDetail;

function open(over: Partial<React.ComponentProps<typeof SteamLidSection>> = {}) {
  const onTimeline = vi.fn();
  const onEffectEdit = vi.fn();
  const view = render(
    <SteamLidSection timeline={{ id: "t1", updated_at: "2026-12-10T10:00:00Z" }} clipIndex={1} durationMs={3000} startMs={4000} onTimeline={onTimeline} onEffectEdit={onEffectEdit} {...over} />
  );
  return { ...view, onTimeline, onEffectEdit };
}

beforeEach(() => {
  vi.resetAllMocks();
});

describe("SteamLidSection: nối với máy chủ", () => {
  it("cảnh không cần mốc và không có mốc: không hiện gì", async () => {
    vi.mocked(steamApi.getSteamClips).mockResolvedValue([flags({ clip_index: 0, steam_needs_lid_time: true }), flags()]);
    const { container } = open();
    await waitFor(() => expect(steamApi.getSteamClips).toHaveBeenCalledWith("t1"));
    expect(container).toBeEmptyDOMElement();
  });

  it("máy chủ không trả lời cờ: không hiện gì và không báo lỗi", async () => {
    vi.mocked(steamApi.getSteamClips).mockRejectedValue(new Error("mạng"));
    const { container } = open();
    await act(async () => undefined);
    expect(container).toBeEmptyDOMElement();
  });

  it("cảnh cần mốc: hỏi, khoá nút khói; đặt mốc gọi PATCH overlays với bản đang xem rồi mở khoá nút", async () => {
    vi.mocked(steamApi.getSteamClips).mockResolvedValue([flags({ steam_needs_lid_time: true })]);
    vi.mocked(steamApi.setSteamOpen).mockResolvedValue({ timeline: detail("2026-12-10T10:05:00Z") } as steamApi.OverlayPatched);
    const { onTimeline, onEffectEdit } = open();
    expect(await screen.findByText("Vung mở ở giây nào?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Khói nóng: / })).toBeDisabled();
    fireEvent.change(screen.getByRole("slider", { name: "Vị trí trong cảnh" }), { target: { value: "14" } });
    fireEvent.click(screen.getByRole("button", { name: "Đặt mốc tại đây" }));
    await waitFor(() => expect(steamApi.setSteamOpen).toHaveBeenCalledWith("t1", "2026-12-10T10:00:00Z", 1, 1400));
    await waitFor(() => expect(onTimeline).toHaveBeenCalledWith(expect.objectContaining({ updated_at: "2026-12-10T10:05:00Z" })));
    expect(onEffectEdit).toHaveBeenCalledWith("steam:1");
    expect(screen.getByRole("button", { name: /^Khói nóng: / })).toBeEnabled();
    expect(screen.getByTestId("steam-mark-text")).toHaveTextContent("Vung mở lúc 1,4 giây của cảnh");
  });

  it("có mốc: bật khói gọi set_effects steam=true; xoá mốc gọi PATCH với null", async () => {
    vi.mocked(steamApi.getSteamClips).mockResolvedValue([flags({ steam_open_ms: 1000 })]);
    vi.mocked(steamApi.setSteamOn).mockResolvedValue({ timeline: detail("2026-12-10T10:06:00Z"), fixes: [] });
    vi.mocked(steamApi.setSteamOpen).mockResolvedValue({ timeline: detail("2026-12-10T10:07:00Z") } as steamApi.OverlayPatched);
    open();
    const toggle = await screen.findByRole("button", { name: "Khói nóng: đang tắt" });
    fireEvent.click(toggle);
    await waitFor(() => expect(steamApi.setSteamOn).toHaveBeenCalledWith("t1", 1, true));
    expect(await screen.findByRole("button", { name: "Khói nóng: đang bật" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Xoá mốc" }));
    await waitFor(() => expect(steamApi.setSteamOpen).toHaveBeenCalledWith("t1", "2026-12-10T10:00:00Z", 1, null));
  });

  it("máy chủ từ chối xoá mốc khi khói đang bật: giữ mốc, báo bằng tiếng Việt, không lộ mã", async () => {
    vi.mocked(steamApi.getSteamClips).mockResolvedValue([flags({ steam: true, steam_open_ms: 1000 })]);
    vi.mocked(steamApi.setSteamOpen).mockRejectedValue(new ApiError(422, "steam_needs_lid_time: raw", undefined, "steam_needs_lid_time"));
    const { container, onTimeline } = open();
    fireEvent.click(await screen.findByRole("button", { name: "Xoá mốc" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Hãy tắt khói nóng trước");
    expect(screen.getByTestId("steam-mark-tick")).toBeInTheDocument();
    expect(onTimeline).not.toHaveBeenCalled();
    expectNoBannedWords(container);
  });

  it("mốc ngoài cảnh bị máy chủ từ chối: báo kéo thanh lại; lỗi khác: báo thử lại", async () => {
    vi.mocked(steamApi.getSteamClips).mockResolvedValue([flags({ steam_needs_lid_time: true })]);
    vi.mocked(steamApi.setSteamOpen)
      .mockRejectedValueOnce(new ApiError(422, "x", undefined, "steam_open_out_of_range"))
      .mockRejectedValueOnce(new Error("SHA-256 queue failed"));
    const { container } = open();
    fireEvent.click(await screen.findByRole("button", { name: "Đặt mốc tại đây" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Mốc phải nằm trong cảnh");
    fireEvent.click(screen.getByRole("button", { name: "Đặt mốc tại đây" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Chưa lưu được mốc mở vung"));
    expect(container.textContent).not.toContain("SHA-256");
    expectNoBannedWords(container);
  });

  it("chưa biết bản kịch bản (updated_at rỗng): không gọi máy chủ, báo tải lại", async () => {
    vi.mocked(steamApi.getSteamClips).mockResolvedValue([flags({ steam_needs_lid_time: true })]);
    open({ timeline: { id: "t1", updated_at: null } });
    fireEvent.click(await screen.findByRole("button", { name: "Đặt mốc tại đây" }));
    expect(steamApi.setSteamOpen).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent("Hãy tải lại trang");
  });
});
