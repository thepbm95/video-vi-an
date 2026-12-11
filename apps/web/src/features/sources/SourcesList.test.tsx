import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import SourcesListView from "./SourcesListView";
import * as api from "@/lib/api";
import type { SourceOut } from "@/lib/api";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<any>("@/lib/api");
  return {
    ...actual,
    getSources: vi.fn(),
    syncSources: vi.fn(),
    importSource: vi.fn(),
    getSettings: vi.fn(),
    computeFileHash: vi.fn(),
  };
});

const mockSources: SourceOut[] = [
  {
    id: "src-1",
    platform: "tiktok",
    platform_video_id: "tt_101",
    url: "https://tiktok.com/@vian/video/101",
    media_url: "/api/media/src-1",
    caption: "Món phở bò thố đá sôi sùng sục gia truyền",
    duration_ms: 45000,
    source_quality: "1080p",
    import_status: "eligible",
    scene_count: 5,
    created_at: "2026-10-25T10:00:00Z",
    published_at: "2026-10-25T08:00:00Z",
    last_error: null,
  },
  {
    id: "src-2",
    platform: "youtube",
    platform_video_id: "yt_202",
    url: "https://youtube.com/shorts/202",
    media_url: "/api/media/src-2",
    caption: "Bí quyết pha nước mắm chấm nem chuẩn vị Hà Thành",
    duration_ms: 60000,
    source_quality: "4k",
    import_status: "analyzing",
    scene_count: 0,
    created_at: "2026-10-26T14:30:00Z",
    published_at: "2026-10-26T12:00:00Z",
    last_error: null,
  },
  {
    id: "src-3",
    platform: "local",
    platform_video_id: "loc_303",
    url: null,
    media_url: "/api/media/src-3",
    caption: "Góc quay quầy bếp mở đón khách cuối tuần",
    duration_ms: 30000,
    source_quality: "1080p",
    import_status: "failed",
    scene_count: 0,
    created_at: "2026-10-27T09:15:00Z",
    published_at: null,
    last_error: "Lỗi định dạng codec video không hợp lệ",
  },
];

