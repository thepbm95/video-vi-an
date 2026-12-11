import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";
import EditWorkspace from "../EditWorkspace";
import { asTimelineDetail, makeEditorTimeline, transitionRulesFixture } from "../editorFixtures";
import type { ReviseBatchOut, TimelineDiff } from "./reviseApi";

const api = vi.hoisted(() => ({ reviseBatch: vi.fn(), getTimelineDiff: vi.fn(), getRevisionJob: vi.fn() }));
vi.mock("./reviseApi", async () => {
  const actual = await vi.importActual<typeof import("./reviseApi")>("./reviseApi");
  return { ...actual, ...api };
});

const open = (props: { batchRevise?: boolean } = {}) =>
  render(
    <EditWorkspace
      detail={asTimelineDetail(makeEditorTimeline())}
      title="Video thử"
      statusLabel="Chưa dựng"
      rules={transitionRulesFixture}
      {...props}
    />
  );

const footer = () => screen.getByRole("status", { name: "Góp ý đang chờ" }).parentElement as HTMLElement;
const cards = () => screen.getAllByRole("button", { name: /^Cảnh \d+, / });
const sendButton = () => within(footer()).getByRole("button", { name: /^(Gửi AI sửa tất cả|Đang gửi|Đã gửi)/ });
const markChange = () => fireEvent.click(screen.getByRole("button", { name: "Đổi cảnh" }));
const flush = async (ms = 0) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
};
const taken: ReviseBatchOut = { batch_id: "batch-1", job_id: "job-1", events: 1 };

beforeEach(() => {
  vi.useFakeTimers();
  api.reviseBatch.mockReset().mockResolvedValue(taken);
  api.getTimelineDiff.mockReset();
  api.getRevisionJob.mockReset().mockResolvedValue({ id: "job-1", status: "running" });
});
afterEach(() => {
  vi.useRealTimers();
});

