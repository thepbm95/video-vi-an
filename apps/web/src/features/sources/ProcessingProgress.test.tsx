import { render, screen, waitFor, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import ProcessingProgress from "./ProcessingProgress";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const counts = (succeeded: number, queued: number, running = 0, failed = 0) => ({
  succeeded,
  queued,
  running,
  failed,
  total: succeeded + queued + running + failed,
});

type StageCounts = ReturnType<typeof counts> & { failedClips?: number };

function mockByKind(byKind: Record<string, StageCounts>) {
  vi.mocked(api.getJobCountsByKind).mockResolvedValue(byKind);
}

describe("ProcessingProgress (tiến độ nhập, phân tích, chuẩn bị tìm cảnh)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("hiện số đã xong trên tổng cho từng bước, lấy từ số đếm thật của hàng đợi", async () => {
    mockByKind({
      source_import: counts(94, 0),
      source_analyze: counts(54, 39, 1),
      source_index: counts(0, 54),
    });
    render(<ProcessingProgress />);

    await waitFor(() => {
      expect(screen.getByTestId("done-source_analyze")).toHaveTextContent("54/94 xong");
    });
    expect(screen.getByTestId("done-source_import")).toHaveTextContent("94/94 xong");
    expect(screen.getByTestId("done-source_index")).toHaveTextContent("0/54 xong");
    const bars = screen.getAllByRole("progressbar");
    expect(bars).toHaveLength(3);
    expect(bars[1]).toHaveAttribute("aria-valuenow", "57");
    expect(screen.getByText(/đang chạy 1/)).toBeInTheDocument();
    expect(screen.getByText(/đang chờ 39/)).toBeInTheDocument();
    expect(screen.queryByText(/clip xử lý lỗi/)).not.toBeInTheDocument();
  });

  it("tự cập nhật sau mỗi 5 giây mà không cần bấm nút", async () => {
    vi.useFakeTimers();
    mockByKind({
      source_import: counts(94, 0),
      source_analyze: counts(10, 84),
      source_index: counts(0, 10),
    });
    render(<ProcessingProgress />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(screen.getByTestId("done-source_analyze")).toHaveTextContent("10/94 xong");

    mockByKind({
      source_import: counts(94, 0),
      source_analyze: counts(60, 34),
      source_index: counts(5, 55),
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    expect(screen.getByTestId("done-source_analyze")).toHaveTextContent("60/94 xong");
    expect(screen.getByTestId("done-source_index")).toHaveTextContent("5/60 xong");
  });

  it("đếm lỗi theo clip: retry đã thành công thì không báo lỗi, dù còn tác vụ lỗi cũ", async () => {
    mockByKind({
      source_import: { ...counts(94, 0, 0, 3), failedClips: 0 },
      source_analyze: counts(90, 0, 0, 4),
      source_index: counts(0, 0),
    });
    render(<ProcessingProgress />);

    await waitFor(() => {
      expect(screen.getByTestId("done-source_import")).toHaveTextContent("94/97 xong");
    });
    expect(screen.queryByText(/clip xử lý lỗi/)).not.toBeInTheDocument();
  });

  it("thanh từng bước chỉ tô vàng khi còn clip lỗi thật: retry xong thì hết vàng", async () => {
    mockByKind({
      source_import: { ...counts(94, 0, 0, 3), failedClips: 0 },
      source_analyze: { ...counts(90, 0, 0, 4), failedClips: 0 },
      source_index: counts(0, 0),
    });
    const { unmount } = render(<ProcessingProgress />);
    await screen.findByTestId("done-source_import");
    for (const stage of ["source_import", "source_analyze"]) {
      const fill = document.querySelector(`[data-stage="${stage}"] [role="progressbar"] > div`);
      expect(fill?.className).not.toContain("bg-amber-500");
    }
    expect(screen.getByTestId("done-source_import").parentElement).toHaveTextContent("✓");
    unmount();

    mockByKind({
      source_import: { ...counts(94, 0, 0, 3), failedClips: 2 },
      source_analyze: { ...counts(90, 0, 0, 4), failedClips: 2 },
      source_index: counts(0, 0),
    });
    render(<ProcessingProgress />);
    await screen.findByTestId("done-source_import");
    const fill = document.querySelector('[data-stage="source_import"] [role="progressbar"] > div');
    expect(fill?.className).toContain("bg-amber-500");
  });

  it("báo số clip lỗi, không phải số tác vụ lỗi", async () => {
    mockByKind({
      source_import: { ...counts(94, 0, 0, 2), failedClips: 2 },
      source_analyze: counts(90, 0, 0, 4),
      source_index: counts(0, 0),
    });
    render(<ProcessingProgress />);

    expect(await screen.findByText(/Có 2 clip xử lý lỗi/)).toBeInTheDocument();
    expect(screen.queryByText(/Có 6 clip xử lý lỗi/)).not.toBeInTheDocument();
  });

  it("báo lỗi và dẫn tới trang tác vụ khi có tác vụ thất bại", async () => {
    mockByKind({
      source_import: counts(94, 0),
      source_analyze: counts(90, 0, 0, 4),
      source_index: counts(0, 0),
    });
    render(<ProcessingProgress />);

    const alert = await screen.findByText(/Có 4 clip xử lý lỗi/);
    expect(alert).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /xem nhật ký xử lý/i })).toHaveAttribute(
      "href",
      "/jobs"
    );
  });

  it("chưa có clip nào thì hướng dẫn nhập clip, không bịa số", async () => {
    mockByKind({
      source_import: counts(0, 0),
      source_analyze: counts(0, 0),
      source_index: counts(0, 0),
    });
    render(<ProcessingProgress />);

    await waitFor(() => {
      expect(screen.getByText(/chưa có clip nào được xử lý/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("API lỗi thì hiện thông báo thay vì số liệu cũ giả", async () => {
    vi.mocked(api.getJobCountsByKind).mockRejectedValue(new Error("Máy chủ không trả lời"));
    render(<ProcessingProgress />);

    expect(await screen.findByText("Máy chủ không trả lời")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });
});

describe("ProcessingProgress: chữ của bước nhập clip (K3)", () => {
  it("ghi 'Lưu tệp vào hệ thống, bỏ tệp trùng', không còn chữ 'file'", async () => {
    mockByKind({ source_import: counts(4, 0), source_analyze: counts(4, 0), source_index: counts(4, 0) });
    const { container } = render(<ProcessingProgress />);
    expect(await screen.findByText("Lưu tệp vào hệ thống, bỏ tệp trùng")).toBeInTheDocument();
    expect(screen.queryByText(/file/i)).not.toBeInTheDocument();
    expectNoBannedWords(container);
  });
});
