import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import JobsTimelineView from "./JobsTimelineView";
import * as api from "@/lib/api";
import type { JobOut, JobLogs } from "@/lib/api";
import * as navigation from "next/navigation";

vi.mock("@/lib/api");
vi.mock("next/navigation", () => ({
  usePathname: vi.fn(() => "/jobs"),
}));

const mockJobs: JobOut[] = [
  {
    id: "job-101",
    kind: "source_analyze",
    status: "running",
    attempt: 1,
    max_attempts: 3,
    created_at: "2026-10-29T14:00:00Z",
    started_at: "2026-10-29T14:00:02Z",
    finished_at: null,
    last_error: null,
    result: null,
  },
  {
    id: "job-102",
    kind: "tts_generate",
    status: "failed",
    attempt: 2,
    max_attempts: 3,
    created_at: "2026-10-29T13:30:00Z",
    started_at: "2026-10-29T13:30:05Z",
    finished_at: "2026-10-29T13:31:10Z",
    last_error: "Bộ nhớ GPU tạm thời quá tải khi suy luận giọng đọc",
    result: null,
  },
  {
    id: "job-103",
    kind: "render_review",
    status: "succeeded",
    attempt: 1,
    max_attempts: 1,
    created_at: "2026-10-29T12:00:00Z",
    started_at: "2026-10-29T12:00:01Z",
    finished_at: "2026-10-29T12:05:00Z",
    last_error: null,
    result: { output_asset_id: "asset-render-103" },
  },
];

const mockLogs: JobLogs = {
  job_id: "job-101",
  lines: [
    "[INFO 2026-10-29T14:00:02Z] Bắt đầu trích xuất khung hình FFmpeg",
    "[INFO 2026-10-29T14:00:15Z] Đã phát hiện 6 điểm chuyển cảnh (cut detection)",
    "[DEBUG 2026-10-29T14:00:25Z] Tính toán embedding cho từng cảnh quay...",
  ],
  truncated: false,
};

