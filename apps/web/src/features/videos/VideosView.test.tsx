import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import VideosView from "./VideosView";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

const push = vi.hoisted(() => vi.fn());
// Các test cũ chạy với cờ TẮT (đường dẫn cũ); test mới của U13 bật cờ.
const flags = vi.hoisted(() => ({ editorV3: false, createV3: false, editorBatchRevise: false }));
vi.mock("@/lib/featureFlags", () => ({ featureFlags: flags }));
vi.mock("@/lib/api");
vi.mock("next/navigation", async () => ({
  useSearchParams: (await import("@/test/searchParamsMock")).useSearchParams,
  useRouter: () => ({ push, replace: vi.fn(), prefetch: vi.fn(), back: vi.fn(), forward: vi.fn() }),
  usePathname: () => "/videos",
}));

const t = (id: string, render_status: api.RenderStatus | null, title = `Video ${id}`): api.TimelineSummary => ({
  id,
  concept_id: `c-${id}`,
  script_id: `sc-${id}`,
  title,
  hook: `Chữ mở đầu ${id}`,
  duration_ms: 12000,
  validation_status: "valid",
  needs_claim_review: false,
  featured: false,
  created_at: "2026-11-06T03:00:00Z",
  render_id: render_status ? `r-${id}` : null,
  render_status,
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
const job = (id: string): api.JobOut => ({
  id,
  kind: "concept_generate",
  status: "queued",
  attempt: 1,
  max_attempts: 3,
  created_at: "2026-11-06T04:00:00Z",
});
const page = (items: api.TimelineSummary[]): api.TimelinePage => ({ items, total: items.length, limit: 200, offset: 0 });
const titles = () => screen.queryAllByTestId("video-item").map((li) => within(li).getByRole("heading").textContent);
const ALL = [
  t("a", null),
  t("b", "rendering_review"),
  t("c", "awaiting_human_review"),
  t("d", "revision_requested"),
  t("e", "failed"),
  t("f", "approved"),
  t("g", "rejected"),
];

describe("VideosView: Video của tôi", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    flags.editorV3 = false;
    flags.createV3 = false;
    window.history.replaceState(null, "", "/videos");
    vi.mocked(api.getTimelines).mockImplementation(async (params) => page(params?.archived ? [] : ALL));
    vi.mocked(api.getConcepts).mockResolvedValue([concept("c-1"), concept("c-2")]);
  });
  afterEach(() => window.history.replaceState(null, "", "/"));

  it("7 tab với số đếm; mỗi video có trạng thái theo bộ nhãn chung", async () => {
    render(<VideosView />);
    expect(await screen.findByRole("tab", { name: "Kịch bản chưa dựng (1)" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("tab", { name: "Ý tưởng (2)" })).toBeInTheDocument();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Ý tưởng (2)",
      "Kịch bản chưa dựng (1)",
      "Đang dựng (1)",
      "Chờ duyệt (1)",
      "Cần sửa (2)",
      "Đã xong (2)",
      "Kho (0)",
    ]);
    expect(titles()).toEqual(["Video a"]);
    fireEvent.click(screen.getByRole("tab", { name: "Đang dựng (1)" }));
    expect(titles()).toEqual(["Video b"]);
    expect(screen.getByText("Đang dựng", { selector: "span" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Cần sửa (2)" }));
    expect(titles()).toEqual(["Video d", "Video e"]);
    expect(screen.getByText("Lỗi khi dựng")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Đã xong (2)" }));
    expect(titles()).toEqual(["Video f", "Video g"]);
    expect(screen.getByText("Bị từ chối")).toBeInTheDocument();
    expect(window.location.search).toBe("?tab=da-xong");
  });

  it("không có ?tab: mở tab đầu tiên có việc trong Kịch bản chưa dựng / Chờ duyệt / Cần sửa, không thì Ý tưởng", async () => {
    vi.mocked(api.getTimelines).mockResolvedValue(page([t("c", "awaiting_human_review"), t("d", "revision_requested")]));
    const first = render(<VideosView />);
    expect(await screen.findByRole("tab", { name: "Chờ duyệt (1)" })).toHaveAttribute("aria-selected", "true");
    first.unmount();

    vi.mocked(api.getTimelines).mockResolvedValue(page([t("f", "approved")]));
    render(<VideosView />);
    expect(await screen.findByRole("tab", { name: /^Ý tưởng/ })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText("Ý tưởng c-1")).toBeInTheDocument();
  });

  it("tab Chờ duyệt mở từ đường dẫn; bấm Mở đi tới đúng bước của video trong Tạo video", async () => {
    window.history.replaceState(null, "", "/videos?tab=cho-duyet");
    const { container } = render(<VideosView />);
    expect(await screen.findByRole("tab", { name: "Chờ duyệt (1)" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("link", { name: "Mở video: Video c" })).toHaveAttribute("href", "/?timeline=c");
    expect(api.getTimelines).toHaveBeenCalledWith({ limit: 200 });
    expectNoBannedWords(container);
  });

  it("Kịch bản chưa dựng: hiện ngày viết, chữ mở đầu, nhãn Chưa dựng; Mở đi tới bước ③ của kịch bản đó", async () => {
    window.history.replaceState(null, "", "/videos?tab=kich-ban");
    const { container } = render(<VideosView />);
    const row = await screen.findByTestId("video-item");
    expect(within(row).getByRole("heading")).toHaveTextContent("Video a");
    expect(row).toHaveTextContent("Chữ mở đầu: Chữ mở đầu a");
    expect(row).toHaveTextContent("Chưa dựng");
    expect(row).toHaveTextContent("Viết lúc 06/11 10:00");
    expect(within(row).getByRole("link", { name: "Mở kịch bản: Video a" })).toHaveAttribute("href", "/?timeline=a");
    expectNoBannedWords(container);
  });

  it("tab trống thì nói rõ", async () => {
    vi.mocked(api.getTimelines).mockResolvedValue(page([]));
    render(<VideosView />);
    expect(await screen.findByRole("tab", { name: /^Ý tưởng/ })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("tab", { name: "Đang dựng (0)" }));
    expect(screen.getByText("Không có video nào đang dựng.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Kịch bản chưa dựng (0)" }));
    expect(screen.getByText("Không có kịch bản nào đang chờ dựng.")).toBeInTheDocument();
  });

  describe("tab Ý tưởng", () => {
    beforeEach(() => {
      window.history.replaceState(null, "", "/videos?tab=y-tuong");
      vi.mocked(api.getTimelines).mockResolvedValue(page([{ ...t("a", null), concept_id: "c-2" }]));
    });

    it("dùng lại thẻ ý tưởng (tìm, lọc, sao); không nhắc bước ① hay Chọn ý tưởng", async () => {
      const { container } = render(<VideosView />);
      expect(await screen.findAllByTestId("idea-card")).toHaveLength(2);
      expect(screen.getByRole("searchbox")).toBeInTheDocument();
      expect(screen.getByRole("group", { name: "Lọc ý tưởng" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Chọn kịch bản này" })).toBeInTheDocument();
      expect(screen.queryByRole("heading", { name: "Chọn ý tưởng" })).not.toBeInTheDocument();
      expectNoBannedWords(container);
    });

    it("ý tưởng chưa có kịch bản: Viết kịch bản gửi một yêu cầu rồi sang Tạo video xem việc đó", async () => {
      vi.mocked(api.scriptConcept).mockResolvedValue(job("job-9"));
      render(<VideosView />);
      await screen.findAllByTestId("idea-card");
      fireEvent.click(screen.getByRole("button", { name: "Viết kịch bản" }));
      await waitFor(() => expect(push).toHaveBeenCalledWith("/?step=ideas&job=job-9&concept=c-1"));
      expect(api.scriptConcept).toHaveBeenCalledTimes(1);
      expect(api.scriptConcept).toHaveBeenCalledWith("c-1");
    });

    it("ý tưởng đã có kịch bản: Mở kịch bản đi tới bước ③ của kịch bản đó", async () => {
      render(<VideosView />);
      await screen.findAllByTestId("idea-card");
      fireEvent.click(screen.getByRole("button", { name: "Mở kịch bản" }));
      expect(push).toHaveBeenCalledWith("/?step=script&timeline=a");
    });

    it("không tải được ý tưởng thì tab không bịa số", async () => {
      vi.mocked(api.getConcepts).mockRejectedValue(new Error("lỗi"));
      render(<VideosView />);
      expect(await screen.findByRole("tab", { name: "Ý tưởng" })).toBeInTheDocument();
      expect(screen.queryByRole("tab", { name: /Ý tưởng \(/ })).not.toBeInTheDocument();
    });
  });

  it("việc đã làm luôn tìm lại được: kịch bản vừa viết nằm ở Kịch bản chưa dựng, sau khi bấm Dựng video thì sang Đang dựng", async () => {
    vi.mocked(api.getTimelines).mockResolvedValue(page([]));
    const before = render(<VideosView />);
    expect(await screen.findByRole("tab", { name: "Kịch bản chưa dựng (0)" })).toBeInTheDocument();
    before.unmount();

    vi.mocked(api.getTimelines).mockResolvedValue(page([t("n", null, "Phở bò mới")]));
    const written = render(<VideosView />);
    expect(await screen.findByRole("tab", { name: "Kịch bản chưa dựng (1)" })).toHaveAttribute("aria-selected", "true");
    expect(titles()).toEqual(["Phở bò mới"]);
    written.unmount();

    vi.mocked(api.getTimelines).mockResolvedValue(page([t("n", "queued", "Phở bò mới")]));
    render(<VideosView />);
    fireEvent.click(await screen.findByRole("tab", { name: "Đang dựng (1)" }));
    expect(titles()).toEqual(["Phở bò mới"]);
    expect(screen.getByRole("tab", { name: "Kịch bản chưa dựng (0)" })).toBeInTheDocument();
  });

  it("mỗi video ghi kiểu video bằng tên dễ hiểu", async () => {
    vi.mocked(api.getTimelines).mockResolvedValue(page([{ ...t("a", null), format: "fast_montage" }, t("b", null)]));
    render(<VideosView />);
    expect(await screen.findByText("Kiểu: Nhanh dồn dập")).toBeInTheDocument();
    expect(screen.getAllByTestId("video-item")).toHaveLength(2);
    expect(screen.queryByText(/fast_montage/)).toBeNull();
    expect(screen.getAllByText(/^Kiểu:/)).toHaveLength(1);
  });

  describe("kho: cất vào kho, lấy lại, xoá", () => {
    const DELETE_QUESTION = "Xoá hẳn kịch bản này? Không lấy lại được.";
    const libraryCalls = () => vi.mocked(api.getTimelines).mock.calls.filter(([params]) => params?.archived === true);

    it("dòng Kịch bản chưa dựng có Cất vào kho và Xoá; dòng Đang dựng không có", async () => {
      window.history.replaceState(null, "", "/videos?tab=kich-ban");
      render(<VideosView />);
      const row = await screen.findByTestId("video-item");
      expect(within(row).getByRole("button", { name: "Cất vào kho: Video a" })).toBeInTheDocument();
      expect(within(row).getByRole("button", { name: "Xoá: Video a" })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("tab", { name: "Đang dựng (1)" }));
      expect(titles()).toEqual(["Video b"]);
      expect(screen.queryByRole("button", { name: /^Cất vào kho/ })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Xoá:/ })).not.toBeInTheDocument();
    });

    it("Cất vào kho gọi archiveTimeline đúng id rồi tải lại cả hai danh sách", async () => {
      vi.mocked(api.archiveTimeline).mockResolvedValue(t("a", null));
      window.history.replaceState(null, "", "/videos?tab=kich-ban");
      render(<VideosView />);
      const before = libraryCalls().length;
      fireEvent.click(await screen.findByRole("button", { name: "Cất vào kho: Video a" }));
      await waitFor(() => expect(api.archiveTimeline).toHaveBeenCalledWith("a"));
      await waitFor(() => expect(libraryCalls().length).toBeGreaterThan(before));
    });

    it("đang cất thì nút của dòng bị khoá để không bấm hai lần", async () => {
      let finish = () => {};
      vi.mocked(api.archiveTimeline).mockReturnValue(
        new Promise<api.TimelineSummary>((resolve) => {
          finish = () => resolve(t("a", null));
        })
      );
      window.history.replaceState(null, "", "/videos?tab=kich-ban");
      render(<VideosView />);
      fireEvent.click(await screen.findByRole("button", { name: "Cất vào kho: Video a" }));
      expect(screen.getByRole("button", { name: "Cất vào kho: Video a" })).toBeDisabled();
      expect(screen.getByRole("button", { name: "Xoá: Video a" })).toBeDisabled();
      finish();
      await waitFor(() => expect(api.archiveTimeline).toHaveBeenCalledTimes(1));
    });

    it("server từ chối cất vào kho thì thông báo của server hiện ngay tại dòng", async () => {
      vi.mocked(api.archiveTimeline).mockRejectedValue(new Error("Chỉ cất vào kho được kịch bản chưa dựng."));
      window.history.replaceState(null, "", "/videos?tab=kich-ban");
      render(<VideosView />);
      fireEvent.click(await screen.findByRole("button", { name: "Cất vào kho: Video a" }));
      const row = await screen.findByTestId("video-item");
      expect(await within(row).findByText("Chỉ cất vào kho được kịch bản chưa dựng.")).toBeInTheDocument();
    });

    it("Xoá mở khung xác nhận có focus ở Không xoá; Không xoá đóng khung và không gọi deleteTimeline", async () => {
      vi.mocked(api.deleteTimeline).mockResolvedValue({ deleted: true });
      window.history.replaceState(null, "", "/videos?tab=kich-ban");
      render(<VideosView />);
      fireEvent.click(await screen.findByRole("button", { name: "Xoá: Video a" }));
      expect(screen.getByText(DELETE_QUESTION)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Không xoá" })).toHaveFocus();
      fireEvent.click(screen.getByRole("button", { name: "Không xoá" }));
      expect(screen.queryByText(DELETE_QUESTION)).not.toBeInTheDocument();
      expect(api.deleteTimeline).not.toHaveBeenCalled();
    });

    it("Xoá kịch bản gọi deleteTimeline đúng id", async () => {
      vi.mocked(api.deleteTimeline).mockResolvedValue({ deleted: true });
      window.history.replaceState(null, "", "/videos?tab=kich-ban");
      render(<VideosView />);
      fireEvent.click(await screen.findByRole("button", { name: "Xoá: Video a" }));
      fireEvent.click(screen.getByRole("button", { name: "Xoá kịch bản" }));
      await waitFor(() => expect(api.deleteTimeline).toHaveBeenCalledWith("a"));
    });

    it("tab Kho hiện số đếm từ lần tải kho, liệt kê kho, và có Lấy lại và Xoá", async () => {
      vi.mocked(api.getTimelines).mockImplementation(async (params) =>
        page(params?.archived ? [t("x", null, "Phở cũ"), t("y", null, "Bún cũ")] : ALL)
      );
      vi.mocked(api.unarchiveTimeline).mockResolvedValue(t("x", null, "Phở cũ"));
      window.history.replaceState(null, "", "/videos");
      render(<VideosView />);
      fireEvent.click(await screen.findByRole("tab", { name: "Kho (2)" }));
      expect(libraryCalls().length).toBeGreaterThan(0);
      expect(api.getTimelines).toHaveBeenCalledWith({ limit: 200, archived: true });
      expect(titles()).toEqual(["Phở cũ", "Bún cũ"]);
      const row = screen.getAllByTestId("video-item")[0];
      expect(within(row).getByRole("button", { name: "Lấy lại: Phở cũ" })).toBeInTheDocument();
      expect(within(row).getByRole("button", { name: "Xoá: Phở cũ" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Cất vào kho/ })).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Lấy lại: Phở cũ" }));
      await waitFor(() => expect(api.unarchiveTimeline).toHaveBeenCalledWith("x"));
    });

    it("tab Kho trống thì nói rõ", async () => {
      window.history.replaceState(null, "", "/videos?tab=kho");
      render(<VideosView />);
      expect(await screen.findByText(/Chưa có kịch bản nào trong kho/)).toBeInTheDocument();
    });

    describe("Cất hết vào kho", () => {
      const three = () =>
        vi.mocked(api.getTimelines).mockImplementation(async (params) =>
          page(params?.archived ? [] : [t("a", null, "Video a"), t("b2", null, "Video b2"), t("c2", null, "Video c2")])
        );

      it("đồng ý thì archiveTimeline được gọi cho từng dòng đang hiện, dòng lỗi không chặn dòng sau", async () => {
        three();
        vi.mocked(api.archiveTimeline).mockImplementation(async (id: string) => {
          if (id === "a") throw new Error("Chỉ cất vào kho được kịch bản chưa dựng.");
          return t(id, null);
        });
        window.history.replaceState(null, "", "/videos?tab=kich-ban");
        render(<VideosView />);
        fireEvent.click(await screen.findByRole("button", { name: "Cất hết vào kho" }));
        expect(screen.getByText("Cất 3 kịch bản chưa dựng vào kho? Lấy lại được ở tab Kho.")).toBeInTheDocument();
        fireEvent.click(screen.getByRole("button", { name: "Cất hết" }));
        await waitFor(() => expect(api.archiveTimeline).toHaveBeenCalledTimes(3));
        expect(vi.mocked(api.archiveTimeline).mock.calls.map(([id]) => id)).toEqual(["a", "b2", "c2"]);
        const rowA = screen.getAllByTestId("video-item")[0];
        expect(await within(rowA).findByText("Chỉ cất vào kho được kịch bản chưa dựng.")).toBeInTheDocument();
      });

      it("Không cất thì không gọi archiveTimeline lần nào", async () => {
        three();
        window.history.replaceState(null, "", "/videos?tab=kich-ban");
        render(<VideosView />);
        fireEvent.click(await screen.findByRole("button", { name: "Cất hết vào kho" }));
        fireEvent.click(screen.getByRole("button", { name: "Không cất" }));
        expect(screen.queryByText(/Cất 3 kịch bản/)).not.toBeInTheDocument();
        expect(api.archiveTimeline).not.toHaveBeenCalled();
      });
    });
  });
});

describe("VideosView: cờ editorV3 (U13)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    flags.editorV3 = true;
    flags.createV3 = true;
    vi.mocked(api.getTimelines).mockImplementation(async (params) => page(params?.archived ? [] : ALL));
    vi.mocked(api.getConcepts).mockResolvedValue([concept("c-1")]);
  });
  afterEach(() => {
    flags.editorV3 = false;
    flags.createV3 = false;
    window.history.replaceState(null, "", "/");
  });

  it("Cần sửa: Mở đi thẳng màn Biên tập ở tab AI báo (hết ngõ cụt)", async () => {
    window.history.replaceState(null, "", "/videos?tab=can-sua");
    render(<VideosView />);
    expect(await screen.findByRole("link", { name: "Mở video: Video d" })).toHaveAttribute("href", "/edit?timeline=d&tab=ai-bao");
    expect(screen.getByRole("link", { name: "Mở video: Video e" })).toHaveAttribute("href", "/edit?timeline=e&tab=ai-bao");
  });

  it("Chờ duyệt mở tab Dựng & duyệt; Kịch bản chưa dựng mở màn Biên tập", async () => {
    window.history.replaceState(null, "", "/videos?tab=cho-duyet");
    const first = render(<VideosView />);
    expect(await screen.findByRole("link", { name: "Mở video: Video c" })).toHaveAttribute("href", "/edit?timeline=c&tab=dung");
    first.unmount();
    window.history.replaceState(null, "", "/videos?tab=kich-ban");
    render(<VideosView />);
    expect(await screen.findByRole("link", { name: "Mở kịch bản: Video a" })).toHaveAttribute("href", "/edit?timeline=a");
  });

  it("tab Ý tưởng: Mở kịch bản đi tới màn Biên tập; Viết kịch bản đi xem việc ở màn v3", async () => {
    window.history.replaceState(null, "", "/videos?tab=y-tuong");
    vi.mocked(api.getTimelines).mockResolvedValue(page([{ ...t("a", null), concept_id: "c-1" }]));
    vi.mocked(api.scriptConcept).mockResolvedValue(job("job-9"));
    vi.mocked(api.getConcepts).mockResolvedValue([concept("c-1"), concept("c-2")]);
    render(<VideosView />);
    await screen.findAllByTestId("idea-card");
    fireEvent.click(screen.getByRole("button", { name: "Mở kịch bản" }));
    expect(push).toHaveBeenCalledWith("/edit?timeline=a");
    fireEvent.click(screen.getByRole("button", { name: "Viết kịch bản" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/?job=job-9&mode=write&concept=c-2"));
  });
});
