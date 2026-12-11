import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";
import { asTimelineDetail, makeEditorTimeline } from "../editorFixtures";
import * as overlayApi from "../text/overlayApi";
import PlanPanel from "./PlanPanel";
import { SUGGEST_FLOW_QUESTION } from "@/features/create/storyboard/storyboardText";
import { AI_EMPTY, AI_MOVED_TO_3D } from "./planText";

vi.mock("@/lib/api");
vi.mock("../text/overlayApi", async () => {
  const actual = await vi.importActual<typeof import("../text/overlayApi")>("../text/overlayApi");
  return { ...actual, patchOverlays: vi.fn() };
});

const timeline = (fontPack: string | null = "p1") => {
  const base = makeEditorTimeline();
  return asTimelineDetail({ ...base, updated_at: "2026-12-10T03:00:00Z", data: { ...base.data, font_pack: fontPack } });
};

const shot = (index: number, suggestions: object[] = []) => ({ index, role: "food", content: "x", suggestions });

const makeBoard = (overrides: Partial<api.StoryboardOut> = {}) =>
  ({
    concept_id: "c",
    visual_plan: { font_pack: "p5", text_look: "13", accent: "earth_orange" },
    shots: [
      shot(0, [{ kind: "flow", value: "Biển hiệu bừng sáng rồi lia xuống mẹt món", reason: "Mở đầu", used: false }]),
      shot(1),
      shot(6, [{ kind: "threejs", value: "sparks2", reason: "Nhịp đảo chảo", used: false }]),
    ],
    ...overrides,
  }) as unknown as api.StoryboardOut;

function setup(options: { board?: api.StoryboardOut | null; locked?: boolean; fontPack?: string | null; strong?: { used: number; max: number } | null } = {}) {
  vi.mocked(api.getStoryboard).mockImplementation(async () => {
    if (options.board === null) throw Object.assign(new Error("no board"), { status: 404 });
    return options.board ?? makeBoard();
  });
  const detail = timeline(options.fontPack === undefined ? "p1" : options.fontPack);
  const onDetail = vi.fn();
  const strong = options.strong ? { ...options.strong, atLimit: false, overLimit: false } : null;
  const view = render(<PlanPanel detail={detail} onDetail={onDetail} locked={options.locked ?? false} strong={strong} />);
  return { ...view, detail, onDetail };
}

const fontSelect = () => screen.getByRole("combobox", { name: "Bộ chữ của video" }) as HTMLSelectElement;
const card = (text: string) => screen.getByText(text).closest("li") as HTMLElement;

