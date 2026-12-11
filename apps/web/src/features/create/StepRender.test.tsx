import { REVISE_REPORT_HINT_TEXT } from "@/lib/labels";
import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import StepRender, { RENDER_POLL_MS } from "./StepRender";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getTimelineDetail: vi.fn(),
    getJobDetail: vi.fn(),
    getJobs: vi.fn(),
    retryJob: vi.fn(),
    getReviewDetail: vi.fn(),
    approveReview: vi.fn(),
    reviseReview: vi.fn(),
    rejectReview: vi.fn(),
    getMenuItems: vi.fn(),
    reportTimeline: vi.fn(),
  };
});

const tl = (over: Partial<api.TimelineDetail> = {}): api.TimelineDetail => ({
  id: "tl-1",
  concept_id: "c-1",
  script_id: "sc-1",
  title: "Phở bò thố đá",
  hook: "Nóng hổi",
  caption: "Phở Vị An",
  hashtags: [],
  duration_ms: 12000,
  validation_status: "valid",
  needs_claim_review: false,
  featured: false,
  created_at: "2026-11-06T03:00:00Z",
  render_id: "render-1",
  render_status: "awaiting_human_review",
  data: {},
  lineage: { clips: [], timeline_id: "tl-1" },
  ...over,
});
const review = (over: Partial<api.ReviewDetail> = {}): api.ReviewDetail => ({
  id: "render-1",
  timeline_id: "tl-1",
  title: "Phở bò thố đá",
  status: "awaiting_human_review",
  hook: "Nóng hổi",
  caption: "Phở Vị An",
  hashtags: ["#ViAn"],
  preview_url: "/api/media/render-1-preview",
  review_url: "/api/media/render-1-review",
  download_url: null,
  caption_url: null,
  cover_url: null,
  updated_at: "2026-11-06T03:30:00Z",
  warnings: [],
  technical: {},
  editorial: null,
  lineage: { clips: [], timeline_id: "tl-1" },
  history: [],
  last_error: null,
  ...over,
});
const decision = (status: api.DecisionOut["status"], job_id: string | null = null): api.DecisionOut => ({
  render_id: "render-1",
  review_id: "rev-1",
  status,
  job_id,
});
const props = (over: Partial<React.ComponentProps<typeof StepRender>> = {}) => ({
  timelineId: "tl-1",
  renderJobId: null,
  onBackToScript: vi.fn(),
  onOpenTimeline: vi.fn(),
  ...over,
});
const setStatus = (status: api.RenderStatus) => {
  vi.mocked(api.getTimelineDetail).mockResolvedValue(tl({ render_status: status }));
  vi.mocked(api.getReviewDetail).mockResolvedValue(review({ status }));
};

