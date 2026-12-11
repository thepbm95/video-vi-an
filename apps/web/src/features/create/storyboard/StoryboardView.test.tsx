import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import * as animApi from "@/features/editor/addScene/addSceneApi";
import * as transitionApi from "@/features/editor/transition/transitionApi";
import { optionsFixture } from "@/features/editor/transition/transitionFixtures";
import StoryboardView from "./StoryboardView";

vi.mock("@/lib/api");
vi.mock("@/features/editor/addScene/addSceneApi");
vi.mock("@/features/editor/transition/transitionApi", async () => {
  const actual = await vi.importActual<typeof import("@/features/editor/transition/transitionApi")>("@/features/editor/transition/transitionApi");
  return { ...actual, getFormatTransitions: vi.fn() };
});

const job = (id: string) => ({ id, kind: "concept_generate", status: "queued", attempt: 0, max_attempts: 3, created_at: "2026-12-10T03:00:00Z" }) as api.JobOut;
const err = (status: number, message: string, code?: string) => Object.assign(new Error(message), { status, code });

const shot = (index: number, over: Partial<api.StoryboardShotOut> = {}): api.StoryboardShotOut => ({
  index,
  role: "food",
  source: "library",
  scene_id: `s${index}`,
  keyframe_url: `/api/media/keyframe-${index + 1}`,
  content: `Nội dung cảnh ${index + 1}`,
  on_screen_text: null,
  look: null,
  effect: null,
  transition: "dissolve",
  duration_ms: 2000,
  suggestions: [],
  warnings: [],
  ...over,
});
const SHOTS = [
  shot(0, { on_screen_text: "Mỗi chiếc chả", effect: "push_in", look: "warm_bloom", transition: "whip", duration_ms: 2400, content: "Phòng ăn ấm đèn vàng" }),
  shot(1, { content: "Lá lốt hái sáng nay", on_screen_text: "Lá lốt hái sáng nay" }),
  shot(2, {
    content: "Người bếp đảo chảo lửa to",
    effect: "rack_focus",
    suggestions: [
      { kind: "threejs", value: "sparks2", reason: "Lửa to", used: false },
      { kind: "flow", value: "Cận cảnh tay cuốn chả", reason: "Kho chưa có", used: false },
    ],
  }),
  shot(3, { transition: null, content: "Mời khách vào quán", duration_ms: 2200 }),
];
const board = (over: Partial<api.StoryboardOut> = {}): api.StoryboardOut =>
  ({
    concept_id: "c1",
    status: "shortlisted",
    pillar: "food_craving",
    format: "story",
    concept_summary: "Đôi tay cuốn chả\nHook: Mỗi chiếc chả đều cuốn bằng tay\nKể chuyện.",
    summary: "Kể chuyện chả lá lốt từ đôi tay người bếp.",
    shots: SHOTS,
    duration_ms: 8600,
    visual_plan: { font_pack: "vi_an" },
    coverage: { ok: true, covered: [], missing: [], unverified_dishes: [], offers: [] },
    approved: false,
    approve_blocked: null,
    review: null,
    ...over,
  }) as api.StoryboardOut;
const offers = [
  { action: "upload", label: "Bổ sung clip", note: "Quay hoặc tải thêm clip cho các cảnh thiếu, rồi kiểm kho lại.", needs_confirm: false },
  { action: "animated", label: "Dùng cảnh hoạt hoạ", note: "Miễn phí: tạo clip hoạt hoạ cho từng cảnh thiếu.", needs_confirm: false },
  { action: "flow", label: "Tạo bằng AI Flow", note: "Tốn lượt: chỉ chạy khi bạn đồng ý dùng lượt.", needs_confirm: true },
  { action: "edit_idea", label: "Sửa ý tưởng", note: "Bỏ hoặc đổi các cảnh thiếu trong ý tưởng.", needs_confirm: false },
] as const;
const missingCoverage = (over: Partial<api.StoryboardCoverageOut> = {}): api.StoryboardCoverageOut =>
  ({
    ok: false,
    covered: [
      { shot_index: 0, description: "Phòng ăn ấm đèn vàng", shot_query: "a", scene_id: "s0", score: 0.9 },
      { shot_index: 1, description: "Lá lốt trên khay", shot_query: "b", scene_id: "s1", score: 0.8 },
      { shot_index: 3, description: "Mẹt món đủ đầy", shot_query: "c", scene_id: "s3", score: 0.8 },
    ],
    missing: [
      { shot_index: 2, description: "cận cảnh tay cuốn chả lá lốt", shot_query: "q", reason: "low_relevance", best_score: 0.31, best_scene_id: "x", best_keyframe_url: "/api/media/keyframe-5" },
      { shot_index: 4, description: "khách cắn miếng chả đầu tiên", shot_query: "q2", reason: "no_match", best_score: null },
    ],
    unverified_dishes: [],
    offers: [...offers],
    ...over,
  }) as api.StoryboardCoverageOut;
const noBoard = () => {
  vi.mocked(api.getStoryboard).mockRejectedValue(err(404, "Không tìm thấy bảng phân cảnh."));
};
const coverageState = (coverage: api.StoryboardCoverageOut, status: api.ConceptStatus = "proposed") =>
  ({ concept_id: "c1", status, has_storyboard: false, coverage }) as api.CoverageStateOut;
const concept = { id: "c1", status: "proposed", format: "story", summary: "Đôi tay cuốn chả\nHook: Mỗi chiếc chả\nKể chuyện chả lá lốt." } as api.ConceptOut;

const ANIMATED_OPTIONS = {
  enabled: true,
  disabled_reason: null,
  label: "Cảnh hoạt hoạ do máy dựng",
  seconds: [2, 3, 5],
  templates: [
    { id: "intro_card", label: "Thẻ mở đầu", note: "Tên quán lấy từ Cài đặt.", needs_dish: false, available: true, reason: null, dishes: [] },
    { id: "price_card", label: "Thẻ giá", note: "", needs_dish: true, available: true, reason: null, dishes: ["Gỏi cuốn tôm thịt"] },
    { id: "place_card", label: "Thẻ địa chỉ quán", note: "", needs_dish: false, available: false, reason: "Thiếu ở nguồn: chưa có địa chỉ quán.", dishes: [] },
  ],
} as unknown as animApi.AnimatedOptions;

const row = (n: number) => document.querySelector(`[data-row="${n}"]`) as HTMLElement;
const okButton = () => screen.getByRole("button", { name: /OK, chuyển sang biên tập|Chưa thể chuyển sang biên tập/ });
const renderBoard = async (props: Partial<React.ComponentProps<typeof StoryboardView>> = {}) => {
  const onJob = vi.fn();
  const utils = render(<StoryboardView conceptId="c1" concept={concept} onJob={onJob} {...props} />);
  await screen.findByRole("list", { name: "Các cảnh của ý tưởng" });
  return { onJob, ...utils };
};