describe("chân màn: bộ đếm và nút gửi gom", () => {
  it("cờ editorBatchRevise TẮT (đặt tắt rõ ràng; mặc định đã BẬT từ U13): nút gửi khoá, bấm không gọi API, bộ đếm vẫn chạy", async () => {
    open({ batchRevise: false });
    markChange();
    expect(footer()).toHaveTextContent("1 góp ý đang chờ");
    const button = sendButton();
    expect(button).toHaveTextContent("Gửi AI sửa tất cả (1)");
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("title", "Gửi gom chưa mở ở bản này.");
    fireEvent.click(button);
    await flush();
    expect(api.reviseBatch).not.toHaveBeenCalled();
  });

  it("cờ bật nhưng chưa có góp ý: nút khoá", () => {
    open({ batchRevise: true });
    expect(sendButton()).toHaveTextContent("Gửi AI sửa tất cả");
    expect(sendButton()).toBeDisabled();
  });

  it("bấm gửi gọi đúng 1 lần (kể cả bấm đúp), nút khoá và đổi chữ khi đang gửi", async () => {
    let finish: (value: ReviseBatchOut) => void = () => {};
    api.reviseBatch.mockReturnValue(new Promise<ReviseBatchOut>((resolve) => (finish = resolve)));
    open({ batchRevise: true });
    markChange();
    const button = sendButton();
    expect(button).toBeEnabled();
    fireEvent.click(button);
    fireEvent.click(button);
    await flush();
    expect(api.reviseBatch).toHaveBeenCalledTimes(1);
    const [timelineId, body] = api.reviseBatch.mock.calls[0];
    expect(timelineId).toBe(asTimelineDetail(makeEditorTimeline()).id);
    expect(body.scene_reviews).toEqual([{ clip_index: 0, verdict: "doi", reason_codes: [], note: null }]);
    expect(sendButton()).toHaveTextContent("Đang gửi…");
    expect(sendButton()).toBeDisabled();
    await act(async () => finish(taken));
  });

  it("gửi xong: 'AI đang sửa…' thay bộ đếm, nút thành 'Đã gửi N góp ý', vẫn chọn được cảnh khác, và hỏi việc theo chu kỳ", async () => {
    open({ batchRevise: true });
    markChange();
    fireEvent.click(sendButton());
    await flush();
    expect(footer()).toHaveTextContent("AI đang sửa theo góp ý của bạn — vẫn xem được các cảnh khác.");
    expect(footer()).not.toHaveTextContent("góp ý đang chờ");
    expect(sendButton()).toHaveTextContent("Đã gửi 1 góp ý");
    expect(sendButton()).toBeDisabled();
    expect(api.getRevisionJob).toHaveBeenCalledWith("job-1");
    const asked = api.getRevisionJob.mock.calls.length;
    fireEvent.click(cards()[2]);
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 3 / 4" })).toBeInTheDocument();
    await flush(4000);
    expect(api.getRevisionJob.mock.calls.length).toBeGreaterThan(asked);
    expect(api.reviseBatch).toHaveBeenCalledTimes(1);
  });

  it("AI sửa xong: báo xong và có nút mở bản mới (mã bản mới lấy từ kết quả việc)", async () => {
    api.getRevisionJob.mockResolvedValue({ id: "job-1", status: "succeeded", result: { timeline_id: "new-1" } });
    open({ batchRevise: true });
    markChange();
    fireEvent.click(sendButton());
    await flush();
    expect(footer()).toHaveTextContent("AI đã sửa xong.");
    expect(within(footer()).getByRole("link", { name: "Mở bản mới" })).toHaveAttribute("href", "/edit?timeline=new-1");
    expect(sendButton()).toBeDisabled();
  });

  it("xong: 'Mở bản mới' là nút chính #9C5540 chữ trắng 600 cao 36 bo 10, có chấm xanh 8px trước 'AI đã sửa xong.' (Neon K1)", async () => {
    api.getRevisionJob.mockResolvedValue({ id: "job-1", status: "succeeded", result: { timeline_id: "new-1" } });
    open({ batchRevise: true });
    markChange();
    fireEvent.click(sendButton());
    await flush();
    const link = within(footer()).getByRole("link", { name: "Mở bản mới" });
    expect(link).toHaveClass("bg-ed-primary", "border-ed-primary", "text-white", "font-semibold", "min-h-9", "rounded-[10px]", "px-3.5");
    expect(link).not.toHaveClass("bg-ed-sub");
    const dot = within(footer()).getByTestId("done-dot");
    expect(dot).toHaveClass("h-2", "w-2", "rounded-full", "bg-ed-ok");
    expect(dot.nextSibling).toHaveTextContent("AI đã sửa xong.");
  });

  it("AI sửa xong nhưng thiếu mã bản mới: không bịa đường dẫn", async () => {
    api.getRevisionJob.mockResolvedValue({ id: "job-1", status: "succeeded", result: null });
    open({ batchRevise: true });
    markChange();
    fireEvent.click(sendButton());
    await flush();
    expect(footer()).toHaveTextContent("AI đã sửa xong. Mở Video của tôi để xem bản mới.");
    expect(within(footer()).queryByRole("link", { name: "Mở bản mới" })).not.toBeInTheDocument();
  });

  it("AI sửa hỏng: hiện lý do bằng chữ thường, mở lại nút gửi để thử lần nữa", async () => {
    api.getRevisionJob.mockResolvedValue({ id: "job-1", status: "failed", last_error: "Kho clip chưa đủ cảnh phù hợp." });
    open({ batchRevise: true });
    markChange();
    fireEvent.click(sendButton());
    await flush();
    expect(within(footer()).getByRole("alert")).toHaveTextContent("Kho clip chưa đủ cảnh phù hợp.");
    expect(sendButton()).toBeEnabled();
    api.getRevisionJob.mockResolvedValue({ id: "job-2", status: "running" });
    api.reviseBatch.mockResolvedValue({ ...taken, job_id: "job-2" });
    fireEvent.click(sendButton());
    await flush();
    expect(api.reviseBatch).toHaveBeenCalledTimes(2);
    expect(footer()).toHaveTextContent("AI đang sửa theo góp ý của bạn");
  });

  it("lỗi tiếng Anh của việc không lọt ra: dùng câu thay thế", async () => {
    api.getRevisionJob.mockResolvedValue({ id: "job-1", status: "failed", last_error: "Traceback: ValueError in worker" });
    open({ batchRevise: true });
    markChange();
    fireEvent.click(sendButton());
    await flush();
    expect(within(footer()).getByRole("alert")).toHaveTextContent("AI chưa sửa xong được. Bạn bấm gửi lại để thử lần nữa.");
  });

  it("không hỏi được việc (mạng lỗi): nói chưa biết và có nút Kiểm tra lại", async () => {
    api.getRevisionJob.mockRejectedValueOnce(new Error("net")).mockResolvedValue({ id: "job-1", status: "running" });
    open({ batchRevise: true });
    markChange();
    fireEvent.click(sendButton());
    await flush();
    expect(within(footer()).getByRole("alert")).toHaveTextContent("Chưa biết AI đã sửa xong chưa.");
    fireEvent.click(within(footer()).getByRole("button", { name: "Kiểm tra lại" }));
    await flush();
    expect(api.getRevisionJob).toHaveBeenCalledTimes(2);
    expect(within(footer()).queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([
    [409, "revision_pending", "AI đang sửa kịch bản này theo góp ý trước. Chờ AI sửa xong rồi gửi thêm."],
    [422, "batch_empty", "Chưa có góp ý nào để gửi. Hãy ghi ít nhất một ý."],
  ])("máy chủ từ chối %i: hiện câu tiếng Việt của máy chủ, nút gửi mở lại, góp ý còn nguyên", async (status, code, message) => {
    api.reviseBatch.mockRejectedValue(new ApiError(status, message, code, code));
    open({ batchRevise: true });
    markChange();
    fireEvent.click(sendButton());
    await flush();
    expect(within(footer()).getByRole("alert")).toHaveTextContent(message);
    expect(sendButton()).toBeEnabled();
    expect(footer()).toHaveTextContent("1 góp ý đang chờ");
    expect(api.getRevisionJob).not.toHaveBeenCalled();
  });

  it("402: câu về lượt dùng AI", async () => {
    api.reviseBatch.mockRejectedValue(new ApiError(402, "Payment Required"));
    open({ batchRevise: true });
    markChange();
    fireEvent.click(sendButton());
    await flush();
    expect(within(footer()).getByRole("alert")).toHaveTextContent("Tài khoản AI chưa đủ lượt cho việc này. Hãy thử lại sau.");
  });

  it("nút giải thích '?' mở và đóng câu giải thích", () => {
    open({ batchRevise: true });
    const help = within(footer()).getByRole("button", { name: "Giải thích nút gửi" });
    expect(help).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(help);
    expect(help).toHaveAttribute("aria-expanded", "true");
    expect(footer()).toHaveTextContent("Góp ý được gom lại; bấm gửi một lần, AI sửa tất cả rồi báo bạn xem lại.");
    fireEvent.click(help);
    expect(footer()).not.toHaveTextContent("Góp ý được gom lại");
  });

  it("không có chữ kỹ thuật ở mọi trạng thái", async () => {
    const { container } = open({ batchRevise: true });
    expectNoBannedWords(container);
    markChange();
    fireEvent.click(sendButton());
    await flush();
    expectNoBannedWords(container);
  });
});

const diffAnswer = (over: Partial<TimelineDiff> = {}): TimelineDiff => ({
  timeline_id: "t1",
  changed: true,
  relation: "revision",
  total_changes: 3,
  previous_missing: false,
  previous_timeline_id: "t0",
  previous_preview_url: "/api/media/prev-preview",
  previous_review_url: null,
  scenes: [{ change: "removed", message: "Bỏ cảnh 2 (món chả).", scene_id: "s2", old_index: 1, new_index: null, keyframe_url: "/api/media/kf-2" }],
  texts: [{ change: "edited", message: "Sửa chữ mở đầu thành “Cơm nhà”.", style: "hook" }],
  transitions: [],
  effects: [],
  fields: [{ field: "caption", field_label: "Chú thích", message: "Đổi chú thích.", before: "a", after: "b" }],
  ...over,
});
const goFull = () => fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
const diffButton = () => within(footer()).getByRole("button", { name: "Xem AI đã đổi gì" });

describe("chân màn: Xem AI đã đổi gì và so trước/sau", () => {
  it("chỉ có nút ở chế độ Đầy đủ (như thiết kế v3)", () => {
    open();
    expect(within(footer()).queryByRole("button", { name: "Xem AI đã đổi gì" })).not.toBeInTheDocument();
    goFull();
    expect(diffButton()).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Đơn giản" }));
    expect(within(footer()).queryByRole("button", { name: "Xem AI đã đổi gì" })).not.toBeInTheDocument();
  });

  it("bấm mở bảng, hỏi máy chủ đúng 1 lần, liệt kê câu tiếng Việt của máy chủ theo nhóm", async () => {
    api.getTimelineDiff.mockResolvedValue(diffAnswer());
    open();
    goFull();
    fireEvent.click(diffButton());
    expect(screen.getByText("Đang xem AI đã đổi gì…")).toBeInTheDocument();
    await flush();
    expect(api.getTimelineDiff).toHaveBeenCalledTimes(1);
    expect(api.getTimelineDiff).toHaveBeenCalledWith(asTimelineDetail(makeEditorTimeline()).id);
    const dialog = screen.getByRole("dialog", { name: "AI đã đổi gì" });
    expect(dialog).toHaveTextContent("AI đã đổi 3 chỗ so với bản trước.");
    expect(dialog).toHaveTextContent("Bản này là bản AI sửa theo góp ý.");
    expect(within(dialog).getByText("Bỏ cảnh 2 (món chả).")).toBeInTheDocument();
    expect(within(dialog).getByText("Sửa chữ mở đầu thành “Cơm nhà”.")).toBeInTheDocument();
    expect(within(dialog).getByText("Đổi chú thích.")).toBeInTheDocument();
    expect(within(dialog).getByRole("heading", { name: "Cảnh" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("heading", { name: "Chuyển cảnh" })).not.toBeInTheDocument();
    expect(diffButton()).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(within(dialog).getByRole("button", { name: "Đóng" }));
    expect(screen.queryByRole("dialog", { name: "AI đã đổi gì" })).not.toBeInTheDocument();
  });

  it("hộp 'AI đã đổi gì': viền sáng, bóng sâu, đệm đáy 16, cao tối đa màn hình trừ 120 và cuộn (không cắt đáy khung Trước/Sau) (Neon K1)", async () => {
    api.getTimelineDiff.mockResolvedValue(diffAnswer());
    open();
    goFull();
    fireEvent.click(diffButton());
    await flush();
    const dialog = screen.getByRole("dialog", { name: "AI đã đổi gì" });
    expect(dialog).toHaveClass(
      "border-[rgba(221,197,165,0.35)]",
      "shadow-[0_18px_50px_rgba(0,0,0,0.65)]",
      "pb-4",
      "max-h-[calc(100vh-120px)]",
      "overflow-y-auto"
    );
    expect(dialog).not.toHaveClass("max-h-[70vh]");
  });

  it("nút đóng là × vuông 36x36 bo 10 (vẫn đọc là 'Đóng')", async () => {
    api.getTimelineDiff.mockResolvedValue(diffAnswer());
    open();
    goFull();
    fireEvent.click(diffButton());
    await flush();
    const close = within(screen.getByRole("dialog", { name: "AI đã đổi gì" })).getByRole("button", { name: "Đóng" });
    expect(close).toHaveTextContent("×");
    expect(close).toHaveClass("h-9", "w-9", "rounded-[10px]");
  });

  it("nút 'So trước / sau' khi bật: nền xanh ngọc 14%, viền #4FB3A6, chữ sáng (Neon K1)", async () => {
    api.getTimelineDiff.mockResolvedValue(diffAnswer());
    open();
    goFull();
    fireEvent.click(diffButton());
    await flush();
    const compare = screen.getByRole("button", { name: "So trước / sau" });
    expect(compare).not.toHaveClass("bg-[rgba(79,179,166,0.14)]");
    fireEvent.click(compare);
    expect(compare).toHaveClass("bg-[rgba(79,179,166,0.14)]", "border-ed-free", "text-ed-text");
    // Không còn lớp nền / viền cũ cùng thuộc tính (thứ tự CSS sẽ quyết định lớp nào thắng: ảnh chụp thật bắt được lỗi này).
    expect(compare).not.toHaveClass("bg-ed-sub");
    expect(compare).not.toHaveClass("border-ed-line2");
  });

  it("So trước / sau: hai cột, video bản trước từ máy chủ và video bản này từ nơi ghép", async () => {
    api.getTimelineDiff.mockResolvedValue(diffAnswer());
    render(
      <EditWorkspace
        detail={asTimelineDetail(makeEditorTimeline())}
        title="Video thử"
        statusLabel="Chưa dựng"
        rules={transitionRulesFixture}
        currentVideoUrl="/api/media/now-review"
      />
    );
    goFull();
    fireEvent.click(diffButton());
    await flush();
    const dialog = screen.getByRole("dialog", { name: "AI đã đổi gì" });
    const compare = within(dialog).getByRole("button", { name: "So trước / sau" });
    expect(compare).toHaveAttribute("aria-pressed", "false");
    expect(within(dialog).queryByLabelText("Video bản trước")).not.toBeInTheDocument();
    fireEvent.click(compare);
    expect(compare).toHaveAttribute("aria-pressed", "true");
    expect(within(dialog).getByLabelText("Video bản trước")).toHaveAttribute("src", "/api/media/prev-preview");
    expect(within(dialog).getByLabelText("Video bản này")).toHaveAttribute("src", "/api/media/now-review");
    expect(within(dialog).getByText("Trước")).toBeInTheDocument();
    expect(within(dialog).getByText("Sau")).toBeInTheDocument();
    fireEvent.click(compare);
    expect(within(dialog).queryByLabelText("Video bản trước")).not.toBeInTheDocument();
  });

  it("thiếu video thì nói thiếu, không bịa", async () => {
    api.getTimelineDiff.mockResolvedValue(diffAnswer({ previous_preview_url: null, previous_review_url: null }));
    open();
    goFull();
    fireEvent.click(diffButton());
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "So trước / sau" }));
    expect(screen.getByText("Bản trước chưa có video để xem lại.")).toBeInTheDocument();
    expect(screen.getByText("Video bản này chưa có để xem.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Video bản trước")).not.toBeInTheDocument();
  });

  it("video chưa được AI sửa lần nào: nói rõ, không có nút so", async () => {
    api.getTimelineDiff.mockResolvedValue({ timeline_id: "t1", changed: false, relation: null, total_changes: 0, previous_missing: false, scenes: [], texts: [], transitions: [], effects: [], fields: [] });
    open();
    goFull();
    fireEvent.click(diffButton());
    await flush();
    const dialog = screen.getByRole("dialog", { name: "AI đã đổi gì" });
    expect(dialog).toHaveTextContent("Video này chưa được AI sửa lần nào nên chưa có gì để so.");
    expect(within(dialog).queryByRole("button", { name: "So trước / sau" })).not.toBeInTheDocument();
  });

  it("bản trước đã bị xoá / AI chưa đổi gì: câu riêng", async () => {
    api.getTimelineDiff.mockResolvedValue(diffAnswer({ previous_missing: true, changed: false, total_changes: 0, scenes: [], texts: [], fields: [] }));
    open();
    goFull();
    fireEvent.click(diffButton());
    await flush();
    expect(screen.getByRole("dialog", { name: "AI đã đổi gì" })).toHaveTextContent("Bản trước đã bị xoá nên không so được.");
    fireEvent.click(screen.getByRole("button", { name: "Đóng" }));
    api.getTimelineDiff.mockResolvedValue(diffAnswer({ changed: false, total_changes: 0, scenes: [], texts: [], fields: [] }));
    fireEvent.click(diffButton());
    await flush();
    expect(screen.getByRole("dialog", { name: "AI đã đổi gì" })).toHaveTextContent("AI chưa đổi gì so với bản trước.");
  });

  it("lỗi tải: câu tiếng Việt và nút Thử lại", async () => {
    api.getTimelineDiff.mockRejectedValueOnce(new Error("Failed to fetch")).mockResolvedValue(diffAnswer());
    open();
    goFull();
    fireEvent.click(diffButton());
    await flush();
    const dialog = screen.getByRole("dialog", { name: "AI đã đổi gì" });
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Chưa xem được AI đã đổi gì. Hãy thử lại.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Thử lại" }));
    await flush();
    expect(api.getTimelineDiff).toHaveBeenCalledTimes(2);
    expect(within(screen.getByRole("dialog", { name: "AI đã đổi gì" })).getByText("Đổi chú thích.")).toBeInTheDocument();
  });

  it("câu của máy chủ có chữ kỹ thuật thì thay bằng câu chung", async () => {
    api.getTimelineDiff.mockResolvedValue(diffAnswer({ texts: [{ change: "edited", message: "text_edit on overlay_index 2", style: "hook" }] }));
    open();
    goFull();
    fireEvent.click(diffButton());
    await flush();
    const dialog = screen.getByRole("dialog", { name: "AI đã đổi gì" });
    expect(dialog).not.toHaveTextContent("overlay_index");
    expect(dialog).toHaveTextContent("Có một chỗ đã đổi.");
    expectNoBannedWords(dialog);
  });
});

describe("chân màn: cờ editorBatchRevise mặc định BẬT (U13)", () => {
  it("không truyền cờ: có góp ý thì nút gửi mở, bấm gửi gọi API đúng một lần", async () => {
    open();
    markChange();
    const button = sendButton();
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await flush();
    expect(api.reviseBatch).toHaveBeenCalledTimes(1);
  });
});
