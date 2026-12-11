import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import EditWorkspace from "../EditWorkspace";
import { asTimelineDetail, makeEditorTimeline, transitionRulesFixture } from "../editorFixtures";
import type { EditorTimelineDetail } from "../editorFixtures.types";
import { optionsFixture } from "./transitionFixtures";

const api = vi.hoisted(() => ({ getFormatTransitions: vi.fn(), setTransitions: vi.fn() }));
vi.mock("./transitionApi", () => api);

/** Bản server trả: các chuyển cảnh theo `transitions` (cảnh cuối luôn cắt). */
function answer(transitions: string[]): EditorTimelineDetail {
  const detail = makeEditorTimeline();
  detail.data.tracks.video = detail.data.tracks.video.map((clip, index) => ({ ...clip, transition_out: transitions[index] as typeof clip.transition_out }));
  return detail;
}

const open = () =>
  render(<EditWorkspace detail={asTimelineDetail(makeEditorTimeline())} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} />);

const diamonds = () => screen.getAllByTestId("transition-diamond");
const goFull = () => fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
const dialog = (from: number) => screen.findByRole("dialog", { name: `Chuyển từ cảnh ${from} sang cảnh ${from + 1}` });
const option = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}\\b`) });

beforeEach(() => {
  api.getFormatTransitions.mockReset().mockResolvedValue(optionsFixture());
  api.setTransitions.mockReset();
});

describe("popover chuyển cảnh trên dải cảnh", () => {
  it("ở chế độ Đơn giản không có hình thoi nên không mở được popover", () => {
    open();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.getFormatTransitions).not.toHaveBeenCalled();
  });

  it("bấm hình thoi mở popover và lấy danh sách theo kiểu video của kịch bản", async () => {
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    expect(diamonds()[0]).toHaveAttribute("aria-expanded", "true");
    const box = await dialog(1);
    expect(api.getFormatTransitions).toHaveBeenCalledWith("story");
    expect(await within(box).findByText("Đang dùng: Mờ chồng")).toBeInTheDocument();
    expect(await within(box).findAllByRole("button", { pressed: false })).not.toHaveLength(0);
    expect(within(box).getByText(/Chuyển cảnh mạnh: 2\/2/)).toBeInTheDocument();
  });

  it("bấm lại hình thoi, Huỷ hoặc Esc thì đóng, không gọi PATCH", async () => {
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    await dialog(1);
    fireEvent.click(diamonds()[0]);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(diamonds()[1]);
    fireEvent.keyDown(await dialog(2), { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.setTransitions).not.toHaveBeenCalled();
  });

  it("danh sách chỉ lấy một lần cho một kiểu video", async () => {
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    await dialog(1);
    await screen.findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    fireEvent.click(diamonds()[1]);
    await dialog(2);
    expect(api.getFormatTransitions).toHaveBeenCalledTimes(1);
  });

  it("tải danh sách lỗi: báo bằng chữ dễ hiểu, Thử lại tải được", async () => {
    api.getFormatTransitions.mockRejectedValueOnce(new Error("boom"));
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    const box = await dialog(1);
    expect(await within(box).findByText("Chưa tải được các kiểu chuyển cảnh. Bấm thử lại.")).toBeInTheDocument();
    fireEvent.click(within(box).getByRole("button", { name: "Thử lại" }));
    expect(await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" })).toBeInTheDocument();
    expect(api.getFormatTransitions).toHaveBeenCalledTimes(2);
  });

  it("áp dụng: gửi set_transition, popover đóng, hình thoi và bộ đếm theo bản server; câu báo hạ chuyển cảnh khác", async () => {
    api.setTransitions.mockResolvedValue({
      timeline: answer(["spin", "zoom", "dissolve", "cut"]),
      fixes: [{ code: "strong_transition_softened", clip_index: 2, message: "Chuyển cảnh sau cảnh 3 đã đổi thành mờ chồng: mỗi video chỉ giữ tối đa 2 chuyển cảnh mạnh." }],
    });
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    const box = await dialog(1);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Xoay tròn cảnh"));
    expect(within(box).getByRole("alert")).toHaveTextContent("Sẽ đổi “Vụt ngang nhoè” ở cảnh 3→4 thành Mờ chồng.");
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(api.setTransitions).toHaveBeenCalledWith(expect.any(String), [{ op: "set_transition", clip_index: 0, transition: "spin" }]);

    const notice = screen.getByRole("status", { name: "Thay đổi chuyển cảnh" });
    expect(notice).toHaveTextContent("Đã đổi chuyển cảnh từ cảnh 1 sang cảnh 2: Mờ chồng → Xoay tròn cảnh.");
    expect(notice).toHaveTextContent("Chuyển cảnh sau cảnh 3 đã đổi thành mờ chồng");
    expect(within(notice).getByRole("button", { name: "Hoàn tác" })).toBeInTheDocument();
    expect(diamonds()[0]).toHaveTextContent("Xoay tròn cảnh");
    expect(diamonds()[2]).toHaveTextContent("Mờ chồng");
    expect(diamonds()[0]).toHaveTextContent("đã đổi");
    expect(diamonds()[2]).toHaveTextContent("đã đổi");
    expect(screen.getByRole("status", { name: "Góp ý đang chờ" })).toHaveTextContent("2 chuyển cảnh đã đổi");
  });

  it("thanh báo có viền 1px nhạt và viền trái 3px: vàng khi server tự hạ cái khác, xanh ngọc khi đổi thường; nút × 36x36 bo 10 (U6-fix)", async () => {
    api.setTransitions.mockResolvedValueOnce({
      timeline: answer(["spin", "zoom", "dissolve", "cut"]),
      fixes: [{ code: "strong_transition_softened", clip_index: 2, message: "Chuyển cảnh sau cảnh 3 đã đổi thành mờ chồng." }],
    });
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    const box = await dialog(1);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Xoay tròn cảnh"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    const notice = await screen.findByRole("status", { name: "Thay đổi chuyển cảnh" });
    expect(notice).toHaveClass("border", "border-[rgba(221,197,165,0.28)]", "border-l-[3px]", "border-l-ed-warn");
    expect(notice).not.toHaveClass("border-l-ed-free");
    const close = within(notice).getByRole("button", { name: "Ẩn thông báo" });
    expect(close).toHaveClass("h-9", "w-9", "rounded-[10px]");
    expect(within(notice).getByRole("button", { name: "Hoàn tác" })).toHaveClass("min-h-9", "rounded-[10px]");
  });

  it("đổi thường (server không hạ cái nào): viền trái xanh ngọc (U6-fix)", async () => {
    api.setTransitions.mockResolvedValueOnce({ timeline: answer(["dissolve", "zoom", "whip", "cut"].map((id, at) => (at === 1 ? "fade_black" : id))), fixes: [] });
    open();
    goFull();
    fireEvent.click(diamonds()[1]);
    const box = await dialog(2);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Tối dần rồi sáng"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    const notice = await screen.findByRole("status", { name: "Thay đổi chuyển cảnh" });
    expect(notice).toHaveClass("border-l-[3px]", "border-l-ed-free");
    expect(notice).not.toHaveClass("border-l-ed-warn");
  });

  it("Hoàn tác trả cả cái vừa đổi lẫn cái bị hạ về giá trị cũ bằng set_transition", async () => {
    api.setTransitions
      .mockResolvedValueOnce({ timeline: answer(["spin", "zoom", "dissolve", "cut"]), fixes: [] })
      .mockResolvedValueOnce({ timeline: answer(["dissolve", "zoom", "whip", "cut"]), fixes: [] });
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    const box = await dialog(1);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Xoay tròn cảnh"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    const notice = await screen.findByRole("status", { name: "Thay đổi chuyển cảnh" });

    fireEvent.click(within(notice).getByRole("button", { name: "Hoàn tác" }));
    await waitFor(() => expect(screen.getByRole("status", { name: "Thay đổi chuyển cảnh" })).toHaveTextContent("Đã trả lại chuyển cảnh cũ."));
    expect(api.setTransitions).toHaveBeenLastCalledWith(expect.any(String), [
      { op: "set_transition", clip_index: 0, transition: "dissolve" },
      { op: "set_transition", clip_index: 2, transition: "whip" },
    ]);
    expect(diamonds()[0]).toHaveTextContent("Mờ chồng");
    expect(diamonds()[2]).toHaveTextContent("Vụt ngang nhoè");
    expect(screen.getByRole("status", { name: "Góp ý đang chờ" })).toHaveTextContent("0 góp ý đang chờ");
    expect(within(screen.getByRole("status", { name: "Thay đổi chuyển cảnh" })).queryByRole("button", { name: "Hoàn tác" })).not.toBeInTheDocument();
  });

  it("có mã sự kiện (E1-ids): Hoàn tác gửi MỘT thao tác revert_event với mã đó (máy chủ tự trả cả cái bị hạ)", async () => {
    api.setTransitions
      .mockResolvedValueOnce({
        timeline: answer(["spin", "zoom", "dissolve", "cut"]),
        fixes: [],
        event_ids: [
          { id: "ev-9", kind: "transition_change", op_index: 0 },
        ],
      })
      .mockResolvedValueOnce({ timeline: answer(["dissolve", "zoom", "whip", "cut"]), fixes: [], event_ids: [] });
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    const box = await dialog(1);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Xoay tròn cảnh"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    const notice = await screen.findByRole("status", { name: "Thay đổi chuyển cảnh" });

    fireEvent.click(within(notice).getByRole("button", { name: "Hoàn tác" }));
    await waitFor(() => expect(screen.getByRole("status", { name: "Thay đổi chuyển cảnh" })).toHaveTextContent("Đã trả lại chuyển cảnh cũ."));
    expect(api.setTransitions).toHaveBeenCalledTimes(2);
    expect(api.setTransitions).toHaveBeenLastCalledWith(expect.any(String), [{ op: "revert_event", event_id: "ev-9" }]);
    expect(diamonds()[0]).toHaveTextContent("Mờ chồng");
    expect(diamonds()[2]).toHaveTextContent("Vụt ngang nhoè");
    expect(screen.getByRole("status", { name: "Góp ý đang chờ" })).toHaveTextContent("0 góp ý đang chờ");
  });

  it("mã sự kiện nằm sau nhiều sự kiện: lấy sự kiện chuyển cảnh của thao tác đầu (op_index 0)", async () => {
    api.setTransitions
      .mockResolvedValueOnce({
        timeline: answer(["spin", "zoom", "dissolve", "cut"]),
        fixes: [],
        event_ids: [
          { id: "ev-other", kind: "effect_change", op_index: 0 },
          { id: "ev-late", kind: "transition_change", op_index: 3 },
          { id: "ev-ok", kind: "transition_change", op_index: 0 },
        ],
      })
      .mockResolvedValueOnce({ timeline: answer(["dissolve", "zoom", "whip", "cut"]), fixes: [] });
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    const box = await dialog(1);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Xoay tròn cảnh"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    const notice = await screen.findByRole("status", { name: "Thay đổi chuyển cảnh" });
    fireEvent.click(within(notice).getByRole("button", { name: "Hoàn tác" }));
    await waitFor(() => expect(api.setTransitions).toHaveBeenCalledTimes(2));
    expect(api.setTransitions).toHaveBeenLastCalledWith(expect.any(String), [{ op: "revert_event", event_id: "ev-ok" }]);
  });

  it("Hoàn tác bằng revert_event lỗi (đã hoàn tác rồi): báo câu tiếng Việt của máy chủ, nút Hoàn tác còn", async () => {
    api.setTransitions
      .mockResolvedValueOnce({ timeline: answer(["spin", "zoom", "dissolve", "cut"]), fixes: [], event_ids: [{ id: "ev-9", kind: "transition_change", op_index: 0 }] })
      .mockRejectedValueOnce(new Error("Thay đổi này đã được hoàn tác rồi."));
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    const box = await dialog(1);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Xoay tròn cảnh"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    const notice = await screen.findByRole("status", { name: "Thay đổi chuyển cảnh" });
    fireEvent.click(within(notice).getByRole("button", { name: "Hoàn tác" }));
    expect(await screen.findByText("Thay đổi này đã được hoàn tác rồi.")).toBeInTheDocument();
    expect(within(screen.getByRole("status", { name: "Thay đổi chuyển cảnh" })).getByRole("button", { name: "Hoàn tác" })).toBeEnabled();
  });

  it("áp dụng lỗi: popover ở lại, báo lỗi, không đổi gì", async () => {
    api.setTransitions.mockRejectedValue(new Error("edit_invalid"));
    open();
    goFull();
    fireEvent.click(diamonds()[1]);
    const box = await dialog(2);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Cắt thẳng"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    expect(await within(box).findByText("Chưa đổi được chuyển cảnh. Bấm thử lại.")).toBeInTheDocument();
    expect(screen.queryByRole("status", { name: "Thay đổi chuyển cảnh" })).not.toBeInTheDocument();
    expect(diamonds()[1]).toHaveTextContent("Phóng chuyển cảnh");
  });

  it("áp dụng lỗi có câu tiếng Việt của server thì hiện đúng câu đó", async () => {
    api.setTransitions.mockRejectedValue(new Error("Không đổi được vì video này đã được duyệt."));
    open();
    goFull();
    fireEvent.click(diamonds()[1]);
    const box = await dialog(2);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Cắt thẳng"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    expect(await within(box).findByText("Không đổi được vì video này đã được duyệt.")).toBeInTheDocument();
  });

  it("nút ẩn thông báo tắt thanh thông báo", async () => {
    api.setTransitions.mockResolvedValue({ timeline: answer(["cut", "zoom", "whip", "cut"]), fixes: [] });
    open();
    goFull();
    fireEvent.click(diamonds()[0]);
    const box = await dialog(1);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    fireEvent.click(option("Cắt thẳng"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    const notice = await screen.findByRole("status", { name: "Thay đổi chuyển cảnh" });
    fireEvent.click(within(notice).getByRole("button", { name: "Ẩn thông báo" }));
    expect(screen.queryByRole("status", { name: "Thay đổi chuyển cảnh" })).not.toBeInTheDocument();
  });

  it("không có chữ kỹ thuật trong popover và thanh thông báo", async () => {
    api.setTransitions.mockResolvedValue({ timeline: answer(["spin", "zoom", "dissolve", "cut"]), fixes: [{ code: "x", message: "Chuyển cảnh sau cảnh 3 đã đổi thành mờ chồng." }] });
    const { container } = open();
    goFull();
    fireEvent.click(diamonds()[0]);
    const box = await dialog(1);
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    expectNoBannedWords(container);
    fireEvent.click(option("Xoay tròn cảnh"));
    fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
    await screen.findByRole("status", { name: "Thay đổi chuyển cảnh" });
    expectNoBannedWords(container);
  });
});
