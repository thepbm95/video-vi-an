import { render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import StepIdeas from "./StepIdeas";

const noJob = { jobId: null, conceptId: null, onScriptQueued: vi.fn(), onOpenScript: vi.fn() };
import * as api from "@/lib/api";

vi.mock("@/lib/api");

// Cách đánh số: theo thời gian tạo, ý tưởng cũ nhất là #1, mới nhất có số lớn nhất.
const LONG_BODY =
  "Cá lăng tươi ướp nghệ và riềng, nướng chậm trên than hoa cho thơm lừng. " +
  "Khách được ăn kèm bún, rau thơm và mắm tôm pha riêng của nhà hàng, " +
  "mỗi bàn đều có bếp than nhỏ để giữ nóng suốt bữa ăn.";

const concepts: api.ConceptOut[] = [
  {
    id: "concept-new",
    pillar: "food_craving",
    summary: "Chả cá lăng nướng than\nHook: Một miếng là nhớ mãi\n" + LONG_BODY,
    status: "proposed",
    score: 0.9,
    created_at: "2026-10-30T10:00:00Z",
  },
  {
    id: "concept-scripting",
    pillar: "brand_story",
    summary: "Câu chuyện bếp trưởng\nHook: Ba mươi năm bên bếp lửa\nBếp trưởng kể về nghề.",
    status: "scripting",
    score: 0.8,
    created_at: "2026-10-29T10:00:00Z",
  },
  {
    id: "concept-old",
    pillar: "food_craving",
    summary: "Phở bò thố đá\nHook: Nóng hổi từng thìa\nNước dùng hầm 12 tiếng.",
    status: "validated",
    score: 0.95,
    created_at: "2026-10-28T10:00:00Z",
  },
];

const timelines: api.TimelinePage = {
  items: [
    {
      id: "tl-old",
      concept_id: "concept-old",
      script_id: "sc-old",
      duration_ms: 30000,
      validation_status: "valid",
      needs_claim_review: false,
      featured: false,
      created_at: "2026-10-28T11:00:00Z",
      title: "Kịch bản phở thố đá",
      hook: "Hơi nóng bốc lên nghi ngút",
      render_status: "awaiting_human_review",
    },
  ],
  total: 1,
  limit: 50,
  offset: 0,
};

function setup() {
  vi.mocked(api.getConcepts).mockResolvedValue(concepts);
  vi.mocked(api.getVoices).mockResolvedValue([]);
  vi.mocked(api.getTimelines).mockResolvedValue(timelines);
  vi.mocked(api.getClaims).mockResolvedValue([]);
}

const cards = () => screen.getAllByTestId("idea-card");

describe("thẻ ý tưởng: tách tiêu đề/hook, chip trạng thái, số thứ tự, lọc", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setup();
    // Chỉ giả "bây giờ" (30/10/2026 19:00 giờ Việt Nam); timer thật vẫn chạy cho waitFor.
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-10-30T12:00:00Z") });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("tách summary thành tiêu đề, hook có nhãn và tóm tắt; không còn khối chữ dính liền", async () => {
    render(<StepIdeas {...noJob} />);
    const title = await screen.findByRole("heading", { name: "Phở bò thố đá" });
    const card = title.closest("[data-testid='idea-card']") as HTMLElement;

    expect(within(card).getByText("Chữ mở đầu")).toBeInTheDocument();
    expect(within(card).getByText("Nóng hổi từng thìa")).toBeInTheDocument();
    expect(within(card).getByText("Nước dùng hầm 12 tiếng.")).toBeInTheDocument();
    // Tiêu đề không chứa chữ "Hook:" hay phần tóm tắt.
    expect(title.textContent).toBe("Phở bò thố đá");
    expect(screen.queryByText(/Hook: /)).not.toBeInTheDocument();
  });

  it("chip trạng thái ở đầu thẻ: đã có / đang lập / chưa có kịch bản, kèm trạng thái duyệt và dựng", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Phở bò thố đá" });

    const byTitle = (name: string) =>
      screen.getByRole("heading", { name }).closest("[data-testid='idea-card']") as HTMLElement;

    const scripted = byTitle("Phở bò thố đá");
    expect(within(scripted).getByText("Đã có kịch bản")).toBeInTheDocument();
    expect(within(scripted).getByText("Hợp lệ")).toBeInTheDocument();
    expect(within(scripted).getByText("Chờ duyệt")).toBeInTheDocument();

    const scripting = byTitle("Câu chuyện bếp trưởng");
    expect(within(scripting).getByText("Đang viết kịch bản")).toBeInTheDocument();
    expect(within(scripting).queryByText("Hợp lệ")).not.toBeInTheDocument();

    const none = byTitle("Chả cá lăng nướng than");
    expect(within(none).getByText("Chưa có kịch bản")).toBeInTheDocument();
    expect(within(none).queryByText("Hợp lệ")).not.toBeInTheDocument();
  });

  it("mỗi thẻ có số thứ tự cố định theo thời gian tạo (cũ nhất #1, mới nhất #3)", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Phở bò thố đá" });

    const numberOf = (name: string) =>
      within(
        screen.getByRole("heading", { name }).closest("[data-testid='idea-card']") as HTMLElement
      ).getByTestId("idea-number").textContent;
    expect(numberOf("Phở bò thố đá")).toBe("#1");
    expect(numberOf("Câu chuyện bếp trưởng")).toBe("#2");
    expect(numberOf("Chả cá lăng nướng than")).toBe("#3");

    // Số không đổi khi lọc.
    fireEvent.click(screen.getByRole("button", { name: /^Chưa có kịch bản \(2\)$/ }));
    expect(numberOf("Chả cá lăng nướng than")).toBe("#3");
  });

  it("ý tưởng chưa có kịch bản gom theo ngày giờ Việt Nam: Hôm nay / Hôm qua, có số thẻ, ngày mới nhất trước", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Phở bò thố đá" });

    const groupHeadings = screen.getAllByTestId("day-heading").map((h) => h.textContent);
    expect(groupHeadings).toEqual(["Hôm nay · 30/10/2026 (1)", "Hôm qua · 29/10/2026 (1)"]);
    // Kịch bản đã dựng (Phở) lên đầu trang, rồi mới tới các ý tưởng chưa có kịch bản.
    const order = cards().map((c) => within(c).getByRole("heading").textContent);
    expect(order).toEqual(["Phở bò thố đá", "Chả cá lăng nướng than", "Câu chuyện bếp trưởng"]);
  });

  it("mỗi thẻ hiện ngày giờ tạo theo giờ Việt Nam ở góc thẻ", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Phở bò thố đá" });
    const stamps = cards().map((c) => within(c).getByTestId("idea-time").textContent);
    // 10:00 UTC = 17:00 giờ Việt Nam
    expect(stamps).toEqual(["28/10 17:00", "30/10 17:00", "29/10 17:00"]);
  });

  it("lọc thì nhóm ngày và số đếm trong tiêu đề nhóm cập nhật theo", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Phở bò thố đá" });
    fireEvent.click(screen.getByRole("button", { name: "Chưa có kịch bản (2)" }));
    expect(screen.getAllByTestId("day-heading").map((h) => h.textContent)).toEqual([
      "Hôm nay · 30/10/2026 (1)",
      "Hôm qua · 29/10/2026 (1)",
    ]);
    fireEvent.click(screen.getByRole("button", { name: "Đã có kịch bản (1)" }));
    expect(screen.queryAllByTestId("day-heading")).toHaveLength(0);
    expect(screen.getAllByTestId("section-heading").map((h) => h.textContent)).toEqual([
      "Đã dựng video (1)",
    ]);
  });

  it("thanh lọc có số đếm và lọc theo nhóm", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Phở bò thố đá" });

    expect(screen.getByRole("button", { name: "Tất cả (3)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Đã có kịch bản (1)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Chưa có kịch bản (2)" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Đã có kịch bản (1)" }));
    expect(cards()).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Phở bò thố đá" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Chưa có kịch bản (2)" }));
    expect(cards()).toHaveLength(2);
    expect(screen.queryByRole("heading", { name: "Phở bò thố đá" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Tất cả (3)" }));
    expect(cards()).toHaveLength(3);
  });

  it("ô tìm theo chữ trong tiêu đề/hook, không cần gõ dấu; không khớp thì báo rõ", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Phở bò thố đá" });
    const search = screen.getByRole("searchbox", { name: /tìm ý tưởng/i });

    fireEvent.change(search, { target: { value: "ca lang" } });
    expect(cards()).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Chả cá lăng nướng than" })).toBeInTheDocument();

    // Tìm theo hook của ý tưởng.
    fireEvent.change(search, { target: { value: "ba mươi năm" } });
    expect(cards()).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Câu chuyện bếp trưởng" })).toBeInTheDocument();

    fireEvent.change(search, { target: { value: "xyz không có" } });
    expect(screen.queryAllByTestId("idea-card")).toHaveLength(0);
    expect(screen.getByText(/không có ý tưởng nào khớp/i)).toBeInTheDocument();
  });

  it("tóm tắt dài được gập lại, có 'Xem thêm' / 'Thu gọn'", async () => {
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Chả cá lăng nướng than" });

    const more = screen.getByRole("button", { name: "Xem thêm" });
    const body = screen.getByText(LONG_BODY);
    expect(body.className).toMatch(/line-clamp/);
    fireEvent.click(more);
    expect(screen.getByText(LONG_BODY).className).not.toMatch(/line-clamp/);
    fireEvent.click(screen.getByRole("button", { name: "Thu gọn" }));
    expect(screen.getByText(LONG_BODY).className).toMatch(/line-clamp/);

    // Tóm tắt ngắn của hai thẻ kia không có nút: chỉ còn đúng một "Xem thêm".
    expect(screen.getAllByRole("button", { name: "Xem thêm" })).toHaveLength(1);
  });

  it("nút 'Viết kịch bản' giữ nguyên hành vi: chỉ ở ý tưởng chưa có kịch bản", async () => {
    vi.mocked(api.scriptConcept).mockResolvedValue({ id: "job-script-1" } as api.JobOut);
    render(<StepIdeas {...noJob} />);
    await screen.findByRole("heading", { name: "Chả cá lăng nướng than" });

    // Chỉ ý tưởng "proposed" chưa có kịch bản có nút; đang lập thì không.
    const buttons = screen.getAllByRole("button", { name: "Viết kịch bản" });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]);
    await waitFor(() => {
      expect(api.scriptConcept).toHaveBeenCalledWith("concept-new");
    });
  });
});