describe("SourcesListView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSettings).mockResolvedValue({ effective: {} } as any);
  });

  it("hiển thị danh sách nguồn clip kèm huy hiệu trạng thái và số cảnh", async () => {
    vi.mocked(api.getSources).mockResolvedValue({
      items: mockSources,
      total: 3, limit: 50, offset: 0,
    });

    render(<SourcesListView />);

    expect(screen.getByRole("status")).toHaveTextContent(/đang tải danh sách/i);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    expect(screen.getByText("Bí quyết pha nước mắm chấm nem chuẩn vị Hà Thành")).toBeInTheDocument();
    expect(screen.getByText("5 cảnh")).toBeInTheDocument();
    expect(screen.getAllByText(/sẵn sàng dựng/i).length).toBeGreaterThan(0); // eligible
    expect(screen.getAllByText(/đang phân tích/i).length).toBeGreaterThan(0); // analyzing
    expect(screen.getAllByText(/lỗi xử lý/i).length).toBeGreaterThan(0); // failed
  });

  it("lọc danh sách nguồn theo nền tảng (TikTok, YouTube, Cục bộ)", async () => {
    vi.mocked(api.getSources).mockResolvedValue({
      items: mockSources,
      total: 3, limit: 50, offset: 0,
    });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    // Lọc theo YouTube
    const platformSelect = screen.getByLabelText(/lọc theo nền tảng/i);
    fireEvent.change(platformSelect, { target: { value: "youtube" } });

    expect(screen.queryByText("Món phở bò thố đá sôi sùng sục gia truyền")).not.toBeInTheDocument();
    expect(screen.getByText("Bí quyết pha nước mắm chấm nem chuẩn vị Hà Thành")).toBeInTheDocument();
  });

  it("lọc danh sách nguồn theo trạng thái kiểm duyệt (sẵn sàng, đang xử lý, lỗi)", async () => {
    vi.mocked(api.getSources).mockResolvedValue({
      items: mockSources,
      total: 3, limit: 50, offset: 0,
    });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    // Lọc trạng thái lỗi
    const statusSelect = screen.getByLabelText(/lọc theo trạng thái/i);
    fireEvent.change(statusSelect, { target: { value: "failed" } });

    expect(screen.getByText("Góc quay quầy bếp mở đón khách cuối tuần")).toBeInTheDocument();
    expect(screen.queryByText("Món phở bò thố đá sôi sùng sục gia truyền")).not.toBeInTheDocument();
  });

  it("cho phép đồng bộ nguồn và theo dõi job phát sinh", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: mockSources, total: 3, limit: 50, offset: 0 });
    vi.mocked(api.syncSources).mockResolvedValue({
      id: "job-sync-1",
      kind: "source_sync",
      status: "queued",
      attempt: 1,
      max_attempts: 3,
      created_at: "2026-10-29T10:00:00Z",
      started_at: null,
      finished_at: null,
      last_error: null,
      result: null,
    });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    const syncButton = screen.getByRole("button", { name: /đồng bộ nguồn/i });
    fireEvent.click(syncButton);

    await waitFor(() => {
      expect(api.syncSources).toHaveBeenCalledTimes(1);
    });

    expect(screen.getByText(/đã đưa vào hàng đợi đồng bộ/i)).toBeInTheDocument();
  });

  it("hiển thị trạng thái rỗng khi chưa có video nguồn", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText(/kho clip nguồn đang trống/i)).toBeInTheDocument();
    });
  });

  it("hiển thị nút 'Nhập clip từ máy' và input chọn nhiều file video", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: mockSources, total: 3, limit: 50, offset: 0 });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    const uploadButton = screen.getByRole("button", { name: /nhập clip từ máy/i });
    expect(uploadButton).toBeInTheDocument();

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    expect(fileInput).not.toBeNull();
    expect(fileInput).toHaveAttribute("multiple");
    expect(fileInput.getAttribute("accept")).toMatch(/video\/mp4/);
  });

  it("tải lên tuần tự từng file khi chọn nhiều file và tự động làm mới danh sách", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: mockSources, total: 3, limit: 50, offset: 0 });
    vi.mocked(api.computeFileHash).mockImplementation(async (file: any) => `hash-${file.name}`);
    vi.mocked(api.importSource).mockImplementation(async (file: any) => ({
      id: `job-upload-${file.name}`,
      kind: "source_import",
      status: "queued",
      attempt: 1,
      max_attempts: 3,
      created_at: "2026-10-30T10:00:00Z",
      started_at: null,
      finished_at: null,
      last_error: null,
      result: null,
    }));

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const file1 = new File(["dummy1"], "clip_01.mp4", { type: "video/mp4" });
    const file2 = new File(["dummy2"], "clip_02.mov", { type: "video/quicktime" });

    fireEvent.change(fileInput, { target: { files: [file1, file2] } });

    await waitFor(() => {
      expect(api.importSource).toHaveBeenCalledTimes(2);
    });

    // Cả hai file đã hoàn tất và có link tới job
    expect(screen.getByText("clip_01.mp4")).toBeInTheDocument();
    expect(screen.getByText("clip_02.mov")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Xem tiến độ" }).map((l) => l.getAttribute("href"))).toEqual(["/jobs/job-upload-clip_01.mp4", "/jobs/job-upload-clip_02.mov"]);

    // Làm mới danh sách nguồn (lần 1 lúc mount, lần 2 sau khi tải xong)
    expect(api.getSources).toHaveBeenCalledTimes(2);
  });

  it("bỏ qua file bị trùng file đã có trong cùng đợt tải và hiển thị rõ lý do", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: mockSources, total: 3, limit: 50, offset: 0 });
    // Cả hai file trả về cùng hash
    vi.mocked(api.computeFileHash).mockResolvedValue("identical-sha256-hash");
    vi.mocked(api.importSource).mockResolvedValue({
      id: "job-upload-single",
      kind: "source_import",
      status: "queued",
      attempt: 1,
      max_attempts: 3,
      created_at: "2026-10-30T10:00:00Z",
      started_at: null,
      finished_at: null,
      last_error: null,
      result: null,
    });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const file1 = new File(["same-data"], "video_51.mp4", { type: "video/mp4" });
    const file2 = new File(["same-data"], "video_52.mp4", { type: "video/mp4" });

    fireEvent.change(fileInput, { target: { files: [file1, file2] } });

    await waitFor(() => {
      expect(api.importSource).toHaveBeenCalledTimes(1);
    });

    // File 52 bị bỏ qua do trùng hash với video_51.mp4
    await waitFor(() => {
      expect(screen.getAllByText(/trùng nội dung/i).length).toBeGreaterThan(0);
    });
    expect(screen.getByText(/trùng nội dung với tệp "video_51.mp4"/i)).toBeInTheDocument();
  });

  it("một file tải lỗi không chặn các file tiếp theo và hiển thị lỗi từ server", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: mockSources, total: 3, limit: 50, offset: 0 });
    vi.mocked(api.computeFileHash).mockImplementation(async (file: any) => `hash-${file.name}`);
    vi.mocked(api.importSource).mockImplementation(async (file: any) => {
      if (file.name === "clip_huge.mp4") {
        throw new api.ApiError(413, "Tệp lớn hơn giới hạn cho phép");
      }
      return {
        id: `job-upload-${file.name}`,
        kind: "source_import",
        status: "queued",
        attempt: 1,
        max_attempts: 3,
        created_at: "2026-10-30T10:00:00Z",
        started_at: null,
        finished_at: null,
        last_error: null,
        result: null,
      };
    });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const file1 = new File(["huge"], "clip_huge.mp4", { type: "video/mp4" });
    const file2 = new File(["ok"], "clip_ok.mp4", { type: "video/mp4" });

    fireEvent.change(fileInput, { target: { files: [file1, file2] } });

    await waitFor(() => {
      expect(api.importSource).toHaveBeenCalledTimes(2);
    });

    // File 1 báo lỗi
    expect(screen.getByText(/tệp lớn hơn giới hạn/i)).toBeInTheDocument();
    // File 2 vẫn thành công
    expect(screen.getByRole("link", { name: "Xem tiến độ" })).toHaveAttribute("href", "/jobs/job-upload-clip_ok.mp4");
  });

  it("chặn file sai định dạng ngay tại giao diện mà không gọi API", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: mockSources, total: 3, limit: 50, offset: 0 });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const badFile = new File(["bad"], "document.pdf", { type: "application/pdf" });

    fireEvent.change(fileInput, { target: { files: [badFile] } });

    await waitFor(() => {
      expect(screen.getByText(/loại tệp không được hỗ trợ/i)).toBeInTheDocument();
    });

    expect(api.importSource).not.toHaveBeenCalled();
  });


  it("không làm mất file khi người dùng thêm file mới trong lúc đang tải đợt trước và khử trùng giữa các đợt", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: mockSources, total: 3, limit: 50, offset: 0 });

    vi.mocked(api.computeFileHash).mockImplementation(async (file: any) => {
      if (file.name === "batch1_file1.mp4" || file.name === "batch2_dup.mp4") return "hash-shared";
      return `hash-${file.name}`;
    });

    let resolveFile1: () => void;
    const file1Promise = new Promise<void>((resolve) => {
      resolveFile1 = resolve;
    });

    vi.mocked(api.importSource).mockImplementation(async (file: any) => {
      if (file.name === "batch1_file1.mp4") {
        await file1Promise;
      }
      return {
        id: `job-${file.name}`,
        kind: "source_import",
        status: "queued",
        attempt: 1,
        max_attempts: 3,
        created_at: "2026-10-30T10:00:00Z",
        started_at: null,
        finished_at: null,
        last_error: null,
        result: null,
      };
    });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;

    const b1_f1 = new File(["data1"], "batch1_file1.mp4", { type: "video/mp4" });
    const b1_f2 = new File(["data2"], "batch1_file2.mp4", { type: "video/mp4" });
    fireEvent.change(fileInput, { target: { files: [b1_f1, b1_f2] } });

    await waitFor(() => {
      expect(screen.getByText("batch1_file1.mp4")).toBeInTheDocument();
    });

    const b2_f3 = new File(["data3"], "batch2_file3.mp4", { type: "video/mp4" });
    const b2_dup = new File(["data1"], "batch2_dup.mp4", { type: "video/mp4" });
    fireEvent.change(fileInput, { target: { files: [b2_f3, b2_dup] } });

    resolveFile1!();

    await waitFor(() => {
      expect(api.importSource).toHaveBeenCalledTimes(3);
    });

    expect(screen.getByText("batch1_file1.mp4")).toBeInTheDocument();
    expect(screen.getByText("batch1_file2.mp4")).toBeInTheDocument();
    expect(screen.getByText("batch2_file3.mp4")).toBeInTheDocument();
    expect(screen.getByText("batch2_dup.mp4")).toBeInTheDocument();

    expect(screen.getByText(/trùng nội dung với tệp "batch1_file1.mp4"/i)).toBeInTheDocument();
  });


  it("thẻ clip có ảnh xem trước lấy từ thumbnail_url, alt tiếng Việt", async () => {
    vi.mocked(api.getSources).mockResolvedValue({
      items: [{ ...mockSources[0], thumbnail_url: "/api/media/keyframe-src-1-1" }, mockSources[1]],
      total: 2, limit: 50, offset: 0,
    });

    render(<SourcesListView />);

    await waitFor(() => {
      expect(screen.getByText("Món phở bò thố đá sôi sùng sục gia truyền")).toBeInTheDocument();
    });

    const img = screen.getByRole("img", { name: "Ảnh xem trước: Món phở bò thố đá sôi sùng sục gia truyền" });
    expect(img).toHaveAttribute("src", "/api/media/keyframe-src-1-1");
    expect(screen.getAllByRole("img")).toHaveLength(1);
  });

});