describe("JobsTimelineView (Quản lý & Nhật ký công việc)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("hiển thị danh sách tiến độ các công việc với trạng thái và số lần thử (retry)", async () => {
    vi.mocked(api.getJobs).mockResolvedValue({ items: mockJobs, total: 3, limit: 50, offset: 0 });
    vi.mocked(api.getJobLogs).mockResolvedValue(mockLogs);

    render(<JobsTimelineView />);

    await waitFor(() => {
      expect(screen.getByText("Phân tích video nguồn")).toBeInTheDocument(); // source_analyze
    });

    expect(screen.getByText("Đang chạy")).toBeInTheDocument();
    expect(screen.getByText("Lần thử 1/3")).toBeInTheDocument();

    expect(screen.getByText("Tạo giọng đọc thuyết minh")).toBeInTheDocument(); // tts_generate
    expect(screen.getByText("Thất bại")).toBeInTheDocument();
    expect(screen.getByText("Lần thử 2/3 (sẽ tự động thử lại)")).toBeInTheDocument();
    expect(screen.getByText("Bộ nhớ GPU tạm thời quá tải khi suy luận giọng đọc")).toBeInTheDocument();

    expect(screen.getByText("Dựng bản duyệt (review)")).toBeInTheDocument();
    expect(screen.getByText("Thành công")).toBeInTheDocument();
  });

  it("việc dựng video (render_preview) giờ dựng luôn bản đầy đủ: không gọi là 'xem trước nhanh'", async () => {
    vi.mocked(api.getJobs).mockResolvedValue({
      items: [{ ...mockJobs[2], id: "job-render", kind: "render_preview" }],
      total: 1,
      limit: 50,
      offset: 0,
    });

    render(<JobsTimelineView />);

    expect(await screen.findByText("Dựng video")).toBeInTheDocument();
    expect(screen.queryByText(/xem trước nhanh/i)).toBeNull();
  });

  it("job lập kịch bản theo mẻ thất bại hiện nguyên thông báo 'không có clip nào có tên bắt đầu bằng'", async () => {
    vi.mocked(api.getJobs).mockResolvedValue({
      items: [
        {
          id: "job-batch-x",
          kind: "concept_generate",
          status: "failed",
          attempt: 1,
          max_attempts: 3,
          created_at: "2026-11-05T09:00:00Z",
          started_at: "2026-11-05T09:00:01Z",
          finished_at: "2026-11-05T09:00:02Z",
          last_error: "không có clip nào có tên bắt đầu bằng 'cha-ca'",
          result: null,
        },
      ],
      total: 1,
      limit: 50,
      offset: 0,
    });

    render(<JobsTimelineView />);

    await waitFor(() => {
      expect(
        screen.getByText("không có clip nào có tên bắt đầu bằng 'cha-ca'")
      ).toBeInTheDocument();
    });
  });

  it("cho phép xem nhật ký chi tiết (logs timeline) của một job khi click", async () => {
    vi.mocked(api.getJobs).mockResolvedValue({ items: mockJobs, total: 3, limit: 50, offset: 0 });
    vi.mocked(api.getJobLogs).mockResolvedValue(mockLogs);

    render(<JobsTimelineView />);

    await waitFor(() => {
      expect(screen.getByText("Phân tích video nguồn")).toBeInTheDocument();
    });

    const viewLogsBtn = screen.getByRole("button", { name: /xem nhật ký job-101/i });
    fireEvent.click(viewLogsBtn);

    await waitFor(() => {
      expect(api.getJobLogs).toHaveBeenCalledWith("job-101");
    });

    expect(screen.getByText(/Bắt đầu trích xuất khung hình FFmpeg/)).toBeInTheDocument();
    expect(screen.getByText(/Đã phát hiện 6 điểm chuyển cảnh/)).toBeInTheDocument();
  });

  it("hiển thị thông báo rỗng khi không có tác vụ nào đang chạy", async () => {
    vi.mocked(api.getJobs).mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });

    render(<JobsTimelineView />);

    await waitFor(() => {
      expect(screen.getByText(/hàng đợi công việc hiện đang trống/i)).toBeInTheDocument();
    });
  });

  it("trích xuất id tác vụ từ URL trình duyệt thay vì bị nướng cứng placeholder 'preview'", async () => {
    vi.mocked(navigation.usePathname).mockReturnValue("/jobs/job-real-999/");
    vi.mocked(api.getJobs).mockResolvedValue({ items: mockJobs, total: 3, limit: 50, offset: 0 });
    vi.mocked(api.getJobLogs).mockResolvedValue({
      job_id: "job-real-999",
      lines: ["[INFO] Nhật ký tác vụ từ URL"],
      truncated: false,
    });

    render(<JobsTimelineView jobId="preview" />);

    await waitFor(() => {
      expect(api.getJobLogs).toHaveBeenCalledWith("job-real-999");
    });
  });

  it("nút Thử lại chỉ hiện khi job lỗi (failed) và ẩn khi job chạy hoặc thành công (kiểm thử 2 chiều)", async () => {
    vi.mocked(api.getJobs).mockResolvedValue({ items: mockJobs, total: 3, limit: 50, offset: 0 });
    vi.mocked(api.retryJob).mockResolvedValue({
      id: "job-new-102",
      kind: "tts_generate",
      status: "queued",
      attempt: 0,
      max_attempts: 3,
      created_at: "2026-10-30T00:00:00Z",
    });

    render(<JobsTimelineView />);

    await waitFor(() => {
      expect(screen.getByText("Phân tích video nguồn")).toBeInTheDocument();
    });

    // Job running (job-101) không có nút Thử lại
    expect(screen.queryByRole("button", { name: /thử lại job-101/i })).toBeNull();

    // Job succeeded (job-103) không có nút Thử lại
    expect(screen.queryByRole("button", { name: /thử lại job-103/i })).toBeNull();

    // Job failed (job-102) CÓ nút Thử lại
    const retryBtn = screen.getByRole("button", { name: /thử lại job-102/i });
    expect(retryBtn).toBeInTheDocument();

    // Bấm Thử lại -> gọi api.retryJob("job-102")
    fireEvent.click(retryBtn);

    await waitFor(() => {
      expect(api.retryJob).toHaveBeenCalledWith("job-102");
    });
  });
});

describe("JobsTimelineView: việc đang chờ tài khoản Claude", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(navigation.usePathname).mockReturnValue("/jobs");
  });

  it("báo đang chờ Claude bằng câu của máy chủ và có nút Thử lại ngay", async () => {
    const waiting: JobOut = {
      id: "job-wait",
      kind: "concept_generate",
      status: "queued",
      attempt: 0,
      max_attempts: 3,
      created_at: "2026-11-07T03:00:00Z",
      last_error: "Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.",
      result: null,
      waiting_until: "2026-11-07T06:32:00Z",
    };
    vi.mocked(api.getJobs).mockResolvedValue({ items: [waiting], total: 1, limit: 100, offset: 0 });
    vi.mocked(api.retryJob).mockResolvedValue(waiting);
    render(<JobsTimelineView />);
    expect(await screen.findByText("Đang chờ Claude")).toBeInTheDocument();
    expect(screen.getByText("Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Thử lại ngay job-wait" }));
    await waitFor(() => expect(api.retryJob).toHaveBeenCalledWith("job-wait"));
  });
});
