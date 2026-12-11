import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import JobWatchPanel from "./JobWatchPanel";
import { jobOutcome } from "./jobResult";

vi.mock("@/lib/api");

const mk = (over: Partial<api.JobOut>): api.JobOut =>
  ({
    id: "job-1",
    kind: "concept_generate",
    status: "running",
    attempt: 1,
    max_attempts: 3,
    created_at: new Date().toISOString(),
    result: null,
    last_error: null,
    waiting_until: null,
    ...over,
  }) as api.JobOut;

const handlers = () => ({ onSucceeded: vi.fn(), onRetried: vi.fn(), onStop: vi.fn() });

describe("JobWatchPanel: màn chờ ở cột phải", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSettings).mockResolvedValue(undefined as never);
  });

  it("Viết luôn đang chạy: ghi AI đang viết kịch bản, nút mở biên tập khoá, có Thôi xem ý tưởng trước", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(mk({}));
    const h = handlers();
    const { container } = render(<JobWatchPanel jobId="job-1" mode="write" {...h} />);
    expect(await screen.findByText("AI đang viết kịch bản…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Chờ AI viết xong" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Thôi, xem ý tưởng trước" }));
    expect(h.onStop).toHaveBeenCalledTimes(1);
    expect(h.onSucceeded).not.toHaveBeenCalled();
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });

  it("Xem ý tưởng trước đang chạy: ghi AI đang lên ý tưởng, không có nút Thôi", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(mk({}));
    render(<JobWatchPanel jobId="job-1" mode="ideas" {...handlers()} />);
    expect(await screen.findByText("AI đang lên ý tưởng…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Thôi, xem ý tưởng trước" })).toBeNull();
  });

  it("xong có kịch bản: báo xong, có link mở biên tập đúng mã, và gọi onSucceeded một lần", async () => {
    const job = mk({ status: "succeeded", result: { timeline_id: "tl-9" } });
    vi.mocked(api.getJobDetail).mockResolvedValue(job);
    const h = handlers();
    render(<JobWatchPanel jobId="job-1" mode="write" {...h} />);
    const link = await screen.findByRole("link", { name: "Mở màn biên tập" });
    expect(link).toHaveAttribute("href", "/edit?timeline=tl-9");
    expect(screen.getByText("AI đã viết xong kịch bản.")).toBeInTheDocument();
    await waitFor(() => expect(h.onSucceeded).toHaveBeenCalledTimes(1));
    expect(h.onSucceeded).toHaveBeenCalledWith(job, { timelineId: "tl-9", conceptId: null });
  });

  it("xong không có kịch bản (ý tưởng cần duyệt): onSucceeded nhận mã ý tưởng, không link mở biên tập", async () => {
    const job = mk({ status: "succeeded", result: { concept_ids: ["c-1"], idea_concept_id: "c-1", coverage_ok: false } });
    vi.mocked(api.getJobDetail).mockResolvedValue(job);
    const h = handlers();
    render(<JobWatchPanel jobId="job-1" mode="write" {...h} />);
    await waitFor(() => expect(h.onSucceeded).toHaveBeenCalledWith(job, { timelineId: null, conceptId: "c-1" }));
    expect(screen.queryByRole("link", { name: "Mở màn biên tập" })).toBeNull();
  });

  it("việc hỏng: hiện câu tiếng Việt và nút Thử lại; Thử lại lập việc mới thì báo cho màn theo dõi việc đó", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(mk({ status: "failed", last_error: "Kho clip chưa đủ cảnh phù hợp." }));
    const next = mk({ id: "job-2", status: "queued" });
    vi.mocked(api.retryJob).mockResolvedValue(next);
    const h = handlers();
    const { container } = render(<JobWatchPanel jobId="job-1" mode="ideas" {...h} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Kho clip chưa đủ cảnh phù hợp.");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    await waitFor(() => expect(h.onRetried).toHaveBeenCalledWith(next));
    expect(api.retryJob).toHaveBeenCalledWith("job-1");
    expectNoTechnicalCode(container);
  });

  it("lỗi kỹ thuật của việc hỏng không lọt ra: dùng câu thay thế", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(mk({ status: "failed", last_error: "claude_cli_failed khong doc duoc" }));
    render(<JobWatchPanel jobId="job-1" mode="ideas" {...handlers()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("AI chưa làm xong việc này. Bấm “Thử lại”.");
  });

  it("hỏi tiến độ lỗi mạng: báo mất kết nối và có nút Hỏi lại", async () => {
    vi.mocked(api.getJobDetail).mockRejectedValue(new Error("network"));
    render(<JobWatchPanel jobId="job-1" mode="ideas" {...handlers()} />);
    expect(await screen.findByText("Mất kết nối khi hỏi tiến độ.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hỏi lại" })).toBeInTheDocument();
  });

  it("việc đang chờ AI (hết lượt): hiện khung chờ AI, không hiện như lỗi", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(
      mk({ status: "queued", waiting_until: "2026-12-10T10:00:00Z", last_error: "Claude tạm hết lượt, máy sẽ tự chạy lại sau." })
    );
    render(<JobWatchPanel jobId="job-1" mode="write" {...handlers()} />);
    expect(await screen.findByTestId("claude-wait")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Thử lại" })).toBeNull();
  });
});

describe("jobOutcome", () => {
  it("đọc mã ý tưởng theo thứ tự storyboard, idea, concept, danh sách", () => {
    expect(jobOutcome({ result: { storyboard_concept_id: "a", idea_concept_id: "b" } }).conceptId).toBe("a");
    expect(jobOutcome({ result: { idea_concept_id: "b", concept_ids: ["z"] } }).conceptId).toBe("b");
    expect(jobOutcome({ result: { concept_id: "c" } }).conceptId).toBe("c");
    expect(jobOutcome({ result: { concept_ids: ["z", "y"] } }).conceptId).toBe("z");
    expect(jobOutcome({ result: null })).toEqual({ timelineId: null, conceptId: null });
    expect(jobOutcome({ result: { concept_ids: [3] } }).conceptId).toBeNull();
  });
});