describe("StoryboardView: duyệt bảng phân cảnh", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getStoryboard).mockResolvedValue(board());
    vi.mocked(transitionApi.getFormatTransitions).mockResolvedValue(optionsFixture({ max_strong: 2 }));
  });

  it("mỗi cảnh có ảnh, nội dung, chữ trên hình, hiệu ứng, chuyển cảnh, giây, Hợp/Đổi và ô góp ý", async () => {
    await renderBoard();
    const first = within(row(0));
    expect(first.getByRole("img", { name: "Phòng ăn ấm đèn vàng" })).toHaveAttribute("src", "/api/media/keyframe-1");
    expect(row(0)).toHaveTextContent("Nội dung cảnh · Phòng ăn ấm đèn vàng");
    expect(row(0)).toHaveTextContent("Mỗi chiếc chả");
    expect(row(0)).toHaveTextContent("Đẩy vào · Toả sáng ấm");
    expect(row(0)).toHaveTextContent("Vụt ngang nhoè");
    expect(row(0)).toHaveTextContent("2,4 giây");
    expect(first.getByRole("button", { name: "Hợp" })).toHaveAttribute("aria-pressed", "false");
    expect(first.getByRole("button", { name: "Đổi" })).toBeInTheDocument();
    expect(first.getByLabelText("Góp ý cho cảnh 1")).toBeInTheDocument();
    expect(row(1)).toHaveTextContent("Không có chữ".replace("Không có chữ", "Lá lốt hái sáng nay"));
    expect(row(3)).toHaveTextContent("Hết video");
    expect(row(2)).toHaveTextContent("Mờ sang nét");
  });

  it("đầu bảng: tiêu đề, chữ mở đầu, tóm tắt, chip thời lượng, kiểu, bộ chữ, số cảnh, chuyển cảnh mạnh", async () => {
    await renderBoard();
    expect(screen.getByRole("heading", { name: "Đôi tay cuốn chả" })).toBeInTheDocument();
    expect(screen.getByText("Tóm tắt ý tưởng")).toBeInTheDocument();
    expect(screen.getByText("Kể chuyện chả lá lốt từ đôi tay người bếp.")).toBeInTheDocument();
    const chips = screen.getByRole("list", { name: "Thông tin chung" });
    expect(chips).toHaveTextContent("Thời lượng 9 giây");
    expect(chips).toHaveTextContent("Kiểu Kể chuyện món");
    expect(chips).toHaveTextContent("Bộ chữ Vị An");
    expect(chips).toHaveTextContent("Số cảnh 4");
    await waitFor(() => expect(chips).toHaveTextContent("Chuyển cảnh mạnh 1/2"));
    expect(transitionApi.getFormatTransitions).toHaveBeenCalledWith("story");
  });

  it("luật chuyển cảnh mạnh lấy từ máy chủ: số tối đa đổi theo máy chủ; máy chủ không trả lời thì không hiện chip (không đoán)", async () => {
    vi.mocked(transitionApi.getFormatTransitions).mockResolvedValue(optionsFixture({ max_strong: 3 }));
    const first = await renderBoard();
    await waitFor(() => expect(screen.getByRole("list", { name: "Thông tin chung" })).toHaveTextContent("Chuyển cảnh mạnh 1/3"));
    first.unmount();
    vi.mocked(transitionApi.getFormatTransitions).mockRejectedValue(new Error("lỗi"));
    await renderBoard();
    await new Promise((resolve) => setTimeout(resolve, 20));
    const chips = screen.getByRole("list", { name: "Thông tin chung" });
    expect(chips).toHaveTextContent("Số cảnh 4");
    expect(chips).not.toHaveTextContent("Chuyển cảnh mạnh");
  });

  it("cột Hiệu ứng chỉ hiệu ứng thường; 3D và Flow là chip gợi ý, mặc định chưa dùng; Flow có nhãn Tốn lượt", async () => {
    await renderBoard();
    const r = within(row(2));
    expect(row(2)).toHaveTextContent("Mờ sang nét");
    expect(r.getByText("Gợi ý 3D: Tia lửa theo nhịp đảo")).toBeInTheDocument();
    expect(r.getByText("Gợi ý cảnh AI: Cận cảnh tay cuốn chả")).toBeInTheDocument();
    expect(r.getByText("Tốn lượt")).toBeInTheDocument();
    expect(r.getAllByText("Chưa dùng")).toHaveLength(2);
    const effectCell = r.getByText("Hiệu ứng").parentElement!;
    expect(effectCell).not.toHaveTextContent(/3D|Flow|Tia lửa/);
  });

  describe("chip gợi ý 3D / Flow: quyết định được lưu ở máy chủ", () => {
    const withUsed = (shotIndex: number, position: number, used: boolean) =>
      board({
        shots: SHOTS.map((item) =>
          item.index === shotIndex ? { ...item, suggestions: item.suggestions.map((s, i) => (i === position ? { ...s, used } : s)) } : item
        ),
      });
    beforeEach(() => {
      vi.mocked(api.putSuggestionUse).mockImplementation(async (_id, shotIndex, position, used) => withUsed(shotIndex, position, used));
    });

    it("Dùng gợi ý 3D gọi máy chủ rồi hiện Sẽ dùng; Hoàn tác gọi lại với used=false", async () => {
      await renderBoard();
      const r = within(row(2));
      fireEvent.click(r.getAllByRole("button", { name: "Dùng" })[0]);
      expect(await r.findByText("Sẽ dùng")).toBeInTheDocument();
      expect(api.putSuggestionUse).toHaveBeenLastCalledWith("c1", 2, 0, true);
      fireEvent.click(r.getByRole("button", { name: "Hoàn tác" }));
      await waitFor(() => expect(r.getAllByText("Chưa dùng")).toHaveLength(2));
      expect(api.putSuggestionUse).toHaveBeenLastCalledWith("c1", 2, 0, false);
    });

    it("Bỏ qua gọi máy chủ với used=false rồi hiện Đã bỏ qua; Hoàn tác việc bỏ qua không gọi thêm", async () => {
      await renderBoard();
      const r = within(row(2));
      fireEvent.click(r.getAllByRole("button", { name: "Bỏ qua" })[0]);
      expect(await r.findByText("Đã bỏ qua")).toBeInTheDocument();
      await waitFor(() => expect(r.getByRole("button", { name: "Hoàn tác" })).toBeEnabled());
      expect(api.putSuggestionUse).toHaveBeenCalledTimes(1);
      expect(api.putSuggestionUse).toHaveBeenLastCalledWith("c1", 2, 0, false);
      fireEvent.click(r.getByRole("button", { name: "Hoàn tác" }));
      expect(r.getAllByText("Chưa dùng")).toHaveLength(2);
      expect(api.putSuggestionUse).toHaveBeenCalledTimes(1);
    });

    it("Dùng gợi ý Flow phải hỏi xác nhận tốn lượt trước; Thôi thì không gọi; Đồng ý mới gọi", async () => {
      await renderBoard();
      const r = within(row(2));
      fireEvent.click(r.getAllByRole("button", { name: "Dùng" })[1]);
      const confirm = screen.getByRole("group", { name: "Xác nhận tốn lượt" });
      expect(confirm).toHaveTextContent("Sẽ cần khoảng 10 lượt khi tạo cảnh này bằng Flow. Chưa tạo ngay.");
      expect(confirm).not.toHaveTextContent(/tốn 1 lượt/);
      expect(api.putSuggestionUse).not.toHaveBeenCalled();
      fireEvent.click(within(confirm).getByRole("button", { name: "Thôi" }));
      expect(screen.queryByRole("group", { name: "Xác nhận tốn lượt" })).toBeNull();
      expect(api.putSuggestionUse).not.toHaveBeenCalled();
      fireEvent.click(r.getAllByRole("button", { name: "Dùng" })[1]);
      expect(screen.queryByRole("button", { name: /^Đồng ý, dùng \d+ lượt$/ })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Đồng ý, sẽ dùng" }));
      expect(await r.findByText("Sẽ dùng")).toBeInTheDocument();
      expect(api.putSuggestionUse).toHaveBeenCalledTimes(1);
      expect(api.putSuggestionUse).toHaveBeenCalledWith("c1", 2, 1, true);
    });

    it("trạng thái Sẽ dùng do máy chủ giữ: mở lại bảng vẫn thấy", async () => {
      vi.mocked(api.getStoryboard).mockResolvedValue(withUsed(2, 1, true));
      await renderBoard();
      expect(within(row(2)).getByText("Sẽ dùng")).toBeInTheDocument();
      expect(within(row(2)).getAllByText("Chưa dùng")).toHaveLength(1);
    });

    it("máy chủ từ chối (AI đang bận): hiện câu của máy chủ, chip vẫn chưa dùng, bấm lại được", async () => {
      vi.mocked(api.putSuggestionUse).mockRejectedValueOnce(err(409, "AI đang làm việc với ý tưởng này: chờ xong rồi hãy tiếp tục.", "storyboard_busy"));
      await renderBoard();
      const r = within(row(2));
      fireEvent.click(r.getAllByRole("button", { name: "Dùng" })[0]);
      expect(await r.findByRole("alert")).toHaveTextContent("AI đang làm việc với ý tưởng này");
      expect(r.getAllByText("Chưa dùng")).toHaveLength(2);
      fireEvent.click(r.getAllByRole("button", { name: "Dùng" })[0]);
      expect(await r.findByText("Sẽ dùng")).toBeInTheDocument();
      expect(r.queryByRole("alert")).toBeNull();
    });

    it("lưu quyết định không làm mất bản duyệt Hợp/Đổi chưa lưu", async () => {
      await renderBoard();
      fireEvent.click(within(row(0)).getByRole("button", { name: "Đổi" }));
      fireEvent.click(within(row(2)).getAllByRole("button", { name: "Dùng" })[0]);
      await within(row(2)).findByText("Sẽ dùng");
      expect(within(row(0)).getByRole("button", { name: "Đổi" })).toHaveAttribute("aria-pressed", "true");
    });
  });

  it("đếm hợp / cần đổi / chưa xem; còn cảnh Đổi thì nút OK khoá và đổi chữ; đổi lại Hợp thì mở", async () => {
    await renderBoard();
    const footer = okButton().parentElement!.parentElement!;
    expect(footer).toHaveTextContent("0 hợp · 0 cần đổi · 4 chưa xem");
    expect(okButton()).toBeEnabled();
    expect(okButton()).toHaveTextContent("OK, chuyển sang biên tập");
    fireEvent.click(within(row(0)).getByRole("button", { name: "Hợp" }));
    fireEvent.click(within(row(1)).getByRole("button", { name: "Đổi" }));
    expect(footer).toHaveTextContent("1 hợp · 1 cần đổi · 2 chưa xem");
    expect(okButton()).toBeDisabled();
    expect(okButton()).toHaveTextContent("Chưa thể chuyển sang biên tập");
    expect(screen.getByText(/Còn cảnh đang đánh dấu Đổi/)).toBeInTheDocument();
    fireEvent.click(within(row(1)).getByRole("button", { name: "Hợp" }));
    expect(okButton()).toBeEnabled();
  });

  it("gõ góp ý vào cảnh chưa đánh dấu thì cảnh đó thành Đổi", async () => {
    await renderBoard();
    fireEvent.change(within(row(2)).getByLabelText("Góp ý cho cảnh 3"), { target: { value: "Cảnh hơi tối" } });
    expect(within(row(2)).getByRole("button", { name: "Đổi" })).toHaveAttribute("aria-pressed", "true");
  });

  it("OK, chuyển sang biên tập: chưa đổi gì thì chỉ gửi duyệt (không lưu), báo việc viết kịch bản cho màn Tạo video", async () => {
    vi.mocked(api.approveStoryboard).mockResolvedValue(job("job-s"));
    const { onJob } = await renderBoard();
    fireEvent.click(okButton());
    await waitFor(() => expect(onJob).toHaveBeenCalledWith(job("job-s"), "write"));
    expect(api.putStoryboardReview).not.toHaveBeenCalled();
    expect(api.approveStoryboard).toHaveBeenCalledWith("c1");
  });

  it("OK sau khi đánh dấu Hợp: lưu bản duyệt trước rồi mới duyệt, đúng thứ tự; bấm đúp chỉ gửi một lần", async () => {
    const order: string[] = [];
    vi.mocked(api.putStoryboardReview).mockImplementation(async () => {
      order.push("put");
      return board();
    });
    vi.mocked(api.approveStoryboard).mockImplementation(async () => {
      order.push("approve");
      return job("job-s");
    });
    const { onJob } = await renderBoard();
    fireEvent.click(within(row(0)).getByRole("button", { name: "Hợp" }));
    fireEvent.change(within(row(1)).getByLabelText("Góp ý cho cảnh 2"), { target: { value: "  ổn  " } });
    fireEvent.click(within(row(1)).getByRole("button", { name: "Hợp" })); // note typed first made it Đổi; Hợp replaces it
    const ok = okButton();
    fireEvent.click(ok);
    fireEvent.click(ok);
    await waitFor(() => expect(onJob).toHaveBeenCalledTimes(1));
    expect(order).toEqual(["put", "approve"]);
    expect(api.putStoryboardReview).toHaveBeenCalledWith("c1", {
      shots: [
        { index: 0, verdict: "hop", reason_codes: [] },
        { index: 1, verdict: "hop", reason_codes: [], note: "ổn" },
      ],
    });
  });

  it("máy chủ từ chối duyệt: hiện câu tiếng Việt của máy chủ, không chuyển màn", async () => {
    vi.mocked(api.approveStoryboard).mockRejectedValue(err(409, "Kho clip còn thiếu 1 cảnh của bảng này.", "storyboard_missing_scenes"));
    const { onJob } = await renderBoard();
    fireEvent.click(okButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("Kho clip còn thiếu 1 cảnh của bảng này.");
    expect(onJob).not.toHaveBeenCalled();
    expect(okButton()).toBeEnabled();
  });

  it("máy chủ nói chưa duyệt được (bản duyệt chưa đổi): khoá theo lý do của máy chủ", async () => {
    vi.mocked(api.getStoryboard).mockResolvedValue(board({ approve_blocked: "Ý tưởng không còn ở bước duyệt bảng phân cảnh." }));
    await renderBoard();
    expect(okButton()).toBeDisabled();
    expect(screen.getByText("Ý tưởng không còn ở bước duyệt bảng phân cảnh.")).toBeInTheDocument();
  });

  it("đã có kịch bản: thay nút OK bằng đường mở màn biên tập", async () => {
    await renderBoard({ timelineId: "tl-3" });
    expect(screen.getByRole("link", { name: "Mở màn biên tập" })).toHaveAttribute("href", "/edit?timeline=tl-3");
    expect(screen.queryByRole("button", { name: /OK, chuyển sang biên tập/ })).toBeNull();
  });

  describe("Gửi AI chỉnh ý tưởng", () => {
    it("khoá khi chưa có cảnh Đổi hay góp ý chung; có Đổi hoặc góp ý thì lưu bản duyệt rồi gửi một lượt", async () => {
      vi.mocked(api.putStoryboardReview).mockResolvedValue(board());
      vi.mocked(api.reviseStoryboard).mockResolvedValue(job("job-r"));
      const { onJob } = await renderBoard();
      const send = screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" });
      expect(send).toBeDisabled();
      fireEvent.click(within(row(1)).getByRole("button", { name: "Đổi" }));
      fireEvent.change(within(row(1)).getByLabelText("Góp ý cho cảnh 2"), { target: { value: "Rau hơi tối" } });
      fireEvent.change(screen.getByLabelText("Góp ý cả ý tưởng"), { target: { value: " thêm cảnh đảo chảo " } });
      expect(send).toBeEnabled();
      fireEvent.click(send);
      await waitFor(() => expect(onJob).toHaveBeenCalledWith(job("job-r"), "revise"));
      expect(api.putStoryboardReview).toHaveBeenCalledWith("c1", {
        shots: [{ index: 1, verdict: "doi", reason_codes: [], note: "Rau hơi tối" }],
        note: "thêm cảnh đảo chảo",
      });
      expect(api.reviseStoryboard).toHaveBeenCalledWith("c1");
    });

    it("AI đang bận (409): hiện câu của máy chủ, nút mở lại", async () => {
      vi.mocked(api.putStoryboardReview).mockRejectedValue(err(409, "AI đang làm việc với ý tưởng này: chờ xong rồi hãy tiếp tục.", "storyboard_busy"));
      await renderBoard();
      fireEvent.change(screen.getByLabelText("Góp ý cả ý tưởng"), { target: { value: "đổi nhịp" } });
      fireEvent.click(screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("AI đang làm việc với ý tưởng này");
      expect(api.reviseStoryboard).not.toHaveBeenCalled();
      expect(screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" })).toBeEnabled();
    });
  });

  it("bản duyệt đã lưu ở máy chủ được nạp lại (Đổi, góp ý từng cảnh và góp ý chung)", async () => {
    vi.mocked(api.getStoryboard).mockResolvedValue(
      board({ review: { shots: [{ index: 2, verdict: "doi", reason_codes: [], note: "Lửa chưa đủ to" }], note: "Thêm cảnh lửa" } })
    );
    await renderBoard();
    expect(within(row(2)).getByRole("button", { name: "Đổi" })).toHaveAttribute("aria-pressed", "true");
    expect(within(row(2)).getByLabelText("Góp ý cho cảnh 3")).toHaveValue("Lửa chưa đủ to");
    expect(screen.getByLabelText("Góp ý cả ý tưởng")).toHaveValue("Thêm cảnh lửa");
  });

  it("lỗi đọc bảng: báo bằng tiếng Việt và có nút Tải lại", async () => {
    vi.mocked(api.getStoryboard).mockRejectedValueOnce(new Error("Failed to fetch"));
    render(<StoryboardView conceptId="c1" onJob={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa mở được bảng phân cảnh. Thử lại sau ít phút.");
    fireEvent.click(screen.getByRole("button", { name: "Tải lại" }));
    expect(await screen.findByRole("list", { name: "Các cảnh của ý tưởng" })).toBeInTheDocument();
  });

  it("món chưa xác minh ở một cảnh hiện lời nhắc kiểm lại trước khi duyệt", async () => {
    vi.mocked(api.getStoryboard).mockResolvedValue(
      board({ shots: [shot(0, { warnings: ["Tên món “Cá kho tộ” chưa được xác minh cho cảnh này: hãy kiểm lại trước khi duyệt."] }), ...SHOTS.slice(1)] })
    );
    await renderBoard();
    expect(row(0)).toHaveTextContent("Tên món “Cá kho tộ” chưa được xác minh");
  });

  it("không chữ cấm, không mã kỹ thuật (mở sẵn mọi '?' và xác nhận tốn lượt)", async () => {
    const { container } = await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: "Giải thích phần duyệt cảnh" }));
    fireEvent.click(within(row(2)).getAllByRole("button", { name: "Dùng" })[1]);
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });
});

describe("StoryboardView: khối kiểm kho cảnh khi kho thiếu cảnh", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    noBoard();
    vi.mocked(api.getCoverage).mockResolvedValue(coverageState(missingCoverage()));
    vi.mocked(animApi.getAnimatedOptions).mockResolvedValue(ANIMATED_OPTIONS);
  });

  it("dừng ở màn duyệt: báo thiếu 2 cảnh, liệt kê nguyên văn từng cảnh thiếu, đủ 4 nút đề nghị", async () => {
    await renderBoard();
    expect(screen.getByRole("heading", { name: "Thiếu 2 cảnh, chưa thể viết kịch bản" })).toBeInTheDocument();
    expect(screen.getByText(/Vị An không tự bịa cảnh để lấp chỗ trống/)).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Các cảnh còn thiếu" });
    expect(list).toHaveTextContent("Cảnh 3 · cận cảnh tay cuốn chả lá lốt");
    expect(list).toHaveTextContent("Cảnh 5 · khách cắn miếng chả đầu tiên");
    const group = screen.getByRole("group", { name: "Cách bổ sung cảnh thiếu" });
    expect(within(group).getAllByRole("button").map((b) => b.querySelector("span")?.firstChild?.textContent)).toEqual([
      "Bổ sung clip",
      "Dùng cảnh hoạt hoạ",
      "Tạo bằng AI Flow",
      "Sửa ý tưởng",
    ]);
    expect(within(group).getByText("Miễn phí")).toBeInTheDocument();
    expect(within(group).getByText("Tốn lượt")).toBeInTheDocument();
  });

  it("U-state: ô phương án đang chọn là ô đang mở, không phải mặc định Bổ sung clip", async () => {
    vi.mocked(api.resolveCoverage).mockResolvedValue({ action: "animated", message: "Đã ghi nhận.", shots: [], waiting: true } as unknown as api.CoverageResolutionOut);
    await renderBoard();
    const group = screen.getByRole("group", { name: "Cách bổ sung cảnh thiếu" });
    const offer = (name: RegExp) => within(group).getByRole("button", { name });
    // Chưa chọn gì: không ô nào đang chọn.
    for (const button of within(group).getAllByRole("button")) expect(button).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(offer(/Dùng cảnh hoạt hoạ/));
    await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
    // Khung tạo mẫu hoạt hoạ đang mở: ô này tô chọn (nền #3A2823, viền #DDC5A5), Bổ sung clip về nền thường (#2A221E).
    expect(offer(/Dùng cảnh hoạt hoạ/)).toHaveAttribute("aria-pressed", "true");
    expect(offer(/Dùng cảnh hoạt hoạ/)).toHaveClass("bg-ed-sel", "border-ed-accent");
    expect(offer(/Dùng cảnh hoạt hoạ/)).not.toHaveClass("bg-ed-primary");
    expect(offer(/Bổ sung clip/)).toHaveAttribute("aria-pressed", "false");
    expect(offer(/Bổ sung clip/)).toHaveClass("bg-ed-sub");
    expect(offer(/Bổ sung clip/)).not.toHaveClass("bg-ed-primary", "bg-ed-sel");
  });

  it("U-state: chọn Bổ sung clip sau đó thì ô tô chọn chuyển sang Bổ sung clip và khung hoạt hoạ đóng", async () => {
    vi.mocked(api.resolveCoverage)
      .mockResolvedValueOnce({ action: "animated", message: "Đã ghi nhận.", shots: [], waiting: true } as unknown as api.CoverageResolutionOut)
      .mockResolvedValueOnce({ action: "upload", message: "Đã ghi nhận.", shots: [{ shot_index: 2, description: "cận cảnh" }], waiting: false } as unknown as api.CoverageResolutionOut);
    await renderBoard();
    const group = screen.getByRole("group", { name: "Cách bổ sung cảnh thiếu" });
    fireEvent.click(within(group).getByRole("button", { name: /Dùng cảnh hoạt hoạ/ }));
    await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
    fireEvent.click(within(group).getByRole("button", { name: /Bổ sung clip/ }));
    await waitFor(() => expect(within(group).getByRole("button", { name: /Bổ sung clip/ })).toHaveAttribute("aria-pressed", "true"));
    expect(within(group).getByRole("button", { name: /Dùng cảnh hoạt hoạ/ })).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("group", { name: "Mẫu hoạt hoạ" })).not.toBeInTheDocument();
  });

  it("U-state: lựa chọn đã lưu ở máy chủ cũng là ô đang chọn khi mở lại màn", async () => {
    vi.mocked(api.getCoverage).mockResolvedValue(coverageState(missingCoverage({ choice: { action: "animated", shots: [2, 4], cost_confirmed: false } })));
    await renderBoard();
    const group = screen.getByRole("group", { name: "Cách bổ sung cảnh thiếu" });
    expect(within(group).getByRole("button", { name: /Dùng cảnh hoạt hoạ/ })).toHaveAttribute("aria-pressed", "true");
    expect(within(group).getByRole("button", { name: /Bổ sung clip/ })).toHaveAttribute("aria-pressed", "false");
  });

  it("nút OK khoá và đổi chữ; nói rõ vì sao; không có nút Hợp/Đổi vì không có bảng để duyệt", async () => {
    await renderBoard();
    expect(okButton()).toBeDisabled();
    expect(okButton()).toHaveTextContent("Chưa thể chuyển sang biên tập");
    expect(screen.getByText(/Còn thiếu 2 cảnh/)).toBeInTheDocument();
    expect(okButton().parentElement!.parentElement!).toHaveTextContent("3 cảnh đã có · 2 cảnh thiếu");
    expect(screen.queryByRole("button", { name: "Hợp" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Đổi" })).toBeNull();
    fireEvent.click(okButton());
    expect(api.approveStoryboard).not.toHaveBeenCalled();
  });

  it("không hiện cảnh ảo: chỉ có đúng các cảnh kiểm kho nêu, cảnh thiếu không có ảnh, không có chữ trên hình do AI bịa", async () => {
    const { container } = await renderBoard();
    const rows = [...container.querySelectorAll("[data-row]")] as HTMLElement[];
    expect(rows.map((r) => r.dataset.row)).toEqual(["0", "1", "2", "3", "4"]);
    const missingRows = rows.filter((r) => r.dataset.missing === "true");
    expect(missingRows).toHaveLength(2);
    for (const r of missingRows) expect(within(r).queryByRole("img", { name: /.+/ })).toBeNull();
    expect(missingRows[0]).toHaveTextContent("Cần có · cận cảnh tay cuốn chả lá lốt");
    expect(missingRows[0]).toHaveTextContent("Thiếu cảnh");
    expect(container.textContent).not.toMatch(/Chữ trên hình|Chuyển sang cảnh sau/);
    expect(container.querySelectorAll("img")).toHaveLength(0);
  });

  it("Xem 1 cảnh gần giống mở khung nhỏ kèm một câu lý do, không có điểm số; cảnh không có gần giống ghi rõ", async () => {
    const { container } = await renderBoard();
    const rows = [...container.querySelectorAll("[data-missing='true']")] as HTMLElement[];
    expect(within(rows[1]).getByText("Chưa có cảnh nào gần giống trong kho.")).toBeInTheDocument();
    fireEvent.click(within(rows[0]).getByRole("button", { name: "Xem 1 cảnh gần giống" }));
    expect(within(rows[0]).getByRole("img", { name: "Cảnh gần giống trong kho" })).toHaveAttribute("src", "/api/media/keyframe-5");
    expect(rows[0]).toHaveTextContent("Có cảnh gần giống nhưng chưa đủ khớp với cảnh cần.");
    expect(container.textContent).not.toMatch(/0[.,]31|điểm/i);
  });

  it("Bổ sung clip: ghi lựa chọn, hiện danh sách cảnh cần quay hoặc tải và đường tới Kho clip", async () => {
    vi.mocked(api.resolveCoverage).mockResolvedValue({
      action: "upload",
      message: "Cần quay hoặc tải thêm 2 cảnh (danh sách bên dưới). Tải clip lên rồi bấm Kiểm kho lại.",
      shots: [
        { shot_index: 2, description: "cận cảnh tay cuốn chả lá lốt" },
        { shot_index: 4, description: "khách cắn miếng chả đầu tiên" },
      ],
      waiting: false,
    } as unknown as api.CoverageResolutionOut);
    await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: /Bổ sung clip/ }));
    await waitFor(() => expect(api.resolveCoverage).toHaveBeenCalledWith("c1", "upload", false));
    expect(await screen.findByText("Cần quay hoặc tải thêm")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Mở Kho clip để tải clip lên" })).toHaveAttribute("href", "/sources");
  });

  describe("Dùng cảnh hoạt hoạ: tạo clip cho cảnh thiếu (J4)", () => {
    const resolved = {
      action: "animated",
      message: "Đã ghi nhận: dùng cảnh hoạt hoạ cho 2 cảnh thiếu.",
      shots: [],
      waiting: true,
    } as unknown as api.CoverageResolutionOut;
    const SOURCE_ID = "00000000-0000-4000-8000-000000000b01";
    const queued = (status: string, result: Record<string, unknown> | null = null) =>
      ({ id: "00000000-0000-4000-8000-000000000b02", kind: "source_import", status, attempt: 1, max_attempts: 3, created_at: "2026-12-10T03:00:00Z", result }) as api.JobOut;
    const clip = (status: string) =>
      ({ id: SOURCE_ID, import_status: status, scene_count: 1, scenes: [{ id: "scene-a", blocked: false, start_ms: 0, end_ms: 3000, keyframe_urls: [] }] }) as unknown as api.SourceDetail;

    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
    });
    afterEach(() => {
      vi.useRealTimers();
    });

    it("bấm nút ghi lựa chọn rồi hiện mẫu do máy chủ trả; mẫu thiếu dữ liệu xám kèm lý do; chưa tạo gì", async () => {
      vi.mocked(api.resolveCoverage).mockResolvedValue(resolved);
      await renderBoard();
      expect(animApi.getAnimatedOptions).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: /Dùng cảnh hoạt hoạ/ }));
      const templates = await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
      expect(within(templates).getAllByRole("button").map((b) => b.querySelector("span")?.textContent)).toEqual(["Thẻ mở đầu", "Thẻ giá", "Thẻ địa chỉ quán"]);
      const place = within(templates).getByRole("button", { name: /Thẻ địa chỉ quán/ });
      expect(place).toBeDisabled();
      expect(place).toHaveTextContent("Chưa có địa chỉ quán.");
      expect(place).not.toHaveTextContent("Thiếu ở nguồn");
      expect(screen.getByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" })).toBeEnabled();
      expect(animApi.createAnimatedScene).not.toHaveBeenCalled();
    });

    it("tạo kèm mã ý tưởng; clip xong và có cảnh thì kiểm kho lại và làm mới bảng", async () => {
      vi.mocked(api.resolveCoverage).mockResolvedValue(resolved);
      vi.mocked(animApi.createAnimatedScene).mockResolvedValue(queued("queued"));
      vi.mocked(animApi.getAnimatedJob).mockResolvedValue(queued("succeeded", { source_id: SOURCE_ID }));
      vi.mocked(animApi.getAnimatedSource).mockResolvedValueOnce(clip("analyzing")).mockResolvedValue(clip("indexed"));
      vi.mocked(api.recheckCoverage).mockResolvedValue(coverageState(missingCoverage({ ok: true, missing: [], offers: [] })));
      await renderBoard();
      fireEvent.click(screen.getByRole("button", { name: /Dùng cảnh hoạt hoạ/ }));
      await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
      const loads = vi.mocked(api.getCoverage).mock.calls.length;
      fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" }));
      await waitFor(() => expect(animApi.createAnimatedScene).toHaveBeenCalledWith({ template: "intro_card", seconds: 3, concept_id: "c1", shot_index: 2 }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000);
      });
      await waitFor(() => expect(api.recheckCoverage).toHaveBeenCalledWith("c1"));
      await waitFor(() => expect(vi.mocked(api.getCoverage).mock.calls.length).toBeGreaterThan(loads));
    });

    it("chọn cảnh thiếu thứ hai trong ô 'Làm cho cảnh': clip được gắn thẳng vào cảnh đó (shot_index)", async () => {
      vi.mocked(api.resolveCoverage).mockResolvedValue(resolved);
      vi.mocked(animApi.createAnimatedScene).mockResolvedValue(queued("queued"));
      await renderBoard();
      fireEvent.click(screen.getByRole("button", { name: /Dùng cảnh hoạt hoạ/ }));
      await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
      const pick = screen.getByLabelText("Làm cho cảnh") as HTMLSelectElement;
      expect(within(pick).getAllByRole("option").map((o) => o.textContent)).toEqual([
        "Cảnh 3 · cận cảnh tay cuốn chả lá lốt",
        "Cảnh 5 · khách cắn miếng chả đầu tiên",
      ]);
      fireEvent.change(pick, { target: { value: "4" } });
      fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" }));
      await waitFor(() => expect(animApi.createAnimatedScene).toHaveBeenCalledWith({ template: "intro_card", seconds: 3, concept_id: "c1", shot_index: 4 }));
    });

    it("mẫu cần món: phải chọn món của máy chủ trước; gửi kèm món", async () => {
      vi.mocked(api.resolveCoverage).mockResolvedValue(resolved);
      vi.mocked(animApi.createAnimatedScene).mockRejectedValue(err(409, "Thiếu ở nguồn: món chưa có giá.", "animated_unavailable"));
      await renderBoard();
      fireEvent.click(screen.getByRole("button", { name: /Dùng cảnh hoạt hoạ/ }));
      const templates = await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
      fireEvent.click(within(templates).getByRole("button", { name: /Thẻ giá/ }));
      expect(screen.getByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" })).toBeDisabled();
      fireEvent.change(screen.getByLabelText("Món của cảnh"), { target: { value: "Gỏi cuốn tôm thịt" } });
      fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" }));
      await waitFor(() =>
        expect(animApi.createAnimatedScene).toHaveBeenCalledWith({ template: "price_card", seconds: 3, dish: "Gỏi cuốn tôm thịt", concept_id: "c1", shot_index: 2 })
      );
      expect(await screen.findByRole("alert")).toHaveTextContent("Thiếu ở nguồn: món chưa có giá.");
    });

    it("máy chủ báo cờ tắt: khối khoá với câu 'Chưa bật cảnh hoạt hoạ', không có nút tạo", async () => {
      vi.mocked(api.resolveCoverage).mockResolvedValue(resolved);
      vi.mocked(animApi.getAnimatedOptions).mockResolvedValue({ ...ANIMATED_OPTIONS, enabled: false } as animApi.AnimatedOptions);
      await renderBoard();
      fireEvent.click(screen.getByRole("button", { name: /Dùng cảnh hoạt hoạ/ }));
      expect(await screen.findByText("Cảnh hoạt hoạ đang tắt trên máy này. Bạn vẫn có thể chọn cảnh từ Kho clip.")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" })).not.toBeInTheDocument();
    });

    it("lựa chọn hoạt hoạ đã ghi từ trước: khối tạo cảnh hiện sẵn; chữ không có từ cấm", async () => {
      vi.mocked(api.getCoverage).mockResolvedValue(
        coverageState(missingCoverage({ choice: { action: "animated", shots: [2, 4], cost_confirmed: false } }))
      );
      const { container } = await renderBoard();
      expect(await screen.findByRole("group", { name: "Mẫu hoạt hoạ" })).toBeInTheDocument();
      expectNoBannedWords(container);
      expectNoTechnicalCode(container);
    });
  });

  it("Dùng cảnh hoạt hoạ: nói thật là chưa tạo clip nào, không giả vờ đã có cảnh", async () => {
    vi.mocked(api.resolveCoverage).mockResolvedValue({
      action: "animated",
      message: "Đã ghi nhận: dùng cảnh hoạt hoạ cho 2 cảnh thiếu. Mỗi cảnh sẽ thành clip nguồn mới gắn nhãn hoạt hoạ rồi kiểm kho lại; chưa tạo clip nào ở bước này.",
      shots: [],
      waiting: true,
    } as unknown as api.CoverageResolutionOut);
    await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: /Dùng cảnh hoạt hoạ/ }));
    expect(await screen.findByText(/chưa tạo clip nào ở bước này/)).toBeInTheDocument();
    expect(api.resolveCoverage).toHaveBeenCalledWith("c1", "animated", false);
    expect(okButton()).toBeDisabled();
  });

  it("AI Flow: bấm thì phải xác nhận tốn lượt (2 cảnh = 2 lượt); Thôi thì không gọi gì; Đồng ý mới gọi với confirm_cost", async () => {
    vi.mocked(api.resolveCoverage).mockResolvedValue({ action: "flow", message: "Đã ghi nhận.", shots: [], waiting: true } as unknown as api.CoverageResolutionOut);
    await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: /Tạo bằng AI Flow/ }));
    const confirm = screen.getByRole("group", { name: "Xác nhận tốn lượt" });
    expect(confirm).toHaveTextContent("2 cảnh là 2 lượt");
    expect(api.resolveCoverage).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole("button", { name: "Thôi" }));
    expect(api.resolveCoverage).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Tạo bằng AI Flow/ }));
    fireEvent.click(screen.getByRole("button", { name: "Đồng ý, dùng 2 lượt" }));
    await waitFor(() => expect(api.resolveCoverage).toHaveBeenCalledWith("c1", "flow", true));
  });

  it("Sửa ý tưởng: ghi lựa chọn, điền gợi ý của máy chủ vào ô góp ý cả ý tưởng và đưa con trỏ vào đó", async () => {
    vi.mocked(api.resolveCoverage).mockResolvedValue({
      action: "edit_idea",
      message: "Sửa ý tưởng: bỏ hoặc đổi 2 cảnh còn thiếu.",
      shots: [],
      waiting: false,
      idea_hint: "Bỏ hoặc đổi cảnh cận cảnh tay cuốn chả lá lốt; khách cắn miếng chả đầu tiên",
    } as unknown as api.CoverageResolutionOut);
    await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: /Sửa ý tưởng/ }));
    const input = screen.getByLabelText("Góp ý cả ý tưởng");
    await waitFor(() => expect(input).toHaveValue("Bỏ hoặc đổi cảnh cận cảnh tay cuốn chả lá lốt; khách cắn miếng chả đầu tiên"));
    expect(input).toHaveFocus();
    expect(api.resolveCoverage).toHaveBeenCalledWith("c1", "edit_idea", false);
  });

  it("Gửi AI chỉnh ý tưởng khi chưa có bảng: gọi sửa ý tưởng với góp ý (cùng ý tưởng, không tạo ý mới), không gọi lập ý mới hay route của bảng", async () => {
    vi.mocked(api.reviseIdea).mockResolvedValue(job("job-n"));
    const { onJob } = await renderBoard();
    const send = screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Góp ý cả ý tưởng"), { target: { value: "  Bỏ cảnh khách cắn chả  " } });
    expect(send).toBeEnabled();
    fireEvent.click(send);
    await waitFor(() => expect(onJob).toHaveBeenCalledWith(job("job-n"), "reviseIdea"));
    expect(api.reviseIdea).toHaveBeenCalledTimes(1);
    expect(api.reviseIdea).toHaveBeenCalledWith("c1", "Bỏ cảnh khách cắn chả");
    expect(api.generateConcepts).not.toHaveBeenCalled();
    expect(api.putStoryboardReview).not.toHaveBeenCalled();
    expect(api.reviseStoryboard).not.toHaveBeenCalled();
  });

  it("Gửi AI chỉnh ý tưởng khi chưa có bảng: nói rõ AI sửa chính ý tưởng này; bấm đúp chỉ gửi một lần", async () => {
    let finish: (value: api.JobOut) => void = () => undefined;
    vi.mocked(api.reviseIdea).mockReturnValue(new Promise((done) => (finish = done)));
    const { onJob } = await renderBoard();
    expect(screen.queryByText(/chỉnh chính ý tưởng này/)).toBeNull();
    fireEvent.change(screen.getByLabelText("Góp ý cả ý tưởng"), { target: { value: "Bỏ cảnh khách cắn chả" } });
    expect(screen.getByText(/chỉnh chính ý tưởng này/)).toBeInTheDocument();
    const send = screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" });
    fireEvent.click(send);
    fireEvent.click(send);
    expect(api.reviseIdea).toHaveBeenCalledTimes(1);
    finish(job("job-n"));
    await waitFor(() => expect(onJob).toHaveBeenCalledTimes(1));
  });

  it("Sửa ý tưởng khi AI đang bận (409): hiện câu của máy chủ, không chuyển màn", async () => {
    vi.mocked(api.reviseIdea).mockRejectedValue(err(409, "AI đang làm việc với ý tưởng này: chờ xong rồi hãy tiếp tục.", "storyboard_busy"));
    const { onJob } = await renderBoard();
    fireEvent.change(screen.getByLabelText("Góp ý cả ý tưởng"), { target: { value: "đổi nhịp" } });
    fireEvent.click(screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("AI đang làm việc với ý tưởng này");
    expect(onJob).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" })).toBeEnabled();
  });

  it("Sửa ý tưởng nhưng ý đã có bảng (409 storyboard_exists): đọc lại để hiện bảng", async () => {
    vi.mocked(api.reviseIdea).mockRejectedValue(err(409, "Ý tưởng này đã có bảng phân cảnh: hãy chỉnh trên bảng.", "storyboard_exists"));
    await renderBoard();
    expect(api.getStoryboard).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText("Góp ý cả ý tưởng"), { target: { value: "đổi nhịp" } });
    fireEvent.click(screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("đã có bảng phân cảnh");
    await waitFor(() => expect(api.getStoryboard).toHaveBeenCalledTimes(2));
  });

  it("Kiểm kho lại: gọi kiểm lại rồi đọc lại; còn thiếu thì nói còn thiếu; đủ cảnh thì khối chuyển xanh và có nút Lập bảng phân cảnh", async () => {
    vi.mocked(api.recheckCoverage).mockResolvedValue(coverageState(missingCoverage()));
    await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: "Kiểm kho lại" }));
    expect(await screen.findByText("Vẫn còn thiếu 2 cảnh.")).toBeInTheDocument();
    expect(api.recheckCoverage).toHaveBeenCalledWith("c1");
    expect(api.getCoverage).toHaveBeenCalledTimes(2);

    vi.mocked(api.recheckCoverage).mockResolvedValue(coverageState(missingCoverage({ ok: true, missing: [], offers: [] })));
    vi.mocked(api.getCoverage).mockResolvedValue(coverageState(missingCoverage({ ok: true, missing: [], offers: [] })));
    fireEvent.click(screen.getByRole("button", { name: "Kiểm kho lại" }));
    expect(await screen.findByText(/Đủ cảnh, kho có đủ/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lập bảng phân cảnh" })).toBeInTheDocument();
    expect(okButton()).toBeDisabled();
  });

  it("Lập bảng phân cảnh (kho đã đủ nhưng chưa có bảng): xếp việc và báo cho màn Tạo video theo dõi", async () => {
    vi.mocked(api.getCoverage).mockResolvedValue(coverageState(missingCoverage({ ok: true, missing: [], offers: [] })));
    vi.mocked(api.createStoryboard).mockResolvedValue(job("job-b"));
    const { onJob } = await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: "Lập bảng phân cảnh" }));
    await waitFor(() => expect(onJob).toHaveBeenCalledWith(job("job-b"), "board"));
  });

  it("lỗi khi ghi lựa chọn hoặc kiểm kho lại: câu tiếng Việt, không lộ mã lỗi", async () => {
    vi.mocked(api.resolveCoverage).mockRejectedValue(new Error("coverage_unknown"));
    vi.mocked(api.recheckCoverage).mockRejectedValue(err(409, "Ý tưởng này không có danh sách cảnh để kiểm kho.", "coverage_no_shots"));
    const { container } = await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: /Bổ sung clip/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa ghi nhận được lựa chọn này. Thử lại sau ít phút.");
    fireEvent.click(screen.getByRole("button", { name: "Kiểm kho lại" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Ý tưởng này không có danh sách cảnh để kiểm kho."));
    expectNoTechnicalCode(container);
  });

  it("lựa chọn đã ghi từ trước được nhắc lại, kèm ghi chú chưa có clip nào được tạo", async () => {
    vi.mocked(api.getCoverage).mockResolvedValue(
      coverageState(missingCoverage({ choice: { action: "animated", shots: [2, 4], cost_confirmed: false } }))
    );
    await renderBoard();
    expect(screen.getByText(/Bạn đã chọn “Dùng cảnh hoạt hoạ” cho cảnh 3, cảnh 5/)).toBeInTheDocument();
    expect(screen.getByText(/Chưa có clip nào được tạo/)).toBeInTheDocument();
  });

  it("món chủ gõ chưa có trong thực đơn đã xác minh: hỏi lại chủ, dẫn tới Menu món; không khoá nút vì món này", async () => {
    vi.mocked(api.getCoverage).mockResolvedValue(coverageState(missingCoverage({ unverified_dishes: ["Cá kho tộ"] })));
    await renderBoard();
    const question = screen.getByRole("group", { name: "Món cần xác nhận" });
    expect(question).toHaveTextContent("Món “Cá kho tộ” chưa có trong thực đơn đã xác minh");
    expect(question).toHaveTextContent("Đây có phải món mới của quán không?");
    expect(within(question).getByRole("link", { name: "Mở Cài đặt · Menu món" })).toHaveAttribute("href", "/settings#menu");
  });

  it("không chữ cấm, không mã kỹ thuật (mở sẵn xác nhận tốn lượt và cảnh gần giống)", async () => {
    vi.mocked(api.getCoverage).mockResolvedValue(coverageState(missingCoverage({ unverified_dishes: ["Cá kho tộ"] })));
    const { container } = await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: /Tạo bằng AI Flow/ }));
    fireEvent.click(screen.getAllByRole("button", { name: "Xem 1 cảnh gần giống" })[0]);
    fireEvent.click(screen.getByRole("button", { name: "Giải thích phần duyệt cảnh" }));
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });
});

