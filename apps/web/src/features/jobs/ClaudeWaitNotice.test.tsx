import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ClaudeWaitNotice from "./ClaudeWaitNotice";
import * as api from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  retryJob: vi.fn(),
}));

const waiting = (id: string): api.JobOut => ({
  id,
  kind: "editorial_qc",
  status: "queued",
  attempt: 0,
  max_attempts: 3,
  created_at: "2026-11-07T03:00:00Z",
  last_error: "Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.",
  waiting_until: "2026-11-07T06:32:00Z",
});

describe("ClaudeWaitNotice (Thử lại ngay)", () => {
  beforeEach(() => {
    vi.mocked(api.retryJob).mockReset();
  });

  it("a job the worker already took (409 job_active) counts as retried and the rest still go", async () => {
    vi.mocked(api.retryJob)
      .mockRejectedValueOnce(new api.ApiError(409, "Tác vụ đang chạy, không cần thử lại.", "job_active", "job_active"))
      .mockResolvedValue(waiting("job-2"));
    const onRetried = vi.fn();
    render(<ClaudeWaitNotice jobs={[waiting("job-1"), waiting("job-2")]} onRetried={onRetried} />);
    fireEvent.click(screen.getByRole("button", { name: "Thử lại ngay" }));
    await waitFor(() => expect(onRetried).toHaveBeenCalledTimes(1));
    expect(api.retryJob).toHaveBeenCalledWith("job-1");
    expect(api.retryJob).toHaveBeenCalledWith("job-2");
    expect(screen.queryByText("Chưa thử lại được. Thử lại sau ít phút.")).toBeNull();
  });

  it("any other failure still says it could not retry", async () => {
    vi.mocked(api.retryJob).mockRejectedValue(new api.ApiError(500, ""));
    const onRetried = vi.fn();
    render(<ClaudeWaitNotice jobs={[waiting("job-1")]} onRetried={onRetried} />);
    fireEvent.click(screen.getByRole("button", { name: "Thử lại ngay" }));
    expect(await screen.findByText("Chưa thử lại được. Thử lại sau ít phút.")).toBeInTheDocument();
    expect(onRetried).not.toHaveBeenCalled();
  });
});
