import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import StepIdeas from "./StepIdeas";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const job = (over: Partial<api.JobOut> = {}): api.JobOut => ({
  id: "job-1",
  kind: "concept_generate",
  status: "running",
  attempt: 1,
  max_attempts: 3,
  created_at: "2026-11-06T03:00:00Z",
  ...over,
});
const concept = (id: string, over: Partial<api.ConceptOut> = {}): api.ConceptOut => ({
  id,
  pillar: "food_craving",
  summary: `Ý tưởng ${id}\nHook: Chữ mở đầu ${id}\nTóm tắt ${id}.`,
  status: "proposed",
  score: 0.9,
  created_at: "2026-11-06T02:00:00Z",
  ...over,
});
const timeline = (id: string, conceptId: string): api.TimelineSummary => ({
  id,
  concept_id: conceptId,
  script_id: `sc-${id}`,
  duration_ms: 12000,
  validation_status: "valid",
  needs_claim_review: false,
  featured: false,
  created_at: "2026-11-06T03:10:00Z",
});
const page = (items: api.TimelineSummary[] = []): api.TimelinePage => ({ items, total: items.length, limit: 200, offset: 0 });
const props = (over: Partial<React.ComponentProps<typeof StepIdeas>> = {}) => ({
  jobId: null,
  conceptId: null,
  onScriptQueued: vi.fn(),
  onOpenScript: vi.fn(),
  ...over,
});

