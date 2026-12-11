import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords, expectNoTechnicalCode } from "./visibleText";
import CreateVideoView from "@/features/create/CreateVideoView";
import VideosView from "@/features/videos/VideosView";
import SourcesListView from "@/features/sources/SourcesListView";
import SourceDetailView from "@/features/sources/SourceDetailView";
import ProcessingProgress from "@/features/sources/ProcessingProgress";
import SceneSearchView from "@/features/sources/SceneSearchView";
import JobsTimelineView from "@/features/jobs/JobsTimelineView";
import IdeaCard from "@/features/create/IdeaCard";
import NotFound from "@/app/not-found";
import Navigation from "@/components/Navigation";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getMenuItems: vi.fn(),
    getReviews: vi.fn(),
    getJobCountsByKind: vi.fn(),
    getTimelines: vi.fn(),
    getConcepts: vi.fn(),
    getSources: vi.fn(),
    getJobs: vi.fn(),
    getSettings: vi.fn(),
    getSourceDetail: vi.fn(),
    analyzeSource: vi.fn(),
    importSource: vi.fn(),
    computeFileHash: vi.fn(),
  };
});
const nav = vi.hoisted(() => ({ path: "/sources/src-101" }));
vi.mock("next/navigation", async () => ({
  usePathname: () => nav.path,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn(), back: vi.fn(), forward: vi.fn() }),
  useSearchParams: (await import("./searchParamsMock")).useSearchParams,
}));
vi.mock("@/features/auth/AuthContext", () => ({
  useAuth: () => ({ session: { authenticated: true, display_name: "Bếp Trưởng Vị An" }, logout: vi.fn() }),
}));

const job = (id: string): api.JobOut => ({
  id,
  kind: "source_import",
  status: "queued",
  attempt: 1,
  max_attempts: 3,
  created_at: "2026-11-06T03:00:00Z",
  started_at: null,
  finished_at: null,
  last_error: null,
  result: null,
});

describe("Không còn chữ kỹ thuật ở giao diện thường", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState(null, "", "/");
    vi.mocked(api.getMenuItems).mockResolvedValue([]);
    vi.mocked(api.getReviews).mockResolvedValue({ items: [], total: 3, limit: 1, offset: 0 });
    const stage = { queued: 1, running: 0, succeeded: 0, failed: 0, total: 1 };
    vi.mocked(api.getJobCountsByKind).mockResolvedValue({ source_import: stage, source_analyze: stage, source_index: stage });
    vi.mocked(api.getTimelines).mockResolvedValue({ items: [], total: 0, limit: 200, offset: 0 });
    vi.mocked(api.getConcepts).mockResolvedValue([]);
    vi.mocked(api.getSources).mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
    vi.mocked(api.getSettings).mockResolvedValue({ effective: {} } as api.SettingsOut);
  });
  afterEach(() => window.history.replaceState(null, "", "/"));

  it("trang Tạo video (kể cả dòng nhắc và thông báo thiếu menu)", async () => {
    const { container } = render(<CreateVideoView />);
    await screen.findByRole("link", { name: "Có 3 video chờ duyệt" });
    await screen.findByRole("alert");
    expectNoBannedWords(container);
  });

  it("menu và trang không tìm thấy", () => {
    const nav = render(<Navigation />);
    expectNoBannedWords(nav.container);
    const missing = render(<NotFound />);
    expectNoBannedWords(missing.container);
  });

  it("Video của tôi khi chưa có video nào", async () => {
    const { container } = render(<VideosView />);
    await screen.findByRole("tab", { name: /Ý tưởng/ });
    expectNoBannedWords(container);
  });

  it("Kho clip: tiến độ xử lý (tên từng bước)", async () => {
    const { container } = render(<ProcessingProgress />);
    await screen.findByText(/Chuẩn bị để tìm cảnh/);
    expectNoBannedWords(container);
  });

  it("Kho clip: file trùng báo 'trùng file đã có', không nói 'mã băm'", async () => {
    vi.mocked(api.computeFileHash).mockResolvedValue("same-hash");
    vi.mocked(api.importSource).mockResolvedValue(job("job-upload-1"));
    const { container } = render(<SourcesListView />);
    await screen.findByText(/kho clip nguồn đang trống/i);
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: {
        files: [
          new File(["same"], "video_51.mp4", { type: "video/mp4" }),
          new File(["same"], "video_52.mp4", { type: "video/mp4" }),
        ],
      },
    });
    await screen.findByText(/1 tệp trùng đã có/);
    expectNoBannedWords(container);
  });

  it("chi tiết clip: lỗi khi gửi phân tích hiện lời dễ hiểu, không lộ lỗi thô của máy chủ", async () => {
    vi.mocked(api.getSourceDetail).mockResolvedValue({
      id: "src-101",
      platform: "tiktok",
      platform_video_id: "tt_101",
      url: "https://tiktok.com/@vian/video/101",
      media_url: "/api/media/src-101",
      caption: "Clip phở",
      duration_ms: 30000,
      source_quality: "1080p",
      import_status: "indexed",
      scene_count: 0,
      created_at: "2026-10-25T10:00:00Z",
      published_at: null,
      last_error: null,
      scenes: [],
    });
    vi.mocked(api.analyzeSource).mockRejectedValue(new Error("job queue failed: SHA-256 vector index timeline"));
    const { container } = render(<SourceDetailView sourceId="src-101" />);
    fireEvent.click(await screen.findByRole("button", { name: /phân tích lại cảnh/i }));
    await waitFor(() => expect(api.analyzeSource).toHaveBeenCalled());
    await screen.findByText(/Chưa gửi được yêu cầu phân tích/);
    expectNoBannedWords(container);
  });
});

