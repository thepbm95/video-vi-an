import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode, type ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { asTimelineDetail, makeEditorTimeline, makeLegacyEditorTimeline, makeTextOptions } from "../editorFixtures";
import type { EditorTextOverlay } from "../editorFixtures.types";
import { expectNoBannedWords } from "@/test/visibleText";
import TextTab from "./TextTab";
import { HOOK_MOVED_NOTE, NEW_TEXT } from "./textModel";

vi.mock("@/lib/api");

// jsdom has no PointerEvent: without one, fireEvent.pointer* drops clientX/clientY and pointerId.
if (typeof window.PointerEvent === "undefined") {
  class PointerEventFake extends MouseEvent {
    pointerId: number;
    constructor(type: string, init: PointerEventInit = {}) {
      super(type, init);
      this.pointerId = init.pointerId ?? 1;
    }
  }
  (window as unknown as { PointerEvent: unknown }).PointerEvent = PointerEventFake;
}

const RECT = { left: 0, top: 0, right: 380, bottom: 676, width: 380, height: 676, x: 0, y: 0, toJSON: () => ({}) };

function setup(props: Partial<ComponentProps<typeof TextTab>> = {}) {
  const onOverlaysChange = vi.fn();
  const onSaved = vi.fn();
  const view = render(
    <TextTab
      timelineId="tl-1"
      detail={makeLegacyEditorTimeline()}
      options={makeTextOptions()}
      onOverlaysChange={onOverlaysChange}
      onSaved={onSaved}
      {...props}
    />
  );
  const stage = screen.getByTestId("stage");
  stage.getBoundingClientRect = () => RECT as DOMRect;
  return { ...view, stage, onOverlaysChange, onSaved };
}

const stageItem = (text: string) => within(screen.getByTestId("stage")).getByText(text);
const row = (text: string) => within(screen.getByRole("list", { name: "Chữ trên video" })).getByRole("button", { name: new RegExp(text) });
const lastOverlays = (fn: ReturnType<typeof vi.fn>): EditorTextOverlay[] => fn.mock.calls[fn.mock.calls.length - 1][0];