describe("StepRender (bước ④ Dựng & tải)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setStatus("awaiting_human_review");
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("đang dựng: thanh tiến độ tự cập nhật tới khi chờ duyệt, không cần bấm gì", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(api.getTimelineDetail)
      .mockResolvedValueOnce(tl({ render_status: "rendering_review" }))
      .mockResolvedValue(tl());
    render(<StepRender {...props()} />);
    expect(await screen.findByRole("status")).toHaveTextContent("Đang dựng bản đầy đủ");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RENDER_POLL_MS);
    });
    expect(await screen.findByTestId("review-video-player")).toHaveAttribute("src", "/api/media/render-1-review");
    expect(api.getTimelineDetail).toHaveBeenCalledTimes(2);
  });

  it("vừa bấm dựng (job còn chờ) thì không coi lỗi của lần trước là kết quả", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue(tl({ render_status: "failed" }));
    vi.mocked(api.getJobDetail).mockResolvedValue({ id: "job-r1", status: "queued" } as api.JobOut);
    render(<StepRender {...props({ renderJobId: "job-r1" })} />);
    expect(await screen.findByRole("status")).toHaveTextContent("Đang chờ tới lượt dựng");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(api.getJobDetail).toHaveBeenCalledWith("job-r1");
  });

  it("lỗi khi dựng: lý do dễ hiểu và nút về bước ③ để dựng lại", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue(tl({ render_status: null, render_id: null }));
    vi.mocked(api.getJobDetail).mockResolvedValue({ id: "job-r1", status: "failed", last_error: "Không đọc được clip nguồn" } as api.JobOut);
    const onBackToScript = vi.fn();
    render(<StepRender {...props({ renderJobId: "job-r1", onBackToScript })} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Không đọc được clip nguồn");
    expect(screen.getByText("Lỗi khi dựng")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Về bước Xem kịch bản để dựng lại" }));
    expect(onBackToScript).toHaveBeenCalled();
  });

  it("video lỗi (không có job trong phiên): lỗi kỹ thuật thay bằng câu dự phòng", async () => {
    setStatus("failed");
    vi.mocked(api.getReviewDetail).mockResolvedValue(review({ status: "failed", last_error: "ffmpeg_exit: code 1" }));
    render(<StepRender {...props()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Máy chưa dựng được video này.");
  });

  it.each(["approved", "rejected", "revision_requested"] as const)(
    "LUẬT CỨNG: trạng thái %s thì không có nút Duyệt / Yêu cầu sửa / Từ chối",
    async (status) => {
      setStatus(status);
      render(<StepRender {...props()} />);
      await screen.findByTestId("video-status");
      expect(screen.queryByRole("button", { name: "Duyệt" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Yêu cầu sửa" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Từ chối" })).toBeNull();
    }
  );

  it("tải video lần đầu lỗi: báo lỗi kèm nút Thử lại; bấm thì tải lại và hiện video", async () => {
    vi.mocked(api.getReviewDetail).mockRejectedValueOnce(new Error("Mất kết nối máy chủ"));
    render(<StepRender {...props()} />);
    expect(await screen.findByText("Mất kết nối máy chủ")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    expect(await screen.findByRole("button", { name: "Duyệt" })).toBeInTheDocument();
    expect(screen.queryByText("Mất kết nối máy chủ")).toBeNull();
    expect(api.getReviewDetail).toHaveBeenCalledTimes(2);
  });

  it("LUẬT CỨNG: Duyệt với ghi chú trống gửi {} — máy không tự viết ghi chú", async () => {
    vi.mocked(api.approveReview).mockResolvedValue(decision("approved"));
    render(<StepRender {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Duyệt" }));
    await waitFor(() => expect(api.approveReview).toHaveBeenCalledWith("render-1", {}));
  });

  it("Duyệt với ghi chú do người gõ gửi đúng ghi chú đó", async () => {
    vi.mocked(api.approveReview).mockResolvedValue(decision("approved"));
    render(<StepRender {...props()} />);
    fireEvent.change(await screen.findByLabelText("Ghi chú duyệt (không bắt buộc)"), {
      target: { value: " Đẹp, đăng được. " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Duyệt" }));
    await waitFor(() => expect(api.approveReview).toHaveBeenCalledWith("render-1", { notes: "Đẹp, đăng được." }));
  });

  it("Yêu cầu sửa nhắc: muốn chỉ cảnh sai thì bấm Báo sai (chủ 2026-11-07 tìm không ra)", async () => {
    render(<StepRender {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Yêu cầu sửa" }));
    expect(screen.getByText(REVISE_REPORT_HINT_TEXT)).toBeInTheDocument();
  });

  it("LUẬT CỨNG: Yêu cầu sửa bắt buộc ghi chú; xong thì theo dõi kịch bản mới và mở nó", async () => {
    vi.mocked(api.reviseReview).mockResolvedValue(decision("revision_requested", "job-rev-1"));
    vi.mocked(api.getJobDetail).mockResolvedValue({
      id: "job-rev-1",
      status: "succeeded",
      result: { timeline_id: "tl-9" },
    } as unknown as api.JobOut);
    const onOpenTimeline = vi.fn();
    render(<StepRender {...props({ onOpenTimeline })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Yêu cầu sửa" }));
    const send = screen.getByRole("button", { name: "Gửi yêu cầu sửa" });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Cần sửa gì? (bắt buộc)"), { target: { value: "   " } });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Cần sửa gì? (bắt buộc)"), { target: { value: "Đổi cảnh 2" } });
    fireEvent.click(send);
    await waitFor(() => expect(api.reviseReview).toHaveBeenCalledWith("render-1", { notes: "Đổi cảnh 2" }));
    await waitFor(() => expect(onOpenTimeline).toHaveBeenCalledWith("tl-9"));
  });

  it("LUẬT CỨNG: Từ chối bắt buộc ghi chú do người gõ", async () => {
    vi.mocked(api.rejectReview).mockResolvedValue(decision("rejected"));
    render(<StepRender {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Từ chối" }));
    const confirm = screen.getByRole("button", { name: "Xác nhận từ chối" });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Lý do từ chối (bắt buộc)"), { target: { value: "Cảnh mờ" } });
    fireEvent.click(confirm);
    await waitFor(() => expect(api.rejectReview).toHaveBeenCalledWith("render-1", { notes: "Cảnh mờ" }));
  });

  it("đã duyệt: đúng MỘT khối tải về gồm Video (MP4), Chú thích, Ảnh bìa", async () => {
    setStatus("approved");
    vi.mocked(api.getReviewDetail).mockResolvedValue(
      review({
        status: "approved",
        download_url: "/api/reviews/render-1/video",
        caption_url: "/api/reviews/render-1/caption",
        cover_url: "/api/reviews/render-1/cover",
      })
    );
    render(<StepRender {...props()} />);
    const block = await screen.findByRole("region", { name: "Tải về" });
    expect(within(block).getByRole("link", { name: "Video (MP4)" })).toHaveAttribute("href", "/api/reviews/render-1/video");
    expect(within(block).getByRole("link", { name: "Chú thích" })).toHaveAttribute("href", "/api/reviews/render-1/caption");
    expect(within(block).getByRole("link", { name: "Ảnh bìa" })).toHaveAttribute("href", "/api/reviews/render-1/cover");
    expect(screen.getAllByRole("link", { name: /video \(mp4\)/i })).toHaveLength(1);
  });

  it("duyệt trong phiên: chờ chuẩn bị file tải về rồi mới hiện link", async () => {
    vi.mocked(api.approveReview).mockImplementation(async () => {
      setStatus("approved");
      return decision("approved", "job-export-1");
    });
    vi.mocked(api.getJobDetail).mockResolvedValue({ id: "job-export-1", status: "succeeded" } as api.JobOut);
    render(<StepRender {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Duyệt" }));
    expect(await screen.findByRole("link", { name: "Video (MP4)" })).toHaveAttribute("href", "/api/reviews/render-1/video");
    expect(api.getJobDetail).toHaveBeenCalledWith("job-export-1");
  });

  it("Kết quả AI kiểm tra gập sẵn, lời thường, không khoá thô", async () => {
    vi.mocked(api.getReviewDetail).mockResolvedValue(
      review({
        technical: { review: { status: "failed", findings: [{ code: "text_overflow", severity: "error", message: "x", at_ms: 5000 }] } },
        editorial: { result: { decision: "revise", summary: "Đoạn kết hơi yếu.", issues: [] } },
      })
    );
    const { container } = render(<StepRender {...props()} />);
    const details = await screen.findByTestId("ai-check");
    expect(details.tagName).toBe("DETAILS");
    expect(details).not.toHaveAttribute("open");
    expect(within(details).getByText("Chữ trên hình bị tràn khung (lúc 00:05)")).toBeInTheDocument();
    expect(within(details).getByText("Đoạn kết hơi yếu.")).toBeInTheDocument();
    expect(details.textContent).not.toMatch(/\[|text_overflow/);
    expectNoBannedWords(container);
  });

  it("mất kết nối giữa chừng khi đang dựng: giữ chặng cuối, báo mất kết nối và cho Hỏi lại", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(api.getTimelineDetail)
      .mockResolvedValueOnce(tl({ render_status: "rendering_review" }))
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValue(tl());
    render(<StepRender {...props()} />);
    await screen.findByText(/Đang dựng bản đầy đủ/);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RENDER_POLL_MS);
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("Mất kết nối");
    expect(screen.getByText(/Đang dựng bản đầy đủ/)).toBeInTheDocument();
    expect(screen.queryByText(/Trang tự cập nhật/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Hỏi lại" }));
    expect(await screen.findByTestId("review-video-player")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Hỏi lại" })).toBeNull();
  });

  it("duyệt xong mà hỏi việc chuẩn bị file bị mất kết nối: vẫn có link tải, kèm lời nhắn và Hỏi lại", async () => {
    vi.mocked(api.approveReview).mockImplementation(async () => {
      setStatus("approved");
      return decision("approved", "job-export-1");
    });
    vi.mocked(api.getJobDetail)
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValue({ id: "job-export-1", status: "succeeded" } as api.JobOut);
    render(<StepRender {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Duyệt" }));
    const block = await screen.findByRole("region", { name: "Tải về" });
    expect(await within(block).findByRole("alert")).toHaveTextContent("Mất kết nối");
    expect(within(block).queryByText("Đang chuẩn bị file tải về…")).toBeNull();
    expect(within(block).getByRole("link", { name: "Video (MP4)" })).toBeInTheDocument();
    fireEvent.click(within(block).getByRole("button", { name: "Hỏi lại" }));
    await waitFor(() => expect(within(block).queryByRole("button", { name: "Hỏi lại" })).toBeNull());
    expect(within(block).queryByRole("alert")).toBeNull();
    expect(api.getJobDetail).toHaveBeenCalledTimes(2);
  });

  it("yêu cầu sửa mà hỏi kịch bản mới bị mất kết nối: không chờ mãi, có Hỏi lại rồi mở kịch bản", async () => {
    vi.mocked(api.reviseReview).mockResolvedValue(decision("revision_requested", "job-rev-1"));
    vi.mocked(api.getJobDetail)
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValue({ id: "job-rev-1", status: "succeeded", result: { timeline_id: "tl-9" } } as unknown as api.JobOut);
    const onOpenTimeline = vi.fn();
    render(<StepRender {...props({ onOpenTimeline })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Yêu cầu sửa" }));
    fireEvent.change(screen.getByLabelText("Cần sửa gì? (bắt buộc)"), { target: { value: "Đổi cảnh 2" } });
    fireEvent.click(screen.getByRole("button", { name: "Gửi yêu cầu sửa" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Mất kết nối");
    expect(screen.queryByText(/AI đang viết kịch bản mới/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Hỏi lại" }));
    await waitFor(() => expect(onOpenTimeline).toHaveBeenCalledWith("tl-9"));
  });

  const approvedWith = (over: Partial<api.ReviewDetail> = {}) => {
    setStatus("approved");
    vi.mocked(api.getReviewDetail).mockResolvedValue(
      review({
        status: "approved",
        download_url: "/api/reviews/render-1/video",
        caption_url: "/api/reviews/render-1/caption",
        cover_url: "/api/reviews/render-1/cover",
        ...over,
      })
    );
  };

  it("ảnh bìa không tải được (404): ẩn ảnh, thay link Ảnh bìa bằng dòng chữ", async () => {
    approvedWith();
    render(<StepRender {...props()} />);
    const block = await screen.findByRole("region", { name: "Tải về" });
    fireEvent.error(within(block).getByAltText("Ảnh bìa video"));
    expect(within(block).queryByAltText("Ảnh bìa video")).toBeNull();
    expect(within(block).queryByRole("link", { name: "Ảnh bìa" })).toBeNull();
    expect(within(block).getByText("Chưa có ảnh bìa.")).toBeInTheDocument();
    expect(within(block).getByRole("link", { name: "Video (MP4)" })).toBeInTheDocument();
  });

  it("nhãn trạng thái có màu riêng: đã duyệt khác lỗi khác chờ duyệt", async () => {
    const classOf = async (status: api.RenderStatus) => {
      setStatus(status);
      const { unmount } = render(<StepRender {...props()} />);
      const cls = (await screen.findByTestId("video-status")).className;
      unmount();
      return cls;
    };
    const approved = await classOf("approved");
    const failed = await classOf("failed");
    const awaiting = await classOf("awaiting_human_review");
    expect(new Set([approved, failed, awaiting]).size).toBe(3);
  });

  it("bấm Duyệt hai lần liên tiếp trong cùng một nhịp chỉ gửi đúng một yêu cầu", async () => {
    vi.mocked(api.approveReview).mockResolvedValue(decision("approved"));
    render(<StepRender {...props()} />);
    const button = await screen.findByRole("button", { name: "Duyệt" });
    await act(async () => {
      fireEvent.click(button);
      fireEvent.click(button);
    });
    await waitFor(() => expect(api.approveReview).toHaveBeenCalledTimes(1));
  });

  it("Báo sai có ở bước ④: Chỉ gửi ghi bài học, video chờ duyệt vẫn xoá được", async () => {
    vi.mocked(api.getMenuItems).mockResolvedValue([]);
    vi.mocked(api.reportTimeline).mockResolvedValue({ feedback: { id: "fb-1" } as api.FeedbackOut, job: null, deleted: false });
    render(<StepRender {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Báo sai" }));
    const dialog = screen.getByRole("dialog", { name: "Báo sai" });
    expect(within(dialog).getByRole("button", { name: "Gửi và xoá kịch bản" })).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Khác" }));
    fireEvent.change(within(dialog).getByLabelText("Lý do (bắt buộc)"), { target: { value: "Nhạc không hợp" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Chỉ gửi" }));
    await waitFor(() => expect(api.reportTimeline).toHaveBeenCalledWith("tl-1", expect.objectContaining({ kind: "other", action: "none" })));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Báo sai" })).toBeNull());
    expect(screen.getByRole("status")).toHaveTextContent("Đã ghi bài học. Xem ở Cài đặt > Bài học đã ghi");
  });

  it("video đã duyệt: Báo sai vẫn có nhưng không xoá được", async () => {
    setStatus("approved");
    vi.mocked(api.getMenuItems).mockResolvedValue([]);
    render(<StepRender {...props()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Báo sai" }));
    expect(screen.queryByRole("button", { name: "Gửi và xoá kịch bản" })).toBeNull();
  });
});

describe("StepRender: AI xem lại nội dung đang chờ tài khoản Claude", () => {
  const waitingQc = (id: string): api.JobOut => ({
    id,
    kind: "editorial_qc",
    status: "queued",
    attempt: 0,
    max_attempts: 3,
    created_at: "2026-11-07T03:00:00Z",
    waiting_until: "2026-11-07T06:32:00Z",
    last_error: "Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.",
  });

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("hiện câu chờ và nút Thử lại ngay; bấm thì chạy lại các bước đang chờ", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue(tl({ render_status: "editorial_qc" }));
    vi.mocked(api.getJobs).mockResolvedValue({
      items: [waitingQc("qc-1"), { ...waitingQc("qc-2"), waiting_until: null }],
      total: 2,
      limit: 20,
      offset: 0,
    });
    vi.mocked(api.retryJob).mockResolvedValue(waitingQc("qc-1"));
    render(<StepRender {...props()} />);
    const status = await screen.findByTestId("claude-wait");
    expect(status).toHaveTextContent("Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.");
    expect(api.getJobs).toHaveBeenCalledWith({ kind: "editorial_qc", status: "queued", limit: 20 });
    fireEvent.click(within(status).getByRole("button", { name: "Thử lại ngay" }));
    await waitFor(() => expect(api.retryJob).toHaveBeenCalledWith("qc-1"));
    expect(api.retryJob).not.toHaveBeenCalledWith("qc-2");
  });

  it("không hỏi danh sách việc khi video không ở bước AI xem lại", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue(tl({ render_status: "rendering_review" }));
    render(<StepRender {...props()} />);
    expect(await screen.findByRole("status")).toBeInTheDocument();
    expect(api.getJobs).not.toHaveBeenCalled();
    expect(screen.queryByTestId("claude-wait")).toBeNull();
  });
});
