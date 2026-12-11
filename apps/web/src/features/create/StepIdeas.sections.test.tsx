import { render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import StepIdeas from "./StepIdeas";

const noJob = { jobId: null, conceptId: null, onScriptQueued: vi.fn(), onOpenScript: vi.fn() };
import * as api from "@/lib/api";

vi.mock("@/lib/api");

// Bố cục theo thứ tự ưu tiên: Đã dựng video > Kịch bản được chọn > Kịch bản khác > Ý tưởng chưa có kịch bản.
const concept = (id: string, title: string, day: string): api.ConceptOut => ({
  id,
  pillar: "food_craving",
  summary: `${title}\nHook: Hook của ${title}\nMô tả ngắn.`,
  status: "validated",
  score: 0.9,
  created_at: `2026-10-${day}T10:00:00Z`,
});

const concepts: api.ConceptOut[] = [
  concept("c-rendered", "Video phở đã dựng", "20"),
  concept("c-both", "Video vừa chọn vừa dựng", "21"),
  concept("c-featured", "Kịch bản bún chả được chọn", "22"),
  concept("c-other", "Kịch bản bình thường", "29"),
  { ...concept("c-none", "Ý tưởng chưa lập", "30"), status: "proposed" },
];

const tl = (
  id: string,
  conceptId: string,
  extra: Partial<api.TimelineSummary> = {}
): api.TimelineSummary => ({
  id,
  concept_id: conceptId,
  script_id: `sc-${id}`,
  duration_ms: 30000,
  validation_status: "valid",
  needs_claim_review: false,
  featured: false,
  created_at: "2026-10-30T11:00:00Z",
  title: `Tên ${id}`,
  hook: null,
  render_id: null,
  render_status: null,
  ...extra,
});

function page(items: api.TimelineSummary[]): api.TimelinePage {
  return { items, total: items.length, limit: 200, offset: 0 };
}

const baseTimelines = () => [
  tl("t-rendered", "c-rendered", { render_id: "r1", render_status: "awaiting_human_review" }),
  tl("t-both", "c-both", { render_id: "r2", render_status: "approved", featured: true }),
  tl("t-featured", "c-featured", { featured: true }),
  tl("t-other", "c-other"),
];

function setup(items = baseTimelines()) {
  vi.mocked(api.getConcepts).mockResolvedValue(concepts);
  vi.mocked(api.getVoices).mockResolvedValue([]);
  vi.mocked(api.getTimelines).mockResolvedValue(page(items));
  vi.mocked(api.getClaims).mockResolvedValue([]);
}

const sectionTitles = () => screen.getAllByTestId("section-heading").map((h) => h.textContent);
const cardTitles = () =>
  screen.getAllByTestId("idea-card").map((c) => within(c).getAllByRole("heading")[0].textContent);
const cardOf = (title: string) =>
  screen.getByRole("heading", { name: title }).closest("[data-testid='idea-card']") as HTMLElement;

describe("trang Ý tưởng: nhóm ưu tiên và nút chọn kịch bản", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setup();
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-10-30T12:00:00Z") });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("bốn nhóm theo thứ tự ưu tiên; đã dựng thắng được chọn; mỗi nhóm mới nhất trước", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });

    expect(sectionTitles()).toEqual([
      "Đã dựng video (2)",
      "Kịch bản được chọn (1)",
      "Kịch bản khác (1)",
      "Ý tưởng chưa có kịch bản (1)",
    ]);
    // Cả hai kịch bản đã dựng cùng ngày tạo kịch bản: sắp theo id khi bằng nhau; ở đây cùng created_at.
    expect(cardTitles().slice(2)).toEqual([
      "Kịch bản bún chả được chọn",
      "Kịch bản bình thường",
      "Ý tưởng chưa lập",
    ]);
    expect(cardTitles().slice(0, 2).sort()).toEqual(
      ["Video phở đã dựng", "Video vừa chọn vừa dựng"].sort()
    );
  });

  it("nhóm đã dựng sắp mới nhất trước theo thời điểm tạo kịch bản", async () => {
    setup([
      tl("t-rendered", "c-rendered", {
        render_id: "r1",
        render_status: "approved",
        created_at: "2026-10-20T11:00:00Z",
      }),
      tl("t-both", "c-both", {
        render_id: "r2",
        render_status: "approved",
        featured: true,
        created_at: "2026-10-25T11:00:00Z",
      }),
    ]);
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });
    expect(cardTitles().slice(0, 2)).toEqual(["Video vừa chọn vừa dựng", "Video phở đã dựng"]);
  });

  it("chip 'Đã dựng' và 'Được chọn' hiện cạnh chip trạng thái", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });

    const both = cardOf("Video vừa chọn vừa dựng");
    expect(within(both).getByText("Đã dựng")).toBeInTheDocument();
    expect(within(both).getByText("Được chọn")).toBeInTheDocument();
    expect(within(both).getByText("Đã có kịch bản")).toBeInTheDocument();

    const featured = cardOf("Kịch bản bún chả được chọn");
    expect(within(featured).getByText("Được chọn")).toBeInTheDocument();
    expect(within(featured).queryByText("Đã dựng")).not.toBeInTheDocument();

    const other = cardOf("Kịch bản bình thường");
    expect(within(other).queryByText("Được chọn")).not.toBeInTheDocument();
    expect(within(other).queryByText("Đã dựng")).not.toBeInTheDocument();
  });

  it("chỉ thẻ có kịch bản mới có nút sao; trạng thái chọn thể hiện ở tên nút", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });

    expect(
      within(cardOf("Kịch bản bình thường")).getByRole("button", { name: "Chọn kịch bản này" })
    ).toBeInTheDocument();
    expect(
      within(cardOf("Kịch bản bún chả được chọn")).getByRole("button", {
        name: "Bỏ chọn kịch bản này",
      })
    ).toBeInTheDocument();
    const none = cardOf("Ý tưởng chưa lập");
    expect(within(none).queryByRole("button", { name: /chọn kịch bản này/i })).not.toBeInTheDocument();
  });

  it("bấm sao gọi PUT featured đúng kịch bản và thẻ nhảy sang nhóm 'được chọn' ngay", async () => {
    vi.mocked(api.setTimelineFeatured).mockResolvedValue(
      tl("t-other", "c-other", { featured: true })
    );
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });

    fireEvent.click(
      within(cardOf("Kịch bản bình thường")).getByRole("button", { name: "Chọn kịch bản này" })
    );
    await waitFor(() => {
      expect(api.setTimelineFeatured).toHaveBeenCalledWith("t-other", true);
    });
    await waitFor(() => {
      expect(sectionTitles()).toEqual([
        "Đã dựng video (2)",
        "Kịch bản được chọn (2)",
        "Ý tưởng chưa có kịch bản (1)",
      ]);
    });
    expect(
      within(cardOf("Kịch bản bình thường")).getByRole("button", { name: "Bỏ chọn kịch bản này" })
    ).toBeInTheDocument();
    expect(within(cardOf("Kịch bản bình thường")).getByText("Được chọn")).toBeInTheDocument();
    // Không phải tải lại cả trang.
    expect(api.getConcepts).toHaveBeenCalledTimes(1);
  });

  it("bỏ chọn một kịch bản chưa dựng: thẻ rơi xuống 'Kịch bản khác'", async () => {
    vi.mocked(api.setTimelineFeatured).mockResolvedValue(
      tl("t-featured", "c-featured", { featured: false })
    );
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });

    fireEvent.click(
      within(cardOf("Kịch bản bún chả được chọn")).getByRole("button", {
        name: "Bỏ chọn kịch bản này",
      })
    );
    await waitFor(() => {
      expect(api.setTimelineFeatured).toHaveBeenCalledWith("t-featured", false);
    });
    await waitFor(() => {
      expect(sectionTitles()).toEqual([
        "Đã dựng video (2)",
        "Kịch bản khác (2)",
        "Ý tưởng chưa có kịch bản (1)",
      ]);
    });
  });

  it("bỏ chọn kịch bản đã dựng thì vẫn ở nhóm 'Đã dựng video'", async () => {
    vi.mocked(api.setTimelineFeatured).mockResolvedValue(
      tl("t-both", "c-both", { render_id: "r2", render_status: "approved", featured: false })
    );
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });

    fireEvent.click(
      within(cardOf("Video vừa chọn vừa dựng")).getByRole("button", {
        name: "Bỏ chọn kịch bản này",
      })
    );
    await waitFor(() => {
      expect(
        within(cardOf("Video vừa chọn vừa dựng")).getByRole("button", { name: "Chọn kịch bản này" })
      ).toBeInTheDocument();
    });
    expect(sectionTitles()[0]).toBe("Đã dựng video (2)");
  });

  it("API lỗi: báo rõ lý do ở thẻ, thẻ giữ nguyên nhóm", async () => {
    vi.mocked(api.setTimelineFeatured).mockRejectedValue(new Error("Máy chủ không phản hồi"));
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });

    fireEvent.click(
      within(cardOf("Kịch bản bình thường")).getByRole("button", { name: "Chọn kịch bản này" })
    );
    const alert = await within(cardOf("Kịch bản bình thường")).findByRole("alert");
    expect(alert.textContent).toContain("Không đổi được trạng thái chọn");
    expect(alert.textContent).toContain("Máy chủ không phản hồi");
    expect(sectionTitles()).toEqual([
      "Đã dựng video (2)",
      "Kịch bản được chọn (1)",
      "Kịch bản khác (1)",
      "Ý tưởng chưa có kịch bản (1)",
    ]);
    // Bấm lại được sau khi lỗi.
    expect(
      within(cardOf("Kịch bản bình thường")).getByRole("button", { name: "Chọn kịch bản này" })
    ).toBeEnabled();
  });

  it("thanh lọc: 'Đã có kịch bản' ẩn nhóm cuối, 'Chưa có kịch bản' chỉ còn nhóm cuối", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });

    fireEvent.click(screen.getByRole("button", { name: "Đã có kịch bản (4)" }));
    expect(sectionTitles()).toEqual([
      "Đã dựng video (2)",
      "Kịch bản được chọn (1)",
      "Kịch bản khác (1)",
    ]);

    fireEvent.click(screen.getByRole("button", { name: "Chưa có kịch bản (1)" }));
    expect(sectionTitles()).toEqual(["Ý tưởng chưa có kịch bản (1)"]);

    fireEvent.click(screen.getByRole("button", { name: "Tất cả (5)" }));
    expect(sectionTitles()).toHaveLength(4);
  });

  it("ô tìm áp vào mọi nhóm, nhóm rỗng biến mất", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });

    fireEvent.change(screen.getByRole("searchbox", { name: /tìm ý tưởng/i }), {
      target: { value: "bún chả" },
    });
    expect(sectionTitles()).toEqual(["Kịch bản được chọn (1)"]);
    expect(cardTitles()).toEqual(["Kịch bản bún chả được chọn"]);
  });

  it("số #n giữ quy ước theo thời gian tạo (cũ nhất = #1) bất kể nhóm", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Video phở đã dựng" });
    const numberOf = (title: string) => within(cardOf(title)).getByTestId("idea-number").textContent;
    expect(numberOf("Video phở đã dựng")).toBe("#1");
    expect(numberOf("Kịch bản bún chả được chọn")).toBe("#3");
    expect(numberOf("Ý tưởng chưa lập")).toBe("#5");
  });
});
