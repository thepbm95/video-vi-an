import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import EditWorkspace from "./EditWorkspace";
import { asTimelineDetail, makeEditorTimeline, transitionRulesFixture } from "./editorFixtures";
import * as steamApi from "./steam/steamApi";

vi.mock("./steam/steamApi", () => ({ getSteamClips: vi.fn(), setSteamOpen: vi.fn(), setSteamOn: vi.fn() }));

const detail = () => asTimelineDetail({ ...makeEditorTimeline(), updated_at: "2026-12-10T10:00:00Z" });
const open = (steamLid?: boolean) =>
  render(<EditWorkspace detail={detail()} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} steamLid={steamLid} />);
const cards = () => screen.getAllByRole("button", { name: /^Cảnh \d+, / });

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(steamApi.getSteamClips).mockResolvedValue([
    { clip_index: 1, steam: false, steam_needs_lid_time: true, steam_open_ms: null },
    { clip_index: 2, steam: false, steam_needs_lid_time: false, steam_open_ms: null },
  ]);
});

describe("EditWorkspace + Khói nóng (R1e-web)", () => {
  it("cờ tắt (mặc định): không hỏi máy chủ, không có phần Khói nóng", async () => {
    open();
    fireEvent.click(cards()[1]);
    await Promise.resolve();
    expect(steamApi.getSteamClips).not.toHaveBeenCalled();
    expect(screen.queryByRole("region", { name: "Khói nóng của cảnh này" })).not.toBeInTheDocument();
  });

  it("cờ bật: chỉ cảnh có nồi cần mốc hiện phần hỏi 'Vung mở ở giây nào?'; chọn cảnh khác thì ẩn", async () => {
    const { container } = open(true);
    await waitFor(() => expect(steamApi.getSteamClips).toHaveBeenCalled());
    expect(screen.queryByText("Vung mở ở giây nào?")).not.toBeInTheDocument();
    fireEvent.click(cards()[1]);
    expect(await screen.findByText("Vung mở ở giây nào?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Khói nóng: đang tắt" })).toBeDisabled();
    expectNoBannedWords(container);
    fireEvent.click(cards()[2]);
    expect(screen.queryByText("Vung mở ở giây nào?")).not.toBeInTheDocument();
  });

  it("đặt mốc xong thì nút khói mở, bản mới từ máy chủ được dùng cho lần sau và bộ đếm hiệu ứng tăng", async () => {
    vi.mocked(steamApi.setSteamOpen).mockResolvedValue({
      timeline: { ...detail(), updated_at: "2026-12-10T10:05:00Z" },
    } as steamApi.OverlayPatched);
    // Lần lấy cờ sau khi lưu: máy chủ đã có mốc.
    vi.mocked(steamApi.getSteamClips)
      .mockResolvedValueOnce([{ clip_index: 1, steam: false, steam_needs_lid_time: true, steam_open_ms: null }])
      .mockResolvedValue([{ clip_index: 1, steam: false, steam_needs_lid_time: false, steam_open_ms: 0 }]);
    open(true);
    fireEvent.click(cards()[1]);
    fireEvent.click(await screen.findByRole("button", { name: "Đặt mốc tại đây" }));
    await waitFor(() => expect(steamApi.setSteamOpen).toHaveBeenCalledWith(expect.any(String), "2026-12-10T10:00:00Z", 1, 0));
    await waitFor(() => expect(screen.getByRole("button", { name: "Khói nóng: đang tắt" })).toBeEnabled());
    await waitFor(() => expect(steamApi.getSteamClips).toHaveBeenCalledTimes(2));
    expect(screen.getByTestId("steam-mark-text")).toHaveTextContent("Vung mở lúc 0,0 giây của cảnh");
    // Bộ đếm hiệu ứng ở chân màn tăng thêm 1.
    expect(screen.getByText(/1 hiệu ứng/)).toBeInTheDocument();
  });
});