describe("PlanPanel: Kế hoạch hình ảnh", () => {
  beforeEach(() => vi.clearAllMocks());

  it("hiện bộ chữ đang áp, mô tả ngắn, và kế hoạch AI đã chọn cho cả video", async () => {
    setup({ strong: { used: 1, max: 2 } });
    expect(screen.getByRole("heading", { level: 2, name: "Kế hoạch hình ảnh" })).toBeInTheDocument();
    expect(fontSelect().value).toBe("p1");
    expect(screen.getByText("Chữ có chân mềm, ấm áp, hợp cảnh món sang.")).toBeInTheDocument();
    expect(await screen.findByText("AI đề xuất: Truyền thống Việt")).toBeInTheDocument();
    expect(screen.getByText("Chữ đóng dấu")).toBeInTheDocument();
    expect(screen.getByText("Cam đất")).toBeInTheDocument();
    expect(screen.getByText("1/2")).toBeInTheDocument();
    expect(api.getStoryboard).toHaveBeenCalledWith(timeline().concept_id);
  });

  it("khung xem thử bộ chữ: dòng 'Cơm ngon tròn vị' đúng phông của bộ đang chọn, đổi theo ô chọn (U-polish mục 10)", async () => {
    setup({ fontPack: "vi_an" });
    const sample = screen.getByTestId("font-sample");
    expect(sample).toHaveTextContent("Cơm ngon tròn vị");
    expect(sample).toHaveClass("bg-ed-sel", "text-2xl");
    expect(sample.style.fontFamily).toContain("Baloo 2");
    fireEvent.change(fontSelect(), { target: { value: "p5" } });
    expect(screen.getByTestId("font-sample").style.fontFamily).toContain("VA Fraunces");
    await screen.findByText("Tia lửa theo nhịp đảo");
  });

  it("video chưa có font_pack hiện bộ Vị An; không nhắc đề xuất khi AI chọn đúng bộ đang dùng", async () => {
    setup({ fontPack: null, board: makeBoard({ visual_plan: { font_pack: "vi_an" } } as Partial<api.StoryboardOut>) });
    expect(fontSelect().value).toBe("vi_an");
    await screen.findByText("Tia lửa theo nhịp đảo");
    expect(screen.queryByText(/AI đề xuất/)).not.toBeInTheDocument();
  });

  it("đổi bộ chữ: gửi PATCH kèm updated_at, rồi đưa bản máy chủ trả về cho nơi gọi", async () => {
    const saved = timeline("p3");
    vi.mocked(overlayApi.patchOverlays).mockResolvedValue({ timeline: saved, warnings: [] } as never);
    const { onDetail, detail } = setup();
    await screen.findByText(/AI đề xuất/);
    fireEvent.change(fontSelect(), { target: { value: "p3" } });
    await waitFor(() => expect(onDetail).toHaveBeenCalledWith(saved));
    expect(overlayApi.patchOverlays).toHaveBeenCalledWith(detail.id, { updated_at: "2026-12-10T03:00:00Z", font_pack: "p3" });
    expect(await screen.findByText("Đã lưu bộ chữ.")).toBeInTheDocument();
  });

  it("lưu lỗi: báo bằng tiếng Việt và trả ô chọn về bộ cũ", async () => {
    vi.mocked(overlayApi.patchOverlays).mockRejectedValue(new Error("Failed to fetch"));
    const { onDetail } = setup();
    fireEvent.change(fontSelect(), { target: { value: "p4" } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa lưu được bộ chữ. Thử lại sau ít phút.");
    expect(fontSelect().value).toBe("p1");
    expect(onDetail).not.toHaveBeenCalled();
  });

  it("video đã duyệt: chỉ xem, không đổi được bộ chữ và nút gợi ý khoá", async () => {
    setup({ locked: true });
    expect(fontSelect()).toBeDisabled();
    expect(screen.getByText("Video đã duyệt nên không đổi bộ chữ được.")).toBeInTheDocument();
    await screen.findByText("Tia lửa theo nhịp đảo");
    for (const button of screen.getAllByRole("button", { name: /^(Dùng|Bỏ qua)$/ })) expect(button).toBeDisabled();
  });

  it("chưa có bảng phân cảnh (404): vẫn đổi được bộ chữ, phần gợi ý nói rõ chưa có", async () => {
    setup({ board: null });
    expect(await screen.findByText("Video này chưa có bảng phân cảnh nên chưa có gợi ý từ AI.")).toBeInTheDocument();
    expect(fontSelect()).toBeEnabled();
    expect(screen.queryByText(/AI đề xuất/)).not.toBeInTheDocument();
  });

  it("đọc bảng lỗi (không phải 404): báo chưa đọc được, không làm hỏng phần bộ chữ", async () => {
    vi.mocked(api.getStoryboard).mockRejectedValue(new Error("Failed to fetch"));
    render(<PlanPanel detail={timeline()} onDetail={vi.fn()} locked={false} strong={null} />);
    expect(await screen.findByText("Chưa đọc được gợi ý của AI. Hãy tải lại trang.")).toBeInTheDocument();
    expect(fontSelect()).toBeEnabled();
  });
});

describe("PlanPanel: Gợi ý từ AI", () => {
  beforeEach(() => vi.clearAllMocks());

  it("liệt kê gợi ý theo cảnh, có nhãn miễn phí / tốn lượt", async () => {
    setup();
    const list = await screen.findByRole("list", { name: "Danh sách gợi ý từ AI" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Cảnh 1");
    expect(items[0]).toHaveTextContent("Cảnh AI · tốn 10 lượt");
    expect(items[0]).toHaveTextContent("Biển hiệu bừng sáng rồi lia xuống mẹt món");
    expect(items[1]).toHaveTextContent("Cảnh 7");
    expect(items[1]).toHaveTextContent("3D · miễn phí");
    expect(items[1]).toHaveTextContent("Tia lửa theo nhịp đảo");
  });

  it("bảng không có gợi ý nào: nói gọn là chưa có", async () => {
    setup({ board: makeBoard({ shots: [shot(0), shot(1)] } as Partial<api.StoryboardOut>) });
    expect(await screen.findByText("AI chưa gợi ý gì thêm cho video này.")).toBeInTheDocument();
  });

  it("gợi ý 3D: Dùng lưu ngay, hiện 'Sẽ dùng' và Hoàn tác trả về chưa dùng", async () => {
    vi.mocked(api.putSuggestionUse).mockImplementation(async (_c, _s, _p, used) =>
      makeBoard({ shots: [shot(0), shot(1), shot(6, [{ kind: "threejs", value: "sparks2", reason: "x", used }])] } as Partial<api.StoryboardOut>)
    );
    setup();
    await screen.findByText("Tia lửa theo nhịp đảo");
    fireEvent.click(within(card("Tia lửa theo nhịp đảo")).getByRole("button", { name: "Dùng" }));
    await waitFor(() => expect(api.putSuggestionUse).toHaveBeenCalledWith(timeline().concept_id, 6, 0, true));
    expect(await within(card("Tia lửa theo nhịp đảo")).findByText("Sẽ dùng")).toBeInTheDocument();
    fireEvent.click(within(card("Tia lửa theo nhịp đảo")).getByRole("button", { name: "Hoàn tác" }));
    await waitFor(() => expect(api.putSuggestionUse).toHaveBeenLastCalledWith(timeline().concept_id, 6, 0, false));
    // Hoàn tác xong: trở lại nút Dùng / Bỏ qua (không còn chữ "Chưa dùng" thừa, U-polish mục 22).
    expect(await within(card("Tia lửa theo nhịp đảo")).findByRole("button", { name: "Dùng" })).toBeInTheDocument();
    expect(within(card("Tia lửa theo nhịp đảo")).queryByText("Chưa dùng")).not.toBeInTheDocument();
  });

  it("gợi ý Flow: Dùng hỏi trước bằng đúng câu, Thôi thì không lưu gì", async () => {
    setup();
    const flow = "Biển hiệu bừng sáng rồi lia xuống mẹt món";
    await screen.findByText(flow);
    fireEvent.click(within(card(flow)).getByRole("button", { name: "Dùng" }));
    expect(screen.getByText(SUGGEST_FLOW_QUESTION)).toHaveTextContent("Sẽ cần khoảng 10 lượt khi tạo cảnh này bằng Flow. Chưa tạo ngay.");
    fireEvent.click(screen.getByRole("button", { name: "Thôi" }));
    expect(screen.queryByText(SUGGEST_FLOW_QUESTION)).not.toBeInTheDocument();
    expect(api.putSuggestionUse).not.toHaveBeenCalled();
  });

  it("gợi ý Flow: đồng ý thì chỉ ghi ý định (không tạo cảnh)", async () => {
    vi.mocked(api.putSuggestionUse).mockResolvedValue(
      makeBoard({ shots: [shot(0, [{ kind: "flow", value: "Biển hiệu bừng sáng rồi lia xuống mẹt món", reason: "x", used: true }]), shot(1)] } as Partial<api.StoryboardOut>)
    );
    setup();
    const flow = "Biển hiệu bừng sáng rồi lia xuống mẹt món";
    await screen.findByText(flow);
    fireEvent.click(within(card(flow)).getByRole("button", { name: "Dùng" }));
    fireEvent.click(screen.getByRole("button", { name: "Đồng ý, sẽ dùng" }));
    await waitFor(() => expect(api.putSuggestionUse).toHaveBeenCalledWith(timeline().concept_id, 0, 0, true));
    expect(await within(card(flow)).findByText("Sẽ dùng")).toBeInTheDocument();
  });

  it("Bỏ qua: lưu quyết định, hiện 'Đã bỏ qua', Hoàn tác không gọi máy chủ thêm", async () => {
    vi.mocked(api.putSuggestionUse).mockResolvedValue(makeBoard());
    setup();
    await screen.findByText("Tia lửa theo nhịp đảo");
    fireEvent.click(within(card("Tia lửa theo nhịp đảo")).getByRole("button", { name: "Bỏ qua" }));
    await waitFor(() => expect(api.putSuggestionUse).toHaveBeenCalledWith(timeline().concept_id, 6, 0, false));
    expect(await within(card("Tia lửa theo nhịp đảo")).findByText("Đã bỏ qua")).toBeInTheDocument();
    fireEvent.click(within(card("Tia lửa theo nhịp đảo")).getByRole("button", { name: "Hoàn tác" }));
    expect(await within(card("Tia lửa theo nhịp đảo")).findByRole("button", { name: "Dùng" })).toBeInTheDocument();
    expect(api.putSuggestionUse).toHaveBeenCalledTimes(1);
  });

  it("lưu quyết định lỗi: báo bằng tiếng Việt và giữ trạng thái cũ", async () => {
    vi.mocked(api.putSuggestionUse).mockRejectedValue(new Error("Failed to fetch"));
    setup();
    await screen.findByText("Tia lửa theo nhịp đảo");
    fireEvent.click(within(card("Tia lửa theo nhịp đảo")).getByRole("button", { name: "Dùng" }));
    expect(await within(card("Tia lửa theo nhịp đảo")).findByRole("alert")).toHaveTextContent("Chưa lưu được lựa chọn này. Thử lại sau ít phút.");
    expect(within(card("Tia lửa theo nhịp đảo")).getByRole("button", { name: "Dùng" })).toBeInTheDocument();
  });

  it("không có từ cấm và mã kỹ thuật ở cả hai phần, kể cả khi mở mọi dấu ?", async () => {
    const { container } = setup({ strong: { used: 2, max: 2 } });
    await screen.findByText("Tia lửa theo nhịp đảo");
    for (const name of ["Giải thích kế hoạch hình ảnh", "Giải thích gợi ý từ AI"]) fireEvent.click(screen.getByRole("button", { name }));
    expect(screen.getAllByRole("note")).toHaveLength(2);
    fireEvent.click(within(card("Biển hiệu bừng sáng rồi lia xuống mẹt món")).getByRole("button", { name: "Dùng" }));
    expectNoBannedWords(container);
    expect(container.textContent).not.toMatch(/[a-z]+_[a-z_]+/);
  });
});

describe("PlanPanel: Gợi ý hiệu ứng 3D (J3-web)", () => {
  beforeEach(() => vi.clearAllMocks());

  it("hiện thêm khối Gợi ý hiệu ứng 3D dưới Gợi ý từ AI, kể cả khi video đã duyệt (chỉ xem)", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue({ timeline_id: "t", asked: false, cost_label: "Miễn phí, chạy tại máy", suggestions: [], copy_timeline_id: null, mode: "copy", storyboard_approved: true, script_approved: false, invalidated_renders: [] });
    setup({ locked: true });
    const block = await screen.findByRole("region", { name: "Gợi ý hiệu ứng 3D" });
    expect(within(block).getByRole("button", { name: "Xin gợi ý" })).toBeEnabled();
    expect(api.getSuggestions3d).toHaveBeenCalledWith(timeline().id);
    expectNoBannedWords(block);
  });

  it("máy chủ chưa cho gợi ý (409): khối ẩn, các khối khác còn nguyên", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue({ timeline_id: "t", asked: false, cost_label: "x", suggestions: [], copy_timeline_id: null, mode: "copy", storyboard_approved: true, script_approved: false, invalidated_renders: [] });
    vi.mocked(api.askSuggestions3d).mockRejectedValue(Object.assign(new Error("chưa duyệt"), { status: 409, code: "timeline_not_ready_for_3d" }));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: "Xin gợi ý" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Gợi ý hiệu ứng 3D" })).not.toBeInTheDocument());
    expect(screen.getByRole("region", { name: "Gợi ý từ AI" })).toBeInTheDocument();
  });
});

describe("PlanPanel: gợi ý 3D trùng giữa Gợi ý từ AI và Gợi ý hiệu ứng 3D (K3 vòng 2)", () => {
  beforeEach(() => vi.clearAllMocks());

  const j3Item = (scene_id: string, effect: string, label: string, clip_index = 0) => ({ index: 0, clip_index, scene_id, kind: "overlay_3d", effect, label, reason: "Cảnh đảo chảo.", status: "new", cost_label: "Miễn phí, chạy tại máy" });
  const j3 = (items: object[]) => ({ timeline_id: "t", asked: true, cost_label: "Miễn phí, chạy tại máy", suggestions: items, copy_timeline_id: null, mode: "copy", storyboard_approved: true, script_approved: false, invalidated_renders: [] });
  const flowShot = { kind: "flow", value: "Biển hiệu bừng sáng", reason: "Mở đầu", used: false };
  const threeD = (value: string, used = false) => ({ kind: "threejs", value, reason: "Gợi ý", used });
  const sceneShot = (index: number, scene_id: string, suggestions: object[]) => ({ index, scene_id, role: "food", content: "x", suggestions });

  it("cùng cảnh (scene_id) và cùng hiệu ứng (InkBleed ~ ink-bleed) thì chỉ hiện ở khối 3D; khác hiệu ứng vẫn ở Gợi ý từ AI", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue(j3([j3Item("scene-6", "sparks2", "Tia lửa theo nhịp đảo", 6), j3Item("scene-6", "ink-bleed", "Mực loang", 6)]) as never);
    setup({ board: makeBoard({ shots: [sceneShot(0, "scene-0", [flowShot]), sceneShot(6, "scene-6", [threeD("sparks2"), threeD("InkBleed"), threeD("curl")])] } as Partial<api.StoryboardOut>) });
    const block = await screen.findByRole("region", { name: "Gợi ý hiệu ứng 3D" });
    expect(within(block).getAllByRole("listitem")).toHaveLength(2);
    const ai = screen.getByRole("region", { name: "Gợi ý từ AI" });
    // Biển hiệu (flow) + curl; sparks2 và InkBleed đã nằm ở khối 3D.
    await waitFor(() => expect(within(ai).getAllByRole("listitem")).toHaveLength(2));
  });

  it("ghép theo scene_id, không theo số thứ tự cảnh: cùng số cảnh nhưng khác scene thì vẫn giữ", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue(j3([j3Item("scene-6", "sparks2", "Tia lửa theo nhịp đảo", 6)]) as never);
    setup({ board: makeBoard({ shots: [sceneShot(6, "scene-9", [threeD("sparks2")])] } as Partial<api.StoryboardOut>) });
    await screen.findByRole("region", { name: "Gợi ý hiệu ứng 3D" });
    const ai = screen.getByRole("region", { name: "Gợi ý từ AI" });
    expect(within(ai).getAllByRole("listitem")).toHaveLength(1);
  });

  it("mọi gợi ý 3D của bảng đều trùng và chưa ai chọn: Gợi ý từ AI ghi chỗ xem ở khối 3D, không nói 'chưa có gợi ý'", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue(j3([j3Item("scene-6", "sparks2", "Tia lửa theo nhịp đảo", 6)]) as never);
    setup({ board: makeBoard({ shots: [sceneShot(6, "scene-6", [threeD("sparks2")])] } as Partial<api.StoryboardOut>) });
    const ai = await screen.findByRole("region", { name: "Gợi ý từ AI" });
    expect(await within(ai).findByText(AI_MOVED_TO_3D)).toBeInTheDocument();
    expect(within(ai).queryByText(AI_EMPTY)).not.toBeInTheDocument();
  });

  it("mục bảng đã Dùng thì vẫn hiện ở Gợi ý từ AI để hoàn tác, dù khối 3D có cùng gợi ý", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue(j3([j3Item("scene-6", "sparks2", "Tia lửa theo nhịp đảo", 6)]) as never);
    setup({ board: makeBoard({ shots: [sceneShot(6, "scene-6", [threeD("sparks2", true)])] } as Partial<api.StoryboardOut>) });
    await screen.findByRole("region", { name: "Gợi ý hiệu ứng 3D" });
    const ai = screen.getByRole("region", { name: "Gợi ý từ AI" });
    await waitFor(() => expect(within(ai).getAllByRole("listitem")).toHaveLength(1));
    expect(within(ai).queryByText(AI_MOVED_TO_3D)).not.toBeInTheDocument();
  });
});