describe("StoryboardView: ý tưởng chưa có bảng và chưa kiểm kho", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    noBoard();
    vi.mocked(api.getCoverage).mockRejectedValue(err(404, "Không tìm thấy kết quả kiểm kho."));
  });

  it("nói rõ chưa có bảng phân cảnh và cho lập bảng", async () => {
    vi.mocked(api.createStoryboard).mockResolvedValue(job("job-b"));
    const onJob = vi.fn();
    render(<StoryboardView conceptId="c1" concept={concept} onJob={onJob} />);
    expect(await screen.findByText("Ý tưởng này chưa có bảng phân cảnh")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Lập bảng phân cảnh" }));
    await waitFor(() => expect(onJob).toHaveBeenCalledWith(job("job-b"), "board"));
  });

  it("lập bảng bị từ chối: hiện câu của máy chủ", async () => {
    vi.mocked(api.createStoryboard).mockRejectedValue(err(409, "Ý tưởng đang ở trạng thái shortlisted: chỉ lập bảng phân cảnh được cho ý tưởng mới đề xuất.", "concept_not_proposed"));
    render(<StoryboardView conceptId="c1" concept={concept} onJob={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Lập bảng phân cảnh" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});

describe("StoryboardView: cảnh thiếu của bảng phân cảnh làm được thẻ hoạt hoạ ngay trên hàng (K4-animcover)", () => {
  const SOURCE_ID = "00000000-0000-4000-8000-000000000c01";
  const queued = (status: string, result: Record<string, unknown> | null = null) =>
    ({ id: "00000000-0000-4000-8000-000000000c02", kind: "source_import", status, attempt: 1, max_attempts: 3, created_at: "2026-12-10T03:00:00Z", result }) as api.JobOut;
  const clip = (status: string) =>
    ({ id: SOURCE_ID, import_status: status, scene_count: 1, scenes: [{ id: "scene-a", blocked: false, start_ms: 0, end_ms: 3000, keyframe_urls: [] }] }) as unknown as api.SourceDetail;
  const withPending = () =>
    board({
      shots: [...SHOTS.slice(0, 3), shot(3, { source: "pending", scene_id: null, keyframe_url: null, content: "Thẻ địa chỉ quán" })],
      approve_blocked: "Kho clip còn thiếu 1 cảnh của bảng này: cần quay hoặc nhập thêm clip rồi mới duyệt được.",
    });

  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(api.getStoryboard).mockResolvedValue(withPending());
    vi.mocked(animApi.getAnimatedOptions).mockResolvedValue(ANIMATED_OPTIONS);
    vi.mocked(transitionApi.getFormatTransitions).mockResolvedValue(optionsFixture({ max_strong: 2 }));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("chỉ cảnh thiếu của bảng có nút Dùng cảnh hoạt hoạ; cảnh đã có trong kho thì không", async () => {
    await renderBoard();
    expect(within(row(3)).getByRole("button", { name: "Dùng cảnh hoạt hoạ" })).toBeInTheDocument();
    expect(within(row(0)).queryByRole("button", { name: "Dùng cảnh hoạt hoạ" })).toBeNull();
    expect(animApi.getAnimatedOptions).not.toHaveBeenCalled();
  });

  it("bấm nút trên cảnh thiếu, tạo thẻ: gửi board_shot_index của chính cảnh đó, xong thì kiểm lại và đọc lại bảng", async () => {
    vi.mocked(animApi.createAnimatedScene).mockResolvedValue(queued("queued"));
    vi.mocked(animApi.getAnimatedJob).mockResolvedValue(queued("succeeded", { source_id: SOURCE_ID }));
    vi.mocked(animApi.getAnimatedSource).mockResolvedValue(clip("indexed"));
    vi.mocked(api.recheckCoverage).mockResolvedValue({ concept_id: "c1", status: "shortlisted", has_storyboard: true, coverage: { ok: true, covered: [], missing: [], unverified_dishes: [], offers: [] } } as unknown as api.CoverageStateOut);
    await renderBoard();
    fireEvent.click(within(row(3)).getByRole("button", { name: "Dùng cảnh hoạt hoạ" }));
    await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
    expect(screen.queryByLabelText("Làm cho cảnh")).toBeNull(); // cảnh đã rõ: không bắt chọn
    const loads = vi.mocked(api.getStoryboard).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" }));
    await waitFor(() => expect(animApi.createAnimatedScene).toHaveBeenCalledWith({ template: "intro_card", seconds: 3, concept_id: "c1", board_shot_index: 3 }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    await waitFor(() => expect(api.recheckCoverage).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(vi.mocked(api.getStoryboard).mock.calls.length).toBeGreaterThan(loads));
  });

  it("kiểm kho của ý báo đủ nhưng bảng còn cảnh pending: KHÔNG hiện xanh 'Đủ cảnh', hiện 'Còn 1 cảnh chưa có clip' kèm cách bổ sung", async () => {
    const onCoverage = vi.fn();
    const { container } = await renderBoard({ onCoverage });
    expect(screen.queryByText(/Đủ cảnh, kho có đủ/)).toBeNull();
    expect(screen.getByRole("heading", { name: "Còn 1 cảnh chưa có clip" })).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Các cảnh còn thiếu" });
    expect(list).toHaveTextContent("Cảnh 4 · Thẻ địa chỉ quán");
    const group = screen.getByRole("group", { name: "Cách bổ sung cảnh thiếu" });
    expect(within(group).getByRole("link", { name: "Mở Kho clip để tải clip lên" })).toHaveAttribute("href", "/sources");
    expect(within(group).getByText(/bấm nút cùng tên ở từng cảnh thiếu/)).toBeInTheDocument();
    expect(within(group).getByRole("button", { name: /Sửa ý tưởng/ })).toBeInTheDocument();
    expect(screen.getByText("Còn 1 cảnh chưa có clip").closest("section")).toHaveClass("border-ed-warn/50");
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
    await waitFor(() => expect(onCoverage).toHaveBeenCalledWith("c1", false, 1)); // danh sách ý tưởng cũng không ghi "Đủ cảnh"
  });

  it("ý không có kết quả kiểm kho (AI tự nghĩ) mà bảng có cảnh pending: vẫn cảnh báo, không xanh", async () => {
    const onCoverage = vi.fn();
    vi.mocked(api.getStoryboard).mockResolvedValue({ ...withPending(), coverage: null } as unknown as api.StoryboardOut);
    await renderBoard({ onCoverage });
    expect(screen.queryByText(/Đủ cảnh, kho có đủ/)).toBeNull();
    expect(screen.getByRole("heading", { name: "Còn 1 cảnh chưa có clip" })).toBeInTheDocument();
    await waitFor(() => expect(onCoverage).toHaveBeenCalledWith("c1", false, 1));
  });

  it("hết cảnh pending thì khối xanh trở lại", async () => {
    vi.mocked(api.getStoryboard).mockResolvedValue(board());
    await renderBoard();
    expect(screen.getByText(/Đủ cảnh, kho có đủ/)).toBeInTheDocument();
    expect(screen.queryByText(/chưa có clip/)).toBeNull();
  });

  it("ý do AI nghĩ ra không có danh sách cảnh để kiểm (409): bảng vẫn được đọc lại, không báo lỗi", async () => {
    vi.mocked(animApi.createAnimatedScene).mockResolvedValue(queued("queued"));
    vi.mocked(animApi.getAnimatedJob).mockResolvedValue(queued("succeeded", { source_id: SOURCE_ID }));
    vi.mocked(animApi.getAnimatedSource).mockResolvedValue(clip("indexed"));
    vi.mocked(api.recheckCoverage).mockRejectedValue(err(409, "Ý tưởng này không có danh sách cảnh để kiểm kho.", "coverage_no_shots"));
    await renderBoard();
    fireEvent.click(within(row(3)).getByRole("button", { name: "Dùng cảnh hoạt hoạ" }));
    await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
    const loads = vi.mocked(api.getStoryboard).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    await waitFor(() => expect(vi.mocked(api.getStoryboard).mock.calls.length).toBeGreaterThan(loads));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("StoryboardView: thiếu đúng 1 cảnh của ý tưởng thì tự chọn cảnh đó (K4-animcover)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    noBoard();
    const one = missingCoverage({ missing: [missingCoverage().missing[1]] });
    vi.mocked(api.getCoverage).mockResolvedValue(coverageState(one));
    vi.mocked(animApi.getAnimatedOptions).mockResolvedValue(ANIMATED_OPTIONS);
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("không hiện ô chọn cảnh; gửi shot_index của cảnh thiếu duy nhất", async () => {
    vi.mocked(api.resolveCoverage).mockResolvedValue({ action: "animated", message: "Đã ghi.", shots: [], waiting: true } as unknown as api.CoverageResolutionOut);
    vi.mocked(animApi.createAnimatedScene).mockResolvedValue({ id: "j", kind: "source_import", status: "queued", attempt: 0, max_attempts: 3, created_at: "2026-12-10T03:00:00Z" } as api.JobOut);
    await renderBoard();
    fireEvent.click(screen.getByRole("button", { name: /Dùng cảnh hoạt hoạ/ }));
    await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
    expect(screen.queryByLabelText("Làm cho cảnh")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh hoạt hoạ (miễn phí)" }));
    await waitFor(() => expect(animApi.createAnimatedScene).toHaveBeenCalledWith({ template: "intro_card", seconds: 3, concept_id: "c1", shot_index: 4 }));
  });
});
