import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";
import EditWorkspace from "./EditWorkspace";
import { asTimelineDetail, makeEditorTimeline, transitionRulesFixture } from "./editorFixtures";
import * as overlayApi from "./text/overlayApi";

vi.mock("@/lib/api");
vi.mock("./text/overlayApi", async () => {
  const actual = await vi.importActual<typeof import("./text/overlayApi")>("./text/overlayApi");
  return { ...actual, patchOverlays: vi.fn() };
});

const base = makeEditorTimeline();
const detail = asTimelineDetail({ ...base, updated_at: "2026-12-10T03:00:00Z", data: { ...base.data, font_pack: null } });
const board = {
  visual_plan: { font_pack: "p2", text_look: "13", accent: "beige" },
  shots: [{ index: 1, suggestions: [{ kind: "threejs", value: "particles", reason: "Hơi nóng", used: false }] }],
} as unknown as api.StoryboardOut;

const suggestions = (over: Partial<api.Suggestions3dOut> = {}): api.Suggestions3dOut => ({
  timeline_id: detail.id,
  asked: true,
  cost_label: "Miễn phí, chạy tại máy",
  mode: "in_place",
  storyboard_approved: true,
  script_approved: false,
  invalidated_renders: [],
  copy_timeline_id: null,
  suggestions: [{ index: 0, clip_index: 1, kind: "overlay_3d", effect: "sparks2", label: "Tia lửa theo nhịp đảo", reason: "Cảnh đảo chảo.", status: "new", cost_label: "Miễn phí, chạy tại máy" }],
  ...over,
});

const open = (locked = false) => render(<EditWorkspace detail={detail} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} locked={locked} />);
const leftColumn = () => screen.getByRole("complementary", { name: "Cột trái" });

describe("EditWorkspace: cột trái chế độ Đầy đủ (U-left)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getStoryboard).mockResolvedValue(board);
    vi.mocked(api.getSuggestions3d).mockResolvedValue(suggestions());
  });

  it("chế độ Đơn giản không có cột trái và không đọc bảng; Đầy đủ hiện hai khối thay khung giữ chỗ", async () => {
    open();
    expect(screen.queryByRole("complementary", { name: "Cột trái" })).not.toBeInTheDocument();
    expect(api.getStoryboard).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
    const left = leftColumn();
    expect(within(left).getByRole("heading", { level: 2, name: "Kế hoạch hình ảnh" })).toBeInTheDocument();
    expect(within(left).getByRole("heading", { level: 2, name: "Gợi ý từ AI" })).toBeInTheDocument();
    expect(within(left).queryByText("Phần này sẽ có ở bản sau.")).not.toBeInTheDocument();
    expect(await within(left).findByText("Hạt bay")).toBeInTheDocument();
    expect(api.getStoryboard).toHaveBeenCalledWith(detail.concept_id);
    expect(within(left).getByText("AI đề xuất: Hiện đại tối giản")).toBeInTheDocument();
    expectNoBannedWords(left);
  });

  it("đổi bộ chữ trong cột trái lưu qua máy chủ và nhận bản mới", async () => {
    vi.mocked(overlayApi.patchOverlays).mockResolvedValue({
      timeline: asTimelineDetail({ ...base, updated_at: "2026-12-10T03:05:00Z", data: { ...base.data, font_pack: "p6" } }),
      warnings: [],
    } as never);
    open();
    fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
    await within(leftColumn()).findByRole("region", { name: "Gợi ý hiệu ứng 3D" });
    const select = within(leftColumn()).getByRole("combobox", { name: "Bộ chữ của video" }) as HTMLSelectElement;
    expect(select.value).toBe("vi_an");
    fireEvent.change(select, { target: { value: "p6" } });
    await waitFor(() => expect(overlayApi.patchOverlays).toHaveBeenCalledWith(detail.id, { updated_at: "2026-12-10T03:00:00Z", font_pack: "p6" }));
    await waitFor(() => expect(select.value).toBe("p6"));
    expect(await screen.findByText("Đã lưu bộ chữ.")).toBeInTheDocument();
  });

  it("video đã duyệt: cột trái chỉ xem", async () => {
    open(true);
    fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
    expect(within(leftColumn()).getByRole("combobox", { name: "Bộ chữ của video" })).toBeDisabled();
    await within(leftColumn()).findByRole("region", { name: "Gợi ý hiệu ứng 3D" });
    await within(leftColumn()).findByText("Hạt bay");
  });

  it("Dùng gợi ý 3D ghi lên chính video (in_place): đọc lại video và làm mới dải cảnh ngay, không cần tải lại trang", async () => {
    const changed = asTimelineDetail({ ...base, updated_at: "2026-12-10T03:10:00Z", data: { ...base.data, tracks: { ...base.data.tracks, video: base.data.tracks.video.map((clip, at) => (at === 0 ? { ...clip, transition_out: "whip" } : clip)) } } });
    vi.mocked(api.acceptSuggestion3d).mockResolvedValue(
      suggestions({ suggestions: [{ ...suggestions().suggestions[0], status: "hop" }], invalidated_renders: ["r-1"] })
    );
    vi.mocked(api.getTimelineDetail).mockResolvedValue(changed);
    open();
    fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
    expect(screen.getAllByText("Vụt ngang nhoè")).toHaveLength(1);
    fireEvent.click(within(await within(leftColumn()).findByRole("region", { name: "Gợi ý hiệu ứng 3D" })).getByRole("button", { name: "Dùng" }));
    expect(await within(leftColumn()).findByText(/Đã thêm hiệu ứng 3D, cần dựng lại để xem\. Bản dựng cũ đã chuyển sang chờ sửa\./)).toBeInTheDocument();
    await waitFor(() => expect(api.getTimelineDetail).toHaveBeenCalledWith(detail.id));
    await waitFor(() => expect(screen.getAllByText("Vụt ngang nhoè")).toHaveLength(2));
  });
});