const RAW_SUMMARY =
  "Theo chân một bữa cơm\nHook: Ngồi xuống thôi, mâm cơm sắp lên rồi\n" +
  "Kể bằng hình và chữ, tắt hoàn toàn âm thanh gốc (keep_source_audio=false), có thể không nhạc. " +
  "Hook (0–2s): cận đĩa chả cá. Cultural_hook (0–3s): cảnh lối vào. Table (3–24s): bàn đã bày sẵn. Item 1: một món kho.";

describe("Không còn mã snake_case ở các màn đã truy (D1)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    nav.path = "/sources/src-101";
    vi.mocked(api.getJobs).mockResolvedValue({ items: [], total: 0, limit: 100, offset: 0 });
  });

  const source = (over: Partial<api.SourceOut> = {}): api.SourceOut =>
    ({
      id: "src-1",
      platform: "manual",
      platform_video_id: null,
      url: null,
      media_url: "/api/media/src-1",
      caption: "Clip chả cá",
      duration_ms: 30000,
      source_quality: "platform_ok",
      import_status: "indexed",
      scene_count: 2,
      created_at: "2026-10-25T10:00:00Z",
      published_at: null,
      last_error: null,
      ...over,
    }) as api.SourceOut;

  it("thẻ ý tưởng: tóm tắt thô của AI (keep_source_audio, cultural_hook) được dịch", () => {
    const item = {
      concept: { id: "c1", pillar: "food_craving", summary: RAW_SUMMARY, status: "proposed", score: null, created_at: "2026-11-12T10:00:00Z" },
    } as unknown as React.ComponentProps<typeof IdeaCard>["item"];
    const { container } = render(
      <IdeaCard item={item} number={1} scriptingNow={false} onWriteScript={vi.fn()} onOpenScript={vi.fn()} onToggleFeatured={vi.fn()} featureBusy={false} featureError={null} />
    );
    expectNoTechnicalCode(container);
    expect(container.textContent).toContain("Chuyện văn hoá (0–3 giây)");
    expect(container.textContent).not.toContain("keep_source_audio");
  });

  it("Kho clip: thẻ clip nói nền tảng và chất lượng bằng tiếng Việt", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: [source()], total: 1, limit: 50, offset: 0 });
    const { container } = render(<SourcesListView />);
    await screen.findByText("Clip chả cá");
    expectNoTechnicalCode(container);
    expect(container.textContent).toContain("Bản tải từ mạng, đủ nét");
  });

  it("chi tiết clip: Nền tảng và Chất lượng bằng tiếng Việt", async () => {
    vi.mocked(api.getSourceDetail).mockResolvedValue({ ...source(), platform: "tiktok", source_quality: "platform_low", scenes: [] } as api.SourceDetail);
    const { container } = render(<SourceDetailView sourceId="src-1" />);
    await screen.findByText("Clip chả cá");
    expectNoTechnicalCode(container);
    expect(container.textContent).toContain("Nền tảng: TikTok");
    expect(container.textContent).toContain("Chất lượng: Bản tải từ mạng, kém nét");
  });

  it("Tìm cảnh: ô lọc nhãn không gợi ý mã food_close_up", () => {
    const { container } = render(<SceneSearchView />);
    fireEvent.click(screen.getByRole("button", { name: /bộ lọc/i }));
    expectNoTechnicalCode(container);
  });

  it("Tiến độ tác vụ: mọi loại tác vụ có tên Việt, mô tả không còn (retry)", async () => {
    nav.path = "/jobs";
    const kinds = ["source_index", "source_download", "source_import", "render_review", "cleanup", "export", "voice_sample"] as const;
    vi.mocked(api.getJobs).mockResolvedValue({
      items: kinds.map((kind, i) => ({ ...job(`job-${i}`), kind })),
      total: kinds.length,
      limit: 100,
      offset: 0,
    });
    const { container } = render(<JobsTimelineView />);
    await screen.findByText("Chuẩn bị để tìm cảnh");
    expectNoTechnicalCode(container);
    expect(container.textContent).not.toContain("(retry)");
    expect(container.textContent).not.toContain("(review)");
  });
});
