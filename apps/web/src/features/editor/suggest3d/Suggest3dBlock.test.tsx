import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords, expectNoTechnicalCode, openAllHelp } from "@/test/visibleText";
import Suggest3dBlock from "./Suggest3dBlock";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getSuggestions3d: vi.fn(),
  askSuggestions3d: vi.fn(),
  acceptSuggestion3d: vi.fn(),
  approveScriptFor3d: vi.fn(),
  rejectSuggestion3d: vi.fn(),
}));

const TL = "11111111-1111-4111-8111-111111111111";
const COPY = "22222222-2222-4222-8222-222222222222";
const FREE = "Miễn phí, chạy tại máy";

const item = (index: number, patch: Partial<api.Suggestion3dOut> = {}): api.Suggestion3dOut => ({
  index,
  clip_index: index + 1,
  kind: "overlay_3d",
  effect: "sparks2",
  label: "Tia lửa theo nhịp đảo",
  reason: "Cảnh đảo chảo có lửa.",
  status: "new",
  cost_label: FREE,
  ...patch,
});
const out = (patch: Partial<api.Suggestions3dOut> = {}): api.Suggestions3dOut => ({
  timeline_id: TL,
  asked: true,
  cost_label: FREE,
  mode: "copy",
  storyboard_approved: false,
  script_approved: false,
  invalidated_renders: [],
  suggestions: [item(0), item(1, { kind: "transition_3d", effect: "swirl", label: "Xoáy chuyển cảnh", reason: "Nối sang cảnh bày món." })],
  copy_timeline_id: null,
  ...patch,
});
const notAsked = () => out({ asked: false, suggestions: [] });
const apiError = (status: number, message: string, code?: string) => Object.assign(new Error(message), { status, code });

const mocked = vi.mocked(api);
const list = () => screen.getByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" });