describe("PlanPanel: giữ mục vừa hoàn tác, reset theo kịch bản (K3 vòng 3)", () => {
  beforeEach(() => vi.clearAllMocks());
  const j3Item = (scene_id: string, effect: string, label: string, clip_index = 0) => ({ index: 0, clip_index, scene_id, kind: "overlay_3d", effect, label, reason: "Cảnh đảo chảo.", status: "new", cost_label: "Miễn phí, chạy tại máy" });
  const j3 = (items: object[]) => ({ timeline_id: "t", asked: true, cost_label: "Miễn phí, chạy tại máy", suggestions: items, copy_timeline_id: null, mode: "copy", storyboard_approved: true, script_approved: false, invalidated_renders: [] });
  const threeD = (value: string, used = false) => ({ kind: "threejs", value, reason: "Gợi ý", used });
  const sceneShot = (index: number, scene_id: string, suggestions: object[]) => ({ index, scene_id, role: "food", content: "x", suggestions });

  it("mục trùng đã Dùng: bấm Hoàn tác thì vẫn hiện trong phiên để chọn lại", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue(j3([j3Item("scene-6", "sparks2", "Tia lửa theo nhịp đảo", 6)]) as never);
    vi.mocked(api.putSuggestionUse).mockResolvedValue(makeBoard({ shots: [sceneShot(6, "scene-6", [threeD("sparks2", false)])] } as Partial<api.StoryboardOut>) as never);
    setup({ board: makeBoard({ shots: [sceneShot(6, "scene-6", [threeD("sparks2", true)])] } as Partial<api.StoryboardOut>) });
    await screen.findByRole("region", { name: "Gợi ý hiệu ứng 3D" });
    const ai = screen.getByRole("region", { name: "Gợi ý từ AI" });
    fireEvent.click(await within(ai).findByRole("button", { name: "Hoàn tác" }));
    await waitFor(() => expect(api.putSuggestionUse).toHaveBeenCalled());
    await waitFor(() => expect(within(ai).getAllByRole("listitem")).toHaveLength(1));
    expect(within(ai).getByRole("button", { name: "Dùng" })).toBeInTheDocument();
  });

  it("đổi sang kịch bản khác thì mục đã Bỏ qua ở kịch bản cũ không còn 'Đã bỏ qua'", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue(j3([]) as never);
    const board = makeBoard({ shots: [sceneShot(1, "scene-1", [threeD("curl")])] } as Partial<api.StoryboardOut>);
    vi.mocked(api.putSuggestionUse).mockResolvedValue(board as never);
    const view = setup({ board });
    const ai = await screen.findByRole("region", { name: "Gợi ý từ AI" });
    fireEvent.click(await within(ai).findByRole("button", { name: "Bỏ qua" }));
    expect(await within(ai).findByText("Đã bỏ qua")).toBeInTheDocument();
    const other = asTimelineDetail({ ...makeEditorTimeline(), concept_id: "concept-khac" });
    view.rerender(<PlanPanel detail={other} onDetail={vi.fn()} locked={false} strong={null} />);
    await waitFor(() => expect(screen.queryByText("Đã bỏ qua")).not.toBeInTheDocument());
  });
});
