import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { usePoll } from "./usePoll";

type Job = { status: string };
const finished = (job: Job) => job.status === "succeeded";
let visibility: DocumentVisibilityState = "visible";

const flush = async (ms = 0) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
};

describe("usePoll: tự hỏi trạng thái, không cần bấm Làm mới", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    visibility = "visible";
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("hỏi ngay, rồi mỗi chu kỳ, và dừng hẳn khi xong", async () => {
    const fetcher = vi
      .fn<() => Promise<Job>>()
      .mockResolvedValueOnce({ status: "running" })
      .mockResolvedValueOnce({ status: "succeeded" });
    const { result } = renderHook(() => usePoll("job-1", fetcher, finished, 3000));
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(result.current.data).toEqual({ status: "running" });
    expect(result.current.done).toBe(false);
    await flush(3000);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(result.current.done).toBe(true);
    await flush(30000);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it("không có key thì không hỏi gì", async () => {
    const fetcher = vi.fn<() => Promise<Job>>().mockResolvedValue({ status: "running" });
    renderHook(() => usePoll(null, fetcher, finished, 3000));
    await flush(10000);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("tab bị ẩn thì không hỏi; hiện lại thì hỏi ngay", async () => {
    visibility = "hidden";
    const fetcher = vi.fn<() => Promise<Job>>().mockResolvedValue({ status: "running" });
    renderHook(() => usePoll("job-1", fetcher, finished, 3000));
    await flush(10000);
    expect(fetcher).not.toHaveBeenCalled();
    visibility = "visible";
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it("không bao giờ gửi hai yêu cầu cùng lúc", async () => {
    const fetcher = vi.fn<() => Promise<Job>>(
      () => new Promise((resolve) => setTimeout(() => resolve({ status: "running" }), 10000))
    );
    renderHook(() => usePoll("job-1", fetcher, finished, 3000));
    await flush(9000);
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await flush(0);
    expect(fetcher).toHaveBeenCalledTimes(1);
    await flush(1000); // first answer arrives at 10 s
    await flush(3000); // next one is asked 3 s after the answer
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it("lỗi thì dừng và báo lỗi; restart hỏi lại mà vẫn giữ dữ liệu cũ", async () => {
    const fetcher = vi
      .fn<() => Promise<Job>>()
      .mockResolvedValueOnce({ status: "running" })
      .mockRejectedValueOnce(new Error("mất mạng"))
      .mockResolvedValueOnce({ status: "succeeded" });
    const { result } = renderHook(() => usePoll("job-1", fetcher, finished, 3000));
    await flush();
    await flush(3000);
    expect(result.current.error).toBeInstanceOf(Error);
    expect(result.current.data).toEqual({ status: "running" });
    await flush(30000);
    expect(fetcher).toHaveBeenCalledTimes(2);
    act(() => result.current.restart());
    expect(result.current.data).toEqual({ status: "running" });
    await flush();
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(result.current.error).toBeNull();
    expect(result.current.done).toBe(true);
  });

  it("đổi key thì bỏ dữ liệu cũ; rời trang thì thôi hỏi", async () => {
    const fetcher = vi.fn<() => Promise<Job>>().mockResolvedValue({ status: "running" });
    const { result, rerender, unmount } = renderHook(({ key }) => usePoll(key, fetcher, finished, 3000), {
      initialProps: { key: "job-1" as string | null },
    });
    await flush();
    expect(result.current.data).toEqual({ status: "running" });
    rerender({ key: null });
    expect(result.current.data).toBeNull();
    rerender({ key: "job-2" });
    await flush();
    const calls = fetcher.mock.calls.length;
    unmount();
    await flush(30000);
    expect(fetcher).toHaveBeenCalledTimes(calls);
  });
});