describe("Suggest3dBlock", () => {
  beforeEach(() => vi.resetAllMocks());

  it("chưa hỏi: có nút Xin gợi ý và nhãn miễn phí; bấm thì gọi máy chủ và hiện tối đa 3 gợi ý", async () => {
    mocked.getSuggestions3d.mockResolvedValue(notAsked());
    mocked.askSuggestions3d.mockResolvedValue(out());
    render(<Suggest3dBlock timelineId={TL} />);
    expect(await screen.findByRole("heading", { level: 2, name: "Gợi ý hiệu ứng 3D" })).toBeInTheDocument();
    expect(screen.getByText(FREE)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Xin gợi ý" }));
    await waitFor(() => expect(mocked.askSuggestions3d).toHaveBeenCalledWith(TL));
    const rows = within(await screen.findByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" })).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("Cảnh 2")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Tia lửa theo nhịp đảo")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Cảnh đảo chảo có lửa.")).toBeInTheDocument();
    expect(within(rows[0]).getByText(FREE)).toBeInTheDocument();
    expect(within(rows[0]).getByText("Hiệu ứng phủ lên cảnh")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Chuyển cảnh 3D")).toBeInTheDocument();
    expect(within(rows[1]).getByRole("button", { name: "Dùng" })).toBeEnabled();
    expect(within(rows[1]).getByRole("button", { name: "Bỏ qua" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Xin gợi ý" })).not.toBeInTheDocument();
  });

  it("có bản mới: dòng giải thích luôn nằm phía trên nút 'Mở bản mới', kể cả khi mở lại video (U-polish mục 22)", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out({ suggestions: [item(0, { status: "hop" })], copy_timeline_id: COPY }));
    render(<Suggest3dBlock timelineId={TL} />);
    const link = await screen.findByRole("link", { name: "Mở bản mới" });
    const line = screen.getByText("Đã tạo bản mới có hiệu ứng 3D, bản đã duyệt giữ nguyên.");
    expect(line.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getAllByText("Đã tạo bản mới có hiệu ứng 3D, bản đã duyệt giữ nguyên.")).toHaveLength(1);
  });

  it("đã hỏi từ trước: hiện luôn danh sách đã lưu, không gọi AI", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out({ suggestions: [item(0, { status: "hop" }), item(1, { status: "bo" })], copy_timeline_id: COPY }));
    render(<Suggest3dBlock timelineId={TL} />);
    const rows = within(await screen.findByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" })).getAllByRole("listitem");
    expect(within(rows[0]).getByText("Đã dùng")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Đã bỏ qua")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Mở bản mới" })).toHaveAttribute("href", `/edit?timeline=${COPY}`);
    expect(mocked.askSuggestions3d).not.toHaveBeenCalled();
  });

  it("hỏi xong mà AI không thấy chỗ nào: nói rõ, không để khung trống", async () => {
    mocked.getSuggestions3d.mockResolvedValue(notAsked());
    mocked.askSuggestions3d.mockResolvedValue(out({ suggestions: [] }));
    render(<Suggest3dBlock timelineId={TL} />);
    fireEvent.click(await screen.findByRole("button", { name: "Xin gợi ý" }));
    expect(await screen.findByText("AI không thấy chỗ nào hợp dùng hiệu ứng 3D cho video này.")).toBeInTheDocument();
  });

  it("máy chủ từ chối hỏi (409: chưa duyệt hoặc 3D tắt): ẩn cả khối", async () => {
    mocked.getSuggestions3d.mockResolvedValue(notAsked());
    mocked.askSuggestions3d.mockRejectedValue(apiError(409, "Chỉ gợi ý hiệu ứng 3D cho video đã được duyệt.", "timeline_not_ready_for_3d"));
    const { container } = render(<Suggest3dBlock timelineId={TL} />);
    fireEvent.click(await screen.findByRole("button", { name: "Xin gợi ý" }));
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it("AI bận (503): giữ khối, hiện câu tiếng Việt của máy chủ và cho thử lại", async () => {
    mocked.getSuggestions3d.mockResolvedValue(notAsked());
    mocked.askSuggestions3d.mockRejectedValue(apiError(503, "Công cụ AI đang bận hoặc hết lượt. Hãy thử lại sau ít phút.", "ai_busy"));
    render(<Suggest3dBlock timelineId={TL} />);
    fireEvent.click(await screen.findByRole("button", { name: "Xin gợi ý" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Công cụ AI đang bận hoặc hết lượt.");
    expect(screen.getByRole("button", { name: "Xin gợi ý" })).toBeEnabled();
  });

  it("lỗi mạng khi hỏi: câu thay thế tiếng Việt, không lộ chữ lỗi gốc", async () => {
    mocked.getSuggestions3d.mockResolvedValue(notAsked());
    mocked.askSuggestions3d.mockRejectedValue(new TypeError("Failed to fetch"));
    render(<Suggest3dBlock timelineId={TL} />);
    fireEvent.click(await screen.findByRole("button", { name: "Xin gợi ý" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa hỏi được AI. Hãy thử lại sau ít phút.");
  });

  it("không đọc được gợi ý đã lưu (lỗi mạng): vẫn cho bấm Xin gợi ý; video không còn (404) thì ẩn", async () => {
    mocked.getSuggestions3d.mockRejectedValue(new TypeError("Failed to fetch"));
    const first = render(<Suggest3dBlock timelineId={TL} />);
    expect(await screen.findByRole("button", { name: "Xin gợi ý" })).toBeInTheDocument();
    first.unmount();
    mocked.getSuggestions3d.mockRejectedValue(apiError(404, "Không tìm thấy bản nháp."));
    const second = render(<Suggest3dBlock timelineId={TL} />);
    await waitFor(() => expect(mocked.getSuggestions3d).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(second.container).toBeEmptyDOMElement());
  });

  it("Dùng: tạo bản mới, nói rõ bản đã duyệt giữ nguyên và có nút mở bản mới", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out());
    mocked.acceptSuggestion3d.mockResolvedValue(out({ suggestions: [item(0, { status: "hop" }), item(1)], copy_timeline_id: COPY }));
    const onChanged = vi.fn();
    render(<Suggest3dBlock timelineId={TL} onChanged={onChanged} />);
    const rows = within(await screen.findByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" })).getAllByRole("listitem");
    fireEvent.click(within(rows[0]).getByRole("button", { name: "Dùng" }));
    await waitFor(() => expect(mocked.acceptSuggestion3d).toHaveBeenCalledWith(TL, 0));
    expect(await screen.findByText("Đã tạo bản mới có hiệu ứng 3D, bản đã duyệt giữ nguyên.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Mở bản mới" })).toHaveAttribute("href", `/edit?timeline=${COPY}`);
    expect(within(list()).getByText("Đã dùng")).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("Dùng mà máy chủ ghi lên chính video này (in_place): báo cần dựng lại, nhắc bản dựng cũ và tải lại video", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out());
    mocked.acceptSuggestion3d.mockResolvedValue(out({ suggestions: [item(0, { status: "hop" }), item(1)], copy_timeline_id: null, mode: "in_place", invalidated_renders: ["r-1"] }));
    const onChanged = vi.fn();
    render(<Suggest3dBlock timelineId={TL} onChanged={onChanged} />);
    const rows = within(await screen.findByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" })).getAllByRole("listitem");
    fireEvent.click(within(rows[0]).getByRole("button", { name: "Dùng" }));
    expect(await screen.findByText("Đã thêm hiệu ứng 3D, cần dựng lại để xem. Bản dựng cũ đã chuyển sang chờ sửa.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Mở bản mới" })).not.toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("Bỏ qua một gợi ý đã Dùng ở chế độ in_place: báo đã gỡ hiệu ứng và tải lại video", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out({ mode: "in_place", suggestions: [item(0, { status: "hop" })] }));
    mocked.rejectSuggestion3d.mockResolvedValue(out({ mode: "in_place", suggestions: [item(0, { status: "bo" })] }));
    const onChanged = vi.fn();
    render(<Suggest3dBlock timelineId={TL} onChanged={onChanged} />);
    fireEvent.click(await screen.findByRole("button", { name: "Gỡ ra" }));
    expect(await screen.findByText("Đã gỡ hiệu ứng 3D khỏi video, cần dựng lại để xem.")).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("U-state: gợi ý đã Dùng có dấu ✓ xanh trước 'Đã dùng' và nút 'Gỡ ra' (máy chủ cho gỡ), không còn nút Bỏ qua", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out({ suggestions: [item(0, { status: "hop" }), item(1)] }));
    render(<Suggest3dBlock timelineId={TL} />);
    const rows = within(await screen.findByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" })).getAllByRole("listitem");
    expect(within(rows[0]).queryByRole("button", { name: "Bỏ qua" })).not.toBeInTheDocument();
    expect(within(rows[0]).getByRole("button", { name: "Gỡ ra" })).toBeEnabled();
    const used = within(rows[0]).getByText("Đã dùng");
    const tick = within(used).getByText("✓");
    expect(tick).toHaveClass("text-ed-ok");
    expect(tick).toHaveAttribute("aria-hidden", "true");
    // Gợi ý chưa quyết định vẫn là Dùng / Bỏ qua.
    expect(within(rows[1]).getByRole("button", { name: "Bỏ qua" })).toBeInTheDocument();
    expect(within(rows[1]).queryByRole("button", { name: "Gỡ ra" })).not.toBeInTheDocument();
  });

  it("U-state: Gỡ ra ở chế độ bản mới gọi 'bỏ qua' của máy chủ và nói đã gỡ khỏi bản mới, không nói 'ghi lại lựa chọn Bỏ qua'", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out({ copy_timeline_id: COPY, suggestions: [item(0, { status: "hop" }), item(1)] }));
    mocked.rejectSuggestion3d.mockResolvedValue(out({ copy_timeline_id: COPY, suggestions: [item(0, { status: "bo" }), item(1)] }));
    const onChanged = vi.fn();
    render(<Suggest3dBlock timelineId={TL} onChanged={onChanged} />);
    fireEvent.click(await screen.findByRole("button", { name: "Gỡ ra" }));
    await waitFor(() => expect(mocked.rejectSuggestion3d).toHaveBeenCalledWith(TL, 0));
    expect(await screen.findByText("Đã gỡ hiệu ứng 3D khỏi bản mới, cần dựng lại bản đó để xem.")).toBeInTheDocument();
    expect(screen.queryByText("Đã ghi lại lựa chọn Bỏ qua.")).not.toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("U-state: video đã duyệt (huy hiệu 'Đã duyệt') thì không hỏi 'Kịch bản này ổn', dù máy chủ chưa ghi chế độ", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out({ asked: false, suggestions: [], mode: null, storyboard_approved: false, script_approved: false }));
    render(<Suggest3dBlock timelineId={TL} renderApproved />);
    expect(await screen.findByRole("button", { name: "Xin gợi ý" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /Kịch bản này ổn/ })).not.toBeInTheDocument();
  });

  it("U-state: video chưa duyệt gì (huy hiệu chưa là 'Đã duyệt') vẫn hỏi 'Kịch bản này ổn' như máy chủ báo", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out({ asked: false, suggestions: [], mode: null, storyboard_approved: false, script_approved: false }));
    render(<Suggest3dBlock timelineId={TL} renderApproved={false} />);
    expect(await screen.findByRole("button", { name: /Kịch bản này ổn/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Xin gợi ý" })).not.toBeInTheDocument();
  });

  it("mode copy: không tải lại video, chỉ mở bản mới", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out());
    mocked.acceptSuggestion3d.mockResolvedValue(out({ copy_timeline_id: COPY, suggestions: [item(0, { status: "hop" }), item(1)] }));
    const onChanged = vi.fn();
    render(<Suggest3dBlock timelineId={TL} onChanged={onChanged} />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Dùng" }))[0]);
    expect(await screen.findByRole("link", { name: "Mở bản mới" })).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("Bỏ qua: chỉ ghi quyết định, không có nút mở bản mới", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out());
    mocked.rejectSuggestion3d.mockResolvedValue(out({ suggestions: [item(0), item(1, { status: "bo" })] }));
    render(<Suggest3dBlock timelineId={TL} />);
    const rows = within(await screen.findByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" })).getAllByRole("listitem");
    fireEvent.click(within(rows[1]).getByRole("button", { name: "Bỏ qua" }));
    await waitFor(() => expect(mocked.rejectSuggestion3d).toHaveBeenCalledWith(TL, 1));
    expect(await screen.findByText("Đã bỏ qua")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Mở bản mới" })).not.toBeInTheDocument();
    expect(mocked.acceptSuggestion3d).not.toHaveBeenCalled();
  });

  it("Dùng bị từ chối (409: gợi ý không còn hợp): giữ khối, hiện câu của máy chủ", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out());
    mocked.acceptSuggestion3d.mockRejectedValue(apiError(409, "Gợi ý này không còn dùng được cho video này.", "suggestion_not_possible"));
    render(<Suggest3dBlock timelineId={TL} />);
    const rows = within(await screen.findByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" })).getAllByRole("listitem");
    fireEvent.click(within(rows[0]).getByRole("button", { name: "Dùng" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Gợi ý này không còn dùng được cho video này.");
    expect(screen.getByRole("heading", { name: "Gợi ý hiệu ứng 3D" })).toBeInTheDocument();
  });

  it("chữ lạ lọt qua máy chủ (từ cấm trong lý do) không hiện ra", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out({ suggestions: [item(0, { reason: "Dựa trên storyboard của job." })] }));
    render(<Suggest3dBlock timelineId={TL} />);
    await screen.findByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" });
    expect(screen.queryByText(/storyboard/)).not.toBeInTheDocument();
  });

  it("mọi chữ trên khối (kể cả lời giải thích) không có từ cấm hay mã kỹ thuật", async () => {
    mocked.getSuggestions3d.mockResolvedValue(out({ copy_timeline_id: COPY }));
    const { container } = render(<Suggest3dBlock timelineId={TL} />);
    await screen.findByRole("list", { name: "Danh sách gợi ý hiệu ứng 3D" });
    expect(openAllHelp(container)).toBe(1);
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });

  describe("video chưa duyệt gì (Viết luôn)", () => {
    const notReady = () => out({ asked: false, suggestions: [], mode: null, storyboard_approved: false, script_approved: false });

    it("chỉ hiện câu giải thích và nút Kịch bản này ổn; chưa có nút Xin gợi ý", async () => {
      mocked.getSuggestions3d.mockResolvedValue(notReady());
      render(<Suggest3dBlock timelineId={TL} />);
      expect(await screen.findByRole("button", { name: "Kịch bản này ổn — xem gợi ý 3D" })).toBeEnabled();
      expect(screen.getByText("Khi bạn thấy kịch bản ổn, bấm nút này để AI gợi ý chỗ dùng hiệu ứng 3D miễn phí.")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Xin gợi ý" })).not.toBeInTheDocument();
    });

    it("bấm nút: gọi duyệt kịch bản rồi hiện nút Xin gợi ý (không hỏi AI ngay)", async () => {
      mocked.getSuggestions3d.mockResolvedValue(notReady());
      mocked.approveScriptFor3d.mockResolvedValue(out({ asked: false, suggestions: [], mode: "in_place", script_approved: true }));
      render(<Suggest3dBlock timelineId={TL} />);
      fireEvent.click(await screen.findByRole("button", { name: "Kịch bản này ổn — xem gợi ý 3D" }));
      await waitFor(() => expect(mocked.approveScriptFor3d).toHaveBeenCalledWith(TL));
      expect(await screen.findByRole("button", { name: "Xin gợi ý" })).toBeEnabled();
      expect(screen.queryByRole("button", { name: "Kịch bản này ổn — xem gợi ý 3D" })).not.toBeInTheDocument();
      expect(mocked.askSuggestions3d).not.toHaveBeenCalled();
    });

    it("kịch bản còn mục cần xem (409): giữ nút và hiện câu của máy chủ", async () => {
      mocked.getSuggestions3d.mockResolvedValue(notReady());
      mocked.approveScriptFor3d.mockRejectedValue(apiError(409, "Kịch bản còn mục cần xem hoặc chưa kiểm xong nên chưa duyệt được.", "script_not_ready"));
      render(<Suggest3dBlock timelineId={TL} />);
      fireEvent.click(await screen.findByRole("button", { name: "Kịch bản này ổn — xem gợi ý 3D" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Kịch bản còn mục cần xem");
      expect(screen.getByRole("button", { name: "Kịch bản này ổn — xem gợi ý 3D" })).toBeEnabled();
    });

    it("đã duyệt bảng phân cảnh hoặc có bản dựng duyệt: không cần nút, vào thẳng Xin gợi ý", async () => {
      mocked.getSuggestions3d.mockResolvedValue(out({ asked: false, suggestions: [], mode: "in_place", storyboard_approved: true }));
      render(<Suggest3dBlock timelineId={TL} />);
      expect(await screen.findByRole("button", { name: "Xin gợi ý" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Kịch bản này ổn — xem gợi ý 3D" })).not.toBeInTheDocument();
    });
  });
});

describe("Suggest3dBlock: onItems chỉ đẩy mục đang hiện (K3 vòng 3)", () => {
  it("đã hỏi: đẩy tối đa 3 mục đang hiện", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue(out({ suggestions: [item(0), item(1), item(2), item(3)] }));
    const onItems = vi.fn();
    render(<Suggest3dBlock timelineId={TL} onItems={onItems} />);
    await waitFor(() => expect(onItems.mock.calls.at(-1)?.[0]).toHaveLength(3));
  });

  it("chưa hỏi: đẩy danh sách rỗng", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue(out({ asked: false, suggestions: [item(0)] }));
    const onItems = vi.fn();
    render(<Suggest3dBlock timelineId={TL} onItems={onItems} />);
    await screen.findByRole("button", { name: "Xin gợi ý" });
    expect(onItems.mock.calls.at(-1)?.[0]).toEqual([]);
  });

  it("kịch bản chưa được chủ duyệt (phải bấm duyệt trước): đẩy danh sách rỗng", async () => {
    vi.mocked(api.getSuggestions3d).mockResolvedValue(out({ asked: true, mode: null, storyboard_approved: false, script_approved: false, suggestions: [item(0)] }));
    const onItems = vi.fn();
    render(<Suggest3dBlock timelineId={TL} onItems={onItems} />);
    await waitFor(() => expect(onItems).toHaveBeenCalled());
    expect(onItems.mock.calls.at(-1)?.[0]).toEqual([]);
  });
});