describe("TextTab: tab Lời & chữ", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.editTimelineText).mockResolvedValue({ id: "tl-1" } as api.TimelineDetail);
  });

  it("liệt kê mọi dòng chữ của kịch bản, vẽ chúng trên sân khấu, chưa chọn chữ nào", () => {
    const { container } = setup();
    const list = screen.getByRole("list", { name: "Chữ trên video" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(3);
    for (const text of ["Món ngon chờ bạn", "Nóng hổi từng thìa", "Ghé quán nhé"]) {
      expect(stageItem(text)).toBeInTheDocument();
    }
    expect(screen.queryByLabelText("Nội dung")).toBeNull();
    // Câu hướng dẫn lặp đã bỏ (hộp ? lo việc đó, U-polish mục 7).
    expect(screen.queryByText("Bấm vào chữ trên khung hoặc trong danh sách để chỉnh.")).toBeNull();
    expectNoBannedWords(container);
  });

  it("bấm một dòng trong danh sách: mở panel chữ đó", () => {
    setup();
    fireEvent.click(row("Nóng hổi"));
    expect(screen.getByLabelText("Nội dung")).toHaveValue("Nóng hổi từng thìa");
    expect(row("Nóng hổi")).toHaveAttribute("aria-pressed", "true");
  });

  it("gõ nội dung thì chữ trên sân khấu đổi theo, và báo ra ngoài; chữ cũ vẫn chưa có placement", () => {
    const { onOverlaysChange } = setup();
    fireEvent.click(row("Nóng hổi"));
    fireEvent.change(screen.getByLabelText("Nội dung"), { target: { value: "Thơm lừng từng thìa" } });
    expect(stageItem("Thơm lừng từng thìa")).toBeInTheDocument();
    expect(within(screen.getByTestId("stage")).queryByText("Nóng hổi từng thìa")).toBeNull();
    const overlays = lastOverlays(onOverlaysChange);
    expect(overlays[1].text).toBe("Thơm lừng từng thìa");
    expect(overlays[1].placement).toBeUndefined();
  });

  it("đổi kiểu chữ, màu nhấn, kiểu hiện thì dữ liệu báo ra có look, accent, animation", () => {
    const { onOverlaysChange } = setup();
    fireEvent.click(row("Nóng hổi"));
    fireEvent.change(screen.getByLabelText("Kiểu chữ"), { target: { value: "13" } });
    fireEvent.click(screen.getByRole("button", { name: "Be" }));
    fireEvent.change(screen.getByLabelText("Chữ hiện ra"), { target: { value: "fade" } });
    expect(lastOverlays(onOverlaysChange)[1]).toMatchObject({ look: "13", accent: "beige", animation: "fade" });
  });

  it("đổi cỡ và góc xoay của chữ cũ: ghi placement từ điểm xuất phát cũ (chữ dưới = 0,698)", () => {
    const { onOverlaysChange } = setup();
    fireEvent.click(row("Nóng hổi"));
    fireEvent.change(screen.getByLabelText("Cỡ chữ"), { target: { value: "150" } });
    fireEvent.change(screen.getByLabelText("Góc xoay"), { target: { value: "-10" } });
    expect(lastOverlays(onOverlaysChange)[1].placement).toEqual({ x: 0.5, y: 0.698, scale: 1.5, rotation: -10 });
  });

  it("kéo chữ cũ trên sân khấu: lần kéo đầu mới ghi placement; chỉ chọn thì chưa ghi", () => {
    const { stage, onOverlaysChange } = setup();
    const item = stageItem("Nóng hổi từng thìa");
    fireEvent.pointerDown(item, { clientX: 190, clientY: 472, pointerId: 1 });
    expect(onOverlaysChange).not.toHaveBeenCalled();
    fireEvent.pointerMove(stage, { clientX: 190, clientY: 338, pointerId: 1 });
    fireEvent.pointerUp(stage, { pointerId: 1 });
    expect(lastOverlays(onOverlaysChange)[1].placement).toMatchObject({ x: 0.5, scale: 1, rotation: 0 });
    expect(lastOverlays(onOverlaysChange)[1].placement?.y).toBeCloseTo(0.5, 1);
    expect(screen.getByLabelText("Nội dung")).toHaveValue("Nóng hổi từng thìa");
  });

  it("bấm đúp vào chữ trên khung: sửa tại chỗ; Enter giữ chữ mới, Esc trả lại chữ cũ", () => {
    setup();
    const item = stageItem("Nóng hổi từng thìa");
    fireEvent.pointerDown(item, { clientX: 190, clientY: 472, pointerId: 1 });
    fireEvent.pointerUp(item, { pointerId: 1 });
    fireEvent.pointerDown(item, { clientX: 190, clientY: 472, pointerId: 1 });
    const inline = screen.getByLabelText("Sửa chữ trên khung");
    expect(inline).toHaveFocus();
    fireEvent.change(inline, { target: { value: "Ngon hết ý" } });
    expect(stageItem("Ngon hết ý")).toBeInTheDocument();
    fireEvent.keyDown(inline, { key: "Escape" });
    expect(screen.queryByLabelText("Sửa chữ trên khung")).toBeNull();
    expect(stageItem("Nóng hổi từng thìa")).toBeInTheDocument();

    fireEvent.keyDown(item, { key: "Enter" });
    const again = screen.getByLabelText("Sửa chữ trên khung");
    fireEvent.change(again, { target: { value: "Ngon hết ý" } });
    fireEvent.keyDown(again, { key: "Enter" });
    expect(screen.queryByLabelText("Sửa chữ trên khung")).toBeNull();
    expect(stageItem("Ngon hết ý")).toBeInTheDocument();
    expect(api.editTimelineText).not.toHaveBeenCalled();
  });

  it("chữ mở đầu: gõ chữ chưa gọi máy chủ; 'Lưu chữ mở đầu' gọi editTimelineText với hook đã cắt khoảng trắng", async () => {
    const { onSaved } = setup();
    fireEvent.click(row("Món ngon"));
    expect(screen.queryByRole("button", { name: "Lưu chữ mở đầu" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Nội dung"), { target: { value: "  Bí quyết 12 tiếng " } });
    expect(api.editTimelineText).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ mở đầu" }));
    await waitFor(() => expect(api.editTimelineText).toHaveBeenCalledWith("tl-1", { hook: "Bí quyết 12 tiếng" }));
    expect(onSaved).toHaveBeenCalledWith({ id: "tl-1" }, { voiceover: false });
    expect(await screen.findByText("Đã lưu chữ mở đầu.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lưu chữ mở đầu" })).toBeNull();
  });

  it("sửa tại chỗ chữ mở đầu rồi Enter: lưu qua editTimelineText", async () => {
    setup();
    const item = stageItem("Món ngon chờ bạn");
    fireEvent.keyDown(item, { key: "Enter" });
    const inline = screen.getByLabelText("Sửa chữ trên khung");
    fireEvent.change(inline, { target: { value: "Nóng hổi vừa ra lò" } });
    fireEvent.keyDown(inline, { key: "Enter" });
    await waitFor(() => expect(api.editTimelineText).toHaveBeenCalledWith("tl-1", { hook: "Nóng hổi vừa ra lò" }));
  });

  it("máy chủ trả lỗi tiếng Việt thì hiện nguyên văn và giữ chữ đang gõ", async () => {
    vi.mocked(api.editTimelineText).mockRejectedValue(new Error("Câu hook có 20 từ; tối đa 14 từ."));
    setup();
    fireEvent.click(row("Món ngon"));
    fireEvent.change(screen.getByLabelText("Nội dung"), { target: { value: "Một hai ba" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ mở đầu" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Câu hook có 20 từ; tối đa 14 từ.");
    expect(screen.getByLabelText("Nội dung")).toHaveValue("Một hai ba");
    expect(screen.getByRole("button", { name: "Lưu chữ mở đầu" })).toBeEnabled();
  });

  it("chữ mở đầu dời chỗ (phím mũi tên trên khung) thì hiện dòng nhắc dùng kiểu bật lên", () => {
    setup();
    expect(screen.queryByText(HOOK_MOVED_NOTE)).toBeNull();
    fireEvent.click(row("Món ngon"));
    expect(screen.queryByText(HOOK_MOVED_NOTE)).toBeNull();
    fireEvent.keyDown(stageItem("Món ngon chờ bạn"), { key: "ArrowDown" });
    expect(screen.getByText(HOOK_MOVED_NOTE)).toBeInTheDocument();
  });

  it("kịch bản kiểu mới: chữ có placement và kiểu chữ sẵn được đọc đúng", () => {
    setup({ detail: makeEditorTimeline() });
    fireEvent.click(row("Món ngon"));
    expect(screen.getByLabelText("Cỡ chữ")).toHaveValue("120");
    expect(screen.getByLabelText("Góc xoay")).toHaveValue("-6");
    expect(screen.getByText(HOOK_MOVED_NOTE)).toBeInTheDocument();
    expect(screen.getByLabelText("Kiểu chữ")).toHaveValue("13");
  });

  it("thêm chữ: dòng mới 'Chữ mới' được chọn, báo ra ngoài với placement giữa khung", () => {
    const { onOverlaysChange } = setup({ currentMs: 4000 });
    fireEvent.click(screen.getByRole("button", { name: "Thêm chữ" }));
    expect(screen.getByLabelText("Nội dung")).toHaveValue(NEW_TEXT);
    expect(within(screen.getByRole("list", { name: "Chữ trên video" })).getAllByRole("listitem")).toHaveLength(4);
    expect(lastOverlays(onOverlaysChange)[3]).toMatchObject({
      text: NEW_TEXT, start_ms: 4000, end_ms: 6500, style: "body", placement: { x: 0.5, y: 0.5 },
    });
  });

  it("xoá chữ: dòng biến mất, chữ mở đầu không có nút xoá", () => {
    const { onOverlaysChange } = setup();
    fireEvent.click(row("Nóng hổi"));
    fireEvent.click(screen.getByRole("button", { name: "Xoá chữ này" }));
    expect(within(screen.getByRole("list", { name: "Chữ trên video" })).getAllByRole("listitem")).toHaveLength(2);
    expect(lastOverlays(onOverlaysChange).map((o) => o.text)).toEqual(["Món ngon chờ bạn", "Ghé quán nhé"]);
    fireEvent.click(row("Món ngon"));
    expect(screen.queryByRole("button", { name: "Xoá chữ này" })).toBeNull();
  });

  it("chú thích và lời đọc sửa ở ô có sẵn (editTimelineText), chữ mở đầu không bị lặp ở đó", async () => {
    const { onSaved } = setup();
    expect(screen.queryByLabelText("Chữ mở đầu")).toBeNull();
    fireEvent.change(screen.getByLabelText("Chú thích"), { target: { value: "Ghé quán Vị An nhé" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    await waitFor(() => expect(api.editTimelineText).toHaveBeenCalledWith("tl-1", { caption: "Ghé quán Vị An nhé" }));
    expect(onSaved).toHaveBeenCalledWith({ id: "tl-1" }, { voiceover: false });
  });

  it("đã duyệt (khoá): không thêm, không xoá, không kéo, không sửa", () => {
    const { stage } = setup({ locked: true });
    expect(screen.getByRole("button", { name: "Thêm chữ" })).toBeDisabled();
    fireEvent.click(row("Nóng hổi"));
    expect(screen.getByLabelText("Nội dung")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Xoá chữ này" })).toBeDisabled();
    expect(within(stage).queryByLabelText("Sửa chữ trên khung")).toBeNull();
    expect(screen.getByText("Video đã được duyệt nên không sửa chữ được nữa.")).toBeInTheDocument();
  });

  it("không có dòng chữ nào: vẫn thêm được chữ đầu tiên", () => {
    const detail = makeLegacyEditorTimeline();
    detail.data.tracks.text = [];
    const { onOverlaysChange } = setup({ detail });
    expect(screen.getByText("Chưa có chữ nào trên video.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Thêm chữ" }));
    expect(lastOverlays(onOverlaysChange)).toHaveLength(1);
  });

  it("chữ do máy chủ đưa vào qua TimelineDetail của generated.ts cũng đọc được", () => {
    setup({ detail: asTimelineDetail(makeLegacyEditorTimeline()) });
    expect(stageItem("Ghé quán nhé")).toBeInTheDocument();
  });

  it("không đổi gì thì không báo ra ngoài (không gọi onOverlaysChange lúc mới dựng)", () => {
    const { onOverlaysChange } = setup();
    expect(onOverlaysChange).not.toHaveBeenCalled();
  });
});

describe("TextTab: bảng màu v3", () => {
  const OLD_PALETTE = /\b(?:slate|emerald|teal|amber|red|stone|sky|cyan|green|zinc|gray)-\d{2,3}\b/;

  it("sân, danh sách, panel và ô sửa tại chỗ dùng hex v3 (ô soạn chung với trang tạo video không nằm trong phạm vi này)", () => {
    const { container } = setup();
    const item = stageItem("Nóng hổi từng thìa");
    fireEvent.pointerDown(item, { clientX: 190, clientY: 472, pointerId: 1 });
    fireEvent.pointerUp(item, { pointerId: 1 });
    fireEvent.pointerDown(item, { clientX: 190, clientY: 472, pointerId: 1 });
    const inline = screen.getByLabelText("Sửa chữ trên khung");
    expect(inline.className).toContain("border-[#DDC5A5]");
    fireEvent.keyDown(inline, { key: "Escape" });
    fireEvent.change(screen.getByLabelText("Nội dung"), { target: { value: "" } });
    const tabBody = container.firstElementChild as HTMLElement;
    expect(tabBody.innerHTML).not.toMatch(OLD_PALETTE);
    expect(tabBody.innerHTML).toContain("#2A221E");
    expect(tabBody.innerHTML).toContain("#D9774A");
  });
});

describe("TextTab: sân khấu chỉ hiện chữ đang hiện ở mốc xem", () => {
  const onStage = (text: string) => within(screen.getByTestId("stage")).queryByText(text);

  it("có mốc xem: chỉ chữ đang hiện có trên sân khấu; chữ khác nằm mờ trong danh sách", () => {
    setup({ currentMs: 4000 });
    expect(onStage("Nóng hổi từng thìa")).toBeInTheDocument();
    expect(onStage("Món ngon chờ bạn")).toBeNull();
    expect(onStage("Ghé quán nhé")).toBeNull();
    expect(row("Nóng hổi").getAttribute("data-dimmed")).toBeNull();
    expect(row("Món ngon").getAttribute("data-dimmed")).toBe("true");
    expect(row("Ghé quán").getAttribute("data-dimmed")).toBe("true");
    // Chữ chưa hiện: nội dung #D8CEC3 (không làm mờ opacity), nhãn "… · hiện lúc a–b giây" (U-polish mục 7).
    expect(row("Món ngon").className).toContain("text-[#D8CEC3]");
    expect(row("Món ngon").className).not.toContain("opacity-60");
    expect(row("Món ngon")).toHaveTextContent("Chữ mở đầu · hiện lúc 0,0–2,5 giây");
    expect(row("Món ngon")).not.toHaveTextContent("Chưa hiện ở giờ này");
  });

  it("không truyền mốc xem: hiện hết như trước và không dòng nào bị mờ", () => {
    setup();
    for (const text of ["Món ngon chờ bạn", "Nóng hổi từng thìa", "Ghé quán nhé"]) expect(onStage(text)).toBeInTheDocument();
    expect(document.querySelector("[data-dimmed]")).toBeNull();
  });

  it("bấm dòng mờ: chọn chữ đó và nhảy tới giờ bắt đầu của nó; bấm dòng đang hiện thì không nhảy", () => {
    const onSeek = vi.fn();
    setup({ currentMs: 4000, onSeek });
    fireEvent.click(row("Ghé quán"));
    expect(onSeek).toHaveBeenCalledExactlyOnceWith(9500);
    expect(screen.getByLabelText("Nội dung")).toHaveValue("Ghé quán nhé");
    onSeek.mockClear();
    fireEvent.click(row("Nóng hổi"));
    expect(onSeek).not.toHaveBeenCalled();
  });

  it("đổi mốc xem thì chữ trên sân khấu đổi theo; chữ đang chọn mà chưa tới giờ thì không vẽ trên khung", () => {
    const view = setup({ currentMs: 4000 });
    fireEvent.click(row("Ghé quán"));
    expect(onStage("Ghé quán nhé")).toBeNull();
    view.rerender(
      <TextTab timelineId="tl-1" detail={makeLegacyEditorTimeline()} options={makeTextOptions()} currentMs={10000} />
    );
    expect(onStage("Ghé quán nhé")).toBeInTheDocument();
    expect(onStage("Nóng hổi từng thìa")).toBeNull();
  });

  it("không phát và có cảnh đang chọn: hiện chữ nằm trong khoảng của cảnh", () => {
    setup({ currentMs: 500, playing: false, sceneRange: { startMs: 2000, endMs: 4000 } });
    expect(onStage("Món ngon chờ bạn")).toBeInTheDocument();
    expect(onStage("Nóng hổi từng thìa")).toBeInTheDocument();
    expect(onStage("Ghé quán nhé")).toBeNull();
  });

  it("chữ thêm mới (bắt đầu tại mốc xem) hiện ngay trên sân khấu; không có chữ cấm", () => {
    const { container } = setup({ currentMs: 7000 });
    expect(onStage("Nóng hổi từng thìa")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Thêm chữ" }));
    expect(onStage(NEW_TEXT)).toBeInTheDocument();
    expectNoBannedWords(container);
  });
});

describe("TextTab: ô soạn chung mang màu phòng dựng", () => {
  it("khối 'Chữ trong video' dùng theme editor: không còn slate/emerald", () => {
    setup();
    const save = screen.getByRole("button", { name: "Lưu chữ" });
    expect(save.className).toContain("bg-[#9C5540]");
    expect(screen.getByLabelText("Chú thích").className).toContain("bg-[#2A221E]");
    expect(save.closest("section")?.className).toContain("bg-[#201A17]");
    expect(screen.getByText("Chữ trong video").closest("section")?.innerHTML).not.toMatch(/\b(?:slate|emerald)-\d{2,3}\b/);
  });
});

describe("TextTab: không báo thay đổi khi chưa sửa gì", () => {
  it("dựng lần đầu (kể cả trong StrictMode chạy hiệu ứng hai lần) không gọi onOverlaysChange", () => {
    const onOverlaysChange = vi.fn();
    render(
      <StrictMode>
        <TextTab timelineId="tl-1" detail={makeLegacyEditorTimeline()} options={makeTextOptions()} onOverlaysChange={onOverlaysChange} />
      </StrictMode>
    );
    expect(onOverlaysChange).not.toHaveBeenCalled();
  });
});