describe("StepIdeas (bước ② Chọn ý tưởng)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getConcepts).mockResolvedValue([concept("c-1")]);
    vi.mocked(api.getTimelines).mockResolvedValue(page());
  });

  it("đang chạy: báo AI đang lên ý tưởng và thời gian đã chờ, tự hỏi trạng thái", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(job());
    render(<StepIdeas {...props({ jobId: "job-1" })} />);
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("AI đang lên ý tưởng…");
    expect(status).toHaveTextContent(/đã chờ/i);
    expect(api.getJobDetail).toHaveBeenCalledWith("job-1");
  });

  it("thất bại: hiện lý do của máy chủ và nút Thử lại hỏi lại trạng thái", async () => {
    vi.mocked(api.getJobDetail)
      .mockResolvedValueOnce(job({ status: "failed", last_error: "không có clip nào có tên bắt đầu bằng 'xyz'" }))
      .mockResolvedValue(job());
    vi.mocked(api.retryJob).mockResolvedValue(job({ status: "queued" }));
    render(<StepIdeas {...props({ jobId: "job-1" })} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("không có clip nào có tên bắt đầu bằng 'xyz'");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    await waitFor(() => expect(api.retryJob).toHaveBeenCalledWith("job-1"));
    expect(await screen.findByRole("status")).toHaveTextContent("AI đang lên ý tưởng…");
    expect(api.getJobDetail).toHaveBeenCalledTimes(2);
  });

  it("lỗi kỹ thuật thì thay bằng câu dễ hiểu; thiếu menu thì dẫn tới Cài đặt", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(
      job({ status: "failed", last_error: "concept_generate payload has an unknown pillar" })
    );
    const { unmount } = render(<StepIdeas {...props({ jobId: "job-1" })} />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("AI chưa làm xong việc này. Bấm “Thử lại”.");
    expect(alert).not.toHaveTextContent("payload");
    unmount();

    vi.mocked(api.getJobDetail).mockResolvedValue(
      job({ status: "failed", last_error: "Chưa có thực đơn đã duyệt nên hệ thống không kiểm tra được tên món." })
    );
    render(<StepIdeas {...props({ jobId: "job-1" })} />);
    expect(await screen.findByRole("link", { name: "Mở Cài đặt · Menu món" })).toHaveAttribute("href", "/settings#menu");
  });

  it("lên ý tưởng xong: tách 'Ý tưởng vừa lên' khỏi 'Ý tưởng trước đây'", async () => {
    vi.mocked(api.getConcepts).mockResolvedValue([
      concept("c-old", { created_at: "2026-11-05T02:00:00Z" }),
      concept("c-new", { created_at: "2026-11-06T03:00:30Z" }),
    ]);
    vi.mocked(api.getJobDetail).mockResolvedValue(job({ status: "succeeded" }));
    render(<StepIdeas {...props({ jobId: "job-1" })} />);
    const fresh = await screen.findByTestId("fresh-ideas");
    expect(within(fresh).getByRole("heading", { name: "Ý tưởng vừa lên" })).toBeInTheDocument();
    expect(within(fresh).getByRole("heading", { name: "Ý tưởng c-new" })).toBeInTheDocument();
    expect(within(fresh).queryByRole("heading", { name: "Ý tưởng c-old" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Ý tưởng trước đây" })).toBeInTheDocument();
  });

  it("viết kịch bản xong thì tự chuyển sang bước ③ của đúng kịch bản", async () => {
    let scripted = false;
    vi.mocked(api.getJobDetail).mockImplementation(async () => {
      scripted = true;
      return job({ id: "job-s", status: "succeeded" });
    });
    vi.mocked(api.getTimelines).mockImplementation(async () => page(scripted ? [timeline("tl-new", "c-1")] : []));
    const onOpenScript = vi.fn();
    render(<StepIdeas {...props({ jobId: "job-s", conceptId: "c-1", onOpenScript })} />);
    await waitFor(() => expect(onOpenScript).toHaveBeenCalledWith("tl-new", "replace"));
    expect(onOpenScript).toHaveBeenCalledTimes(1);
  });

  it("bấm Mở kịch bản thì mở ③ như một bước mới (không thay mục lịch sử)", async () => {
    vi.mocked(api.getTimelines).mockResolvedValue(page([timeline("tl-1", "c-1")]));
    const onOpenScript = vi.fn();
    render(<StepIdeas {...props({ onOpenScript })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Mở kịch bản" }));
    expect(onOpenScript).toHaveBeenCalledWith("tl-1");
  });

  it("bấm Viết kịch bản gọi scriptConcept, báo cho trang và ẩn nút của ý tưởng đó", async () => {
    const queued = job({ id: "job-script-1", status: "queued" });
    vi.mocked(api.scriptConcept).mockResolvedValue(queued);
    const onScriptQueued = vi.fn();
    render(<StepIdeas {...props({ onScriptQueued })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Viết kịch bản" }));
    await waitFor(() => expect(api.scriptConcept).toHaveBeenCalledWith("c-1"));
    expect(onScriptQueued).toHaveBeenCalledWith("c-1", queued);
    expect(screen.queryByRole("button", { name: "Viết kịch bản" })).toBeNull();
  });

  it("bấm Viết kịch bản hai lần liền (trước khi máy trả lời) chỉ gửi một yêu cầu", async () => {
    let answer: (job: api.JobOut) => void = () => undefined;
    vi.mocked(api.scriptConcept).mockImplementation(() => new Promise((resolve) => (answer = resolve)));
    const onScriptQueued = vi.fn();
    render(<StepIdeas {...props({ onScriptQueued })} />);
    const button = await screen.findByRole("button", { name: "Viết kịch bản" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(api.scriptConcept).toHaveBeenCalledTimes(1);
    await act(async () => answer(job({ id: "job-script-1", status: "queued" })));
    expect(onScriptQueued).toHaveBeenCalledTimes(1);
  });

  it("không viết được kịch bản: câu dễ hiểu, nút vẫn còn", async () => {
    vi.mocked(api.scriptConcept).mockRejectedValue(
      Object.assign(new Error("Ý tưởng đang ở trạng thái validated"), { code: "concept_not_proposed" })
    );
    render(<StepIdeas {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Viết kịch bản" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Ý tưởng này đã có kịch bản hoặc đang được viết.");
    expect(screen.getByRole("button", { name: "Viết kịch bản" })).toBeInTheDocument();
  });

  it("ý tưởng chưa có kịch bản ghi lý do bằng lời thường; ý tưởng có kịch bản có nút Mở kịch bản", async () => {
    vi.mocked(api.getConcepts).mockResolvedValue([
      concept("c-1"),
      concept("c-2", { status: "archived" }),
      concept("c-3", { status: "validated" }),
    ]);
    vi.mocked(api.getTimelines).mockResolvedValue(page([timeline("tl-3", "c-3")]));
    const onOpenScript = vi.fn();
    render(<StepIdeas {...props({ onOpenScript })} />);
    expect(await screen.findByText("Chưa có kịch bản. Bấm “Viết kịch bản” để AI viết.")).toBeInTheDocument();
    expect(screen.getByText("Ý tưởng này đã được cất đi.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mở kịch bản" }));
    expect(onOpenScript).toHaveBeenCalledWith("tl-3");
  });

  it("thẻ ghi chủ đề bằng từ trong bảng thuật ngữ", async () => {
    vi.mocked(api.getConcepts).mockResolvedValue([concept("c-1"), concept("c-2", { pillar: "brand_story" })]);
    render(<StepIdeas {...props()} />);
    expect(await screen.findByText("Món ăn")).toBeInTheDocument();
    expect(screen.getByText("Câu chuyện nhà hàng")).toBeInTheDocument();
  });

  it("không có chữ kỹ thuật", async () => {
    vi.mocked(api.getTimelines).mockResolvedValue(page([timeline("tl-1", "c-1")]));
    const { container, unmount } = render(<StepIdeas {...props()} />);
    await screen.findByRole("button", { name: "Mở kịch bản" });
    expectNoBannedWords(container);
    unmount();

    // Đang chạy.
    vi.mocked(api.getJobDetail).mockResolvedValue(job({ id: "job-1", status: "running" }));
    const running = render(<StepIdeas {...props({ jobId: "job-1" })} />);
    await screen.findByRole("status");
    expectNoBannedWords(running.container);
    running.unmount();

    // Việc thất bại (lỗi kỹ thuật được thay bằng câu dễ hiểu).
    vi.mocked(api.getJobDetail).mockResolvedValue(
      job({ id: "job-1", status: "failed", last_error: "concept_generate payload has an unknown pillar" })
    );
    const failed = render(<StepIdeas {...props({ jobId: "job-1" })} />);
    await screen.findByRole("alert");
    expectNoBannedWords(failed.container);
    failed.unmount();

    // Mất kết nối khi hỏi tiến độ.
    vi.mocked(api.getJobDetail).mockRejectedValue(new Error("Failed to fetch"));
    const offline = render(<StepIdeas {...props({ jobId: "job-1" })} />);
    await screen.findByText("Mất kết nối khi hỏi tiến độ.");
    expectNoBannedWords(offline.container);
  });

  it("việc viết kịch bản thất bại: thẻ ý tưởng hết 'Đang viết' và nút Viết kịch bản bấm lại được", async () => {
    vi.mocked(api.scriptConcept).mockResolvedValue(job({ id: "job-s", status: "queued" }));
    vi.mocked(api.getJobDetail).mockResolvedValue(
      job({ id: "job-s", status: "failed", last_error: "không có clip nào có tên bắt đầu bằng 'xyz'" })
    );
    const { rerender } = render(<StepIdeas {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Viết kịch bản" }));
    await waitFor(() => expect(api.scriptConcept).toHaveBeenCalledTimes(1));
    // Thẻ chuyển sang "Đang viết" sau khi yêu cầu được nhận (state đổi sau một lượt bất đồng bộ).
    await waitFor(() => expect(screen.queryByRole("button", { name: "Viết kịch bản" })).toBeNull());
    expect(screen.getByText(/Đang viết kịch bản/)).toBeInTheDocument();

    // Trang nhận việc vừa gửi và truyền xuống; việc thất bại.
    rerender(<StepIdeas {...props({ jobId: "job-s", conceptId: "c-1" })} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("không có clip nào có tên bắt đầu bằng 'xyz'");
    // Lời báo lỗi hiện trước, thẻ được trả về ở lượt cập nhật kế tiếp: chờ thẻ, không đọc ngay.
    await waitFor(() => expect(screen.queryByText(/Đang viết kịch bản/)).toBeNull());
    fireEvent.click(await screen.findByRole("button", { name: "Viết kịch bản" }));
    await waitFor(() => expect(api.scriptConcept).toHaveBeenCalledTimes(2));
    expect(api.scriptConcept).toHaveBeenLastCalledWith("c-1");
  });

  it("việc viết kịch bản bị huỷ cũng trả thẻ về trạng thái có nút Viết kịch bản", async () => {
    vi.mocked(api.scriptConcept).mockResolvedValue(job({ id: "job-s", status: "queued" }));
    vi.mocked(api.getJobDetail).mockResolvedValue(job({ id: "job-s", status: "cancelled" }));
    const { rerender } = render(<StepIdeas {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Viết kịch bản" }));
    await waitFor(() => expect(api.scriptConcept).toHaveBeenCalledTimes(1));
    // Chờ thẻ thật sự chuyển sang "Đang viết" trước, để việc nút quay lại không đúng suông.
    await waitFor(() => expect(screen.queryByRole("button", { name: "Viết kịch bản" })).toBeNull());
    rerender(<StepIdeas {...props({ jobId: "job-s", conceptId: "c-1" })} />);
    expect(await screen.findByRole("button", { name: "Viết kịch bản" })).toBeInTheDocument();
    expect(screen.queryByText(/Đang viết kịch bản/)).toBeNull();
  });

  it("lỗi hỏi tiến độ của việc trước không hiện cho việc mới", async () => {
    vi.mocked(api.getJobDetail).mockImplementation((id: string) =>
      id === "job-a" ? Promise.reject(new Error("Failed to fetch")) : new Promise<api.JobOut>(() => {})
    );
    const { rerender } = render(<StepIdeas {...props({ jobId: "job-a" })} />);
    expect(await screen.findByText("Mất kết nối khi hỏi tiến độ.")).toBeInTheDocument();
    rerender(<StepIdeas {...props({ jobId: "job-b", conceptId: "c-1" })} />);
    expect(await screen.findByRole("status")).toHaveTextContent("AI đang viết kịch bản…");
    expect(screen.queryByText("Mất kết nối khi hỏi tiến độ.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Hỏi lại" })).toBeNull();
  });

  it("đổi sang việc khác thì không dùng kết quả của việc trước (không tự chuyển bước nhầm)", async () => {
    let resolveSecond: (value: api.JobOut) => void = () => {};
    vi.mocked(api.getJobDetail).mockImplementation((id: string) =>
      id === "job-a"
        ? Promise.resolve(job({ id: "job-a", status: "succeeded" }))
        : new Promise<api.JobOut>((resolve) => {
            resolveSecond = resolve;
          })
    );
    vi.mocked(api.getConcepts).mockResolvedValue([concept("c-a"), concept("c-b")]);
    vi.mocked(api.getTimelines).mockResolvedValue(page([timeline("tl-a", "c-a")]));
    const onOpenScript = vi.fn();
    const { rerender } = render(<StepIdeas {...props({ jobId: "job-a", conceptId: "c-a", onOpenScript })} />);
    await waitFor(() => expect(onOpenScript).toHaveBeenCalledWith("tl-a", "replace"));
    onOpenScript.mockClear();

    // Việc mới (ý tưởng khác) chưa trả lời: bước này không được chuyển bước bằng kết quả cũ.
    rerender(<StepIdeas {...props({ jobId: "job-b", conceptId: "c-b", onOpenScript })} />);
    expect(await screen.findByRole("status")).toHaveTextContent("AI đang viết kịch bản…");
    expect(onOpenScript).not.toHaveBeenCalled();
    await act(async () => {
      resolveSecond(job({ id: "job-b", status: "running" }));
    });
  });
  it("thẻ ghi kiểu video của ý tưởng; kịch bản đã viết thì theo kiểu của kịch bản", async () => {
    vi.mocked(api.getConcepts).mockResolvedValue([
      concept("c-1", { format: "kitchen" }),
      concept("c-2", { format: "story" }),
    ]);
    vi.mocked(api.getTimelines).mockResolvedValue(page([{ ...timeline("tl-2", "c-2"), format: "slow_closeup" }]));
    render(<StepIdeas {...props()} />);
    expect(await screen.findByText("Hậu trường bếp")).toBeInTheDocument();
    expect(screen.getByText("Cận cảnh chậm")).toBeInTheDocument();
    expect(screen.queryByText("Kể chuyện món")).toBeNull();
    expect(screen.queryByText(/slow_closeup|kitchen/)).toBeNull();
  });

  it.each([
    "Clip mới chưa đủ cảnh để làm kiểu này (có 6, cần 8). Chọn Mới + cũ hoặc nhập thêm clip. Gợi ý kiểu khác: Kể chuyện món.",
    "Các clip đã chọn chưa đủ cảnh để làm kiểu này (có 3, cần 8). Chọn thêm clip.",
    "Chưa có ý tưởng nào theo kiểu “Top 3 món” tìm được đủ cảnh phù hợp (có 5, cần 12). Nhập hoặc phân tích thêm clip.",
    "Ý tưởng này theo kiểu “Cận cảnh chậm” mới tìm được 4 cảnh phù hợp (cần ít nhất 8). Nhập hoặc phân tích thêm clip.",
    "Kiểu “Top 3 món” cần cảnh có chữ hoặc lời nói tên ít nhất 3 món khác nhau; kho clip mới có 1 món.",
    "Các clip đã chọn không còn dùng được (đã xoá hoặc chưa xử lý xong). Tạo ý tưởng mới và chọn lại clip.",
    "Nguồn clip đã lưu của ý tưởng này bị hỏng. Tạo ý tưởng mới và chọn lại nguồn clip.",
    "Có clip đã chọn không còn trong kho hoặc chưa xử lý xong. Chọn lại clip.",
  ])("câu tiếng Việt của máy chủ được giữ nguyên: %s", async (text) => {
    vi.mocked(api.getJobDetail).mockResolvedValue(job({ status: "failed", last_error: text }));
    render(<StepIdeas {...props({ jobId: "job-1" })} />);
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("câu thiếu cảnh kiểu cũ bằng tiếng Anh được thay bằng câu dễ hiểu", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(
      job({ status: "failed", last_error: "no food_craving concept has enough eligible scenes (need 8); import or analyze more footage" })
    );
    render(<StepIdeas {...props({ jobId: "job-1" })} />);
    expect(
      await screen.findByText("Kho clip chưa đủ cảnh phù hợp để viết kịch bản. Nhập thêm clip hoặc chọn kiểu video khác.")
    ).toBeInTheDocument();
  });
});

describe("StepIdeas: AI chờ tài khoản Claude", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getConcepts).mockResolvedValue([concept("c-1")]);
    vi.mocked(api.getTimelines).mockResolvedValue(page());
  });

  const waiting = (last_error: string) =>
    job({ status: "queued", attempt: 0, waiting_until: "2026-11-07T06:32:00Z", last_error });

  it("hiện câu của máy chủ và nút Thử lại ngay; bấm thì gọi retryJob và hỏi lại", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValueOnce(waiting("Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.")).mockResolvedValue(job());
    vi.mocked(api.retryJob).mockResolvedValue(waiting("Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại."));
    render(<StepIdeas {...props({ jobId: "job-1" })} />);
    const status = await screen.findByTestId("claude-wait");
    expect(status).toHaveTextContent("Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.");
    expect(screen.queryByRole("alert")).toBeNull(); // a wait is not an error
    expectNoBannedWords(status);
    fireEvent.click(within(status).getByRole("button", { name: "Thử lại ngay" }));
    await waitFor(() => expect(api.retryJob).toHaveBeenCalledWith("job-1"));
    await waitFor(() => expect(api.getJobDetail).toHaveBeenCalledTimes(2));
  });

  it("vẫn tự hỏi tiến độ trong lúc chờ", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.mocked(api.getJobDetail).mockResolvedValue(waiting("Claude chưa đăng nhập (có thể đang đổi tài khoản). Hệ thống sẽ tự thử lại sau ít phút."));
      render(<StepIdeas {...props({ jobId: "job-1" })} />);
      expect(await screen.findByTestId("claude-wait")).toHaveTextContent("Claude chưa đăng nhập (có thể đang đổi tài khoản). Hệ thống sẽ tự thử lại sau ít phút.");
      const calls = vi.mocked(api.getJobDetail).mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(4100);
      });
      expect(vi.mocked(api.getJobDetail).mock.calls.length).toBeGreaterThan(calls);
    } finally {
      vi.useRealTimers();
    }
  });

  it("Thử lại ngay lỗi thì báo bằng lời dễ hiểu", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(waiting("Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại."));
    vi.mocked(api.retryJob).mockRejectedValue(new Error("boom_internal_code"));
    render(<StepIdeas {...props({ jobId: "job-1" })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Thử lại ngay" }));
    expect(await screen.findByText("Chưa thử lại được. Thử lại sau ít phút.")).toBeInTheDocument();
  });

  it("Thử lại làm ra job mới: báo trang đổi sang job mới; khi jobId đổi thì khung đỏ mất, băng đang chạy hiện", async () => {
    const onRetried = vi.fn();
    vi.mocked(api.getJobDetail)
      .mockResolvedValueOnce(job({ status: "failed", last_error: "Câu mở đầu quá dài, hãy thử lại." }))
      .mockResolvedValue(job({ id: "job-2", status: "queued" }));
    vi.mocked(api.retryJob).mockResolvedValue(job({ id: "job-2", status: "queued" }));
    const { rerender } = render(<StepIdeas {...props({ jobId: "job-1", onRetried })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Thử lại" }));
    await waitFor(() => expect(onRetried).toHaveBeenCalledWith(expect.objectContaining({ id: "job-2" })));
    expect(api.retryJob).toHaveBeenCalledWith("job-1");

    // The parent moves the page to job-2 (?job=): the red box goes, the running banner comes, job-2 is asked.
    rerender(<StepIdeas {...props({ jobId: "job-2", onRetried })} />);
    expect(await screen.findByRole("status")).toHaveTextContent("AI đang lên ý tưởng…");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Thử lại" })).toBeNull();
    expect(api.getJobDetail).toHaveBeenCalledWith("job-2");
    expect(vi.mocked(api.getJobDetail).mock.calls.filter(([id]) => id === "job-1")).toHaveLength(1);
  });

  it("bấm Thử lại ba lần khi yêu cầu chưa xong: chỉ gửi một lần, nút bị khoá và báo đang bận", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(job({ status: "failed", last_error: "Câu mở đầu quá dài, hãy thử lại." }));
    let answer!: (value: api.JobOut) => void;
    vi.mocked(api.retryJob).mockReturnValue(
      new Promise<api.JobOut>((resolve) => {
        answer = resolve;
      })
    );
    render(<StepIdeas {...props({ jobId: "job-1", onRetried: vi.fn() })} />);
    const button = await screen.findByRole("button", { name: "Thử lại" });
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.click(button);
    expect(api.retryJob).toHaveBeenCalledTimes(1);
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");

    await act(async () => answer(job({ status: "queued" })));
    await waitFor(() => expect(screen.getByRole("button", { name: "Thử lại" })).toBeEnabled());
    expect(screen.getByRole("button", { name: "Thử lại" })).not.toHaveAttribute("aria-busy", "true");
  });

  it("Thử lại mà máy chủ báo job_active (việc đã chạy): không hiện lỗi đỏ, hỏi lại trạng thái", async () => {
    vi.mocked(api.getJobDetail)
      .mockResolvedValueOnce(job({ status: "failed", last_error: "Câu mở đầu quá dài, hãy thử lại." }))
      .mockResolvedValue(job({ status: "running" }));
    vi.mocked(api.retryJob).mockRejectedValue(
      Object.assign(new Error("Việc này đang chạy."), { status: 409, code: "job_active" })
    );
    render(<StepIdeas {...props({ jobId: "job-1", onRetried: vi.fn() })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Thử lại" }));
    expect(await screen.findByRole("status")).toHaveTextContent("AI đang lên ý tưởng…");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText("Việc này đang chạy, chưa thử lại được.")).toBeNull();
    expect(api.getJobDetail).toHaveBeenCalledTimes(2);
  });

  it("Thử lại lỗi thì báo bằng lời dễ hiểu và nút bấm lại được", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(job({ status: "failed", last_error: "Câu mở đầu quá dài, hãy thử lại." }));
    vi.mocked(api.retryJob).mockRejectedValueOnce(new Error("boom_internal_code"));
    render(<StepIdeas {...props({ jobId: "job-1", onRetried: vi.fn() })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Thử lại" }));
    expect(await screen.findByText("Chưa thử lại được. Thử lại sau ít phút.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Thử lại" })).toBeEnabled();
  });
});

describe("StepIdeas: script đang ở trong kho", () => {
  const kho = (conceptId: string) => timeline(`kho-${conceptId}`, conceptId);
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getConcepts).mockResolvedValue([concept("c-1", { status: "validated" })]);
    vi.mocked(api.getTimelines).mockImplementation(async (params) => (params?.archived ? page([kho("c-1")]) : page()));
  });

  it("ý tưởng chỉ có kịch bản trong kho: ghi là đang ở kho, có Mở kho dẫn tới tab Kho; không có Mở kịch bản hay Viết kịch bản", async () => {
    render(<StepIdeas {...props()} />);
    expect(await screen.findByText("Kịch bản của ý tưởng này đang ở trong kho.")).toBeInTheDocument();
    expect(screen.getByText("Đang ở trong kho")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Mở kho: Ý tưởng c-1" })).toHaveAttribute("href", "/videos?tab=kho");
    expect(screen.queryByRole("button", { name: "Mở kịch bản" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Viết kịch bản" })).toBeNull();
    expect(screen.queryByText("Ý tưởng này chưa có kịch bản.")).toBeNull();
    expect(screen.queryByText("Chưa có kịch bản")).toBeNull();
  });

  it("ý tưởng có kịch bản chưa cất vẫn có Mở kịch bản và không có chỗ kho", async () => {
    vi.mocked(api.getTimelines).mockImplementation(async (params) => (params?.archived ? page([kho("c-1")]) : page([timeline("tl-1", "c-1")])));
    const onOpenScript = vi.fn();
    render(<StepIdeas {...props({ onOpenScript })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Mở kịch bản" }));
    expect(onOpenScript).toHaveBeenCalledWith("tl-1");
    expect(screen.queryByRole("link", { name: /^Mở kho/ })).toBeNull();
    expect(screen.queryByText("Kịch bản của ý tưởng này đang ở trong kho.")).toBeNull();
  });

  it("không đọc được kho thì ý tưởng hiện như trước, không báo lỗi", async () => {
    vi.mocked(api.getTimelines).mockImplementation(async (params) => {
      if (params?.archived) throw new Error("lỗi");
      return page();
    });
    render(<StepIdeas {...props()} />);
    expect(await screen.findByText("Ý tưởng này chưa có kịch bản.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^Mở kho/ })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("bộ lọc 'Chưa có kịch bản' không đếm ý tưởng đang ở kho", async () => {
    vi.mocked(api.getConcepts).mockResolvedValue([concept("c-1", { status: "validated" }), concept("c-2")]);
    render(<StepIdeas {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Chưa có kịch bản (1)" }));
    expect(screen.getByRole("button", { name: "Tất cả (2)" })).toBeInTheDocument();
    const cards = screen.getAllByTestId("idea-card");
    expect(cards).toHaveLength(1);
    expect(cards[0]).toHaveTextContent("Ý tưởng c-2");
  });
});
