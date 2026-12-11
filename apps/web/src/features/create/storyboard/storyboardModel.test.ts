import { describe, expect, it } from "vitest";
import type { StoryboardCoverageOut, StoryboardOut, StoryboardShotOut } from "@/lib/api";
import {
  EMPTY_REVIEW,
  approveGate,
  buildRows,
  effectText,
  fontPackName,
  missingCount,
  reasonSentence,
  reviewBody,
  reviewCounts,
  reviewFromServer,
  sameReview,
  secondsLabel,
  strongTransitions,
  threejsLabel,
  withNote,
  withVerdict,
  ideaFromSummary,
} from "./storyboardModel";

const shot = (index: number, over: Partial<StoryboardShotOut> = {}): StoryboardShotOut => ({
  index,
  role: "food",
  source: "library",
  scene_id: `s${index}`,
  keyframe_url: `/api/media/keyframe-${index + 1}`,
  content: `Cảnh số ${index + 1}`,
  on_screen_text: null,
  look: null,
  effect: null,
  transition: "cut",
  duration_ms: 2000,
  suggestions: [],
  warnings: [],
  ...over,
});
const board = (shots: StoryboardShotOut[], over: Partial<StoryboardOut> = {}): StoryboardOut =>
  ({
    concept_id: "c1",
    status: "shortlisted",
    pillar: "food_craving",
    format: "story",
    concept_summary: "Tiêu đề\nHook: Chữ mở đầu",
    summary: "Tóm tắt",
    shots,
    duration_ms: shots.reduce((sum, item) => sum + item.duration_ms, 0),
    approved: false,
    approve_blocked: null,
    ...over,
  }) as StoryboardOut;
const cov = (over: Partial<StoryboardCoverageOut>): StoryboardCoverageOut =>
  ({ ok: true, covered: [], missing: [], unverified_dishes: [], offers: [], ...over }) as StoryboardCoverageOut;

describe("bản duyệt: Hợp / Đổi / góp ý", () => {
  it("bấm Hợp rồi bấm lại thì bỏ dấu; Đổi thay cho Hợp", () => {
    let s = withVerdict(EMPTY_REVIEW, 1, "hop");
    expect(s.verdicts).toEqual({ 1: "hop" });
    s = withVerdict(s, 1, "doi");
    expect(s.verdicts).toEqual({ 1: "doi" });
    s = withVerdict(s, 1, "doi");
    expect(s.verdicts).toEqual({});
  });

  it("gõ góp ý vào cảnh chưa đánh dấu thì cảnh đó thành Đổi; cảnh đã Hợp giữ Hợp; xoá góp ý không bỏ dấu", () => {
    let s = withNote(EMPTY_REVIEW, 0, "Rau hơi tối");
    expect(s.verdicts[0]).toBe("doi");
    s = withVerdict(EMPTY_REVIEW, 2, "hop");
    s = withNote(s, 2, "Giữ nhé");
    expect(s.verdicts[2]).toBe("hop");
    s = withNote(s, 2, "");
    expect(s.verdicts[2]).toBe("hop");
    expect(withNote(EMPTY_REVIEW, 3, "   ").verdicts).toEqual({});
  });

  it("đếm hợp, cần đổi, chưa xem theo số cảnh; dấu ở cảnh ngoài bảng không tính", () => {
    const s = { verdicts: { 0: "hop", 1: "doi", 9: "hop" } as const, notes: {}, whole: "" };
    expect(reviewCounts(s, 4)).toEqual({ keep: 1, change: 1, left: 2 });
  });

  it("thân PUT: cảnh theo thứ tự, mã lý do rỗng, ghi chú cắt khoảng trắng, bỏ ghi chú rỗng, góp ý chung", () => {
    const s = { verdicts: { 2: "doi", 0: "hop" } as const, notes: { 2: "  tối quá  ", 0: "  " }, whole: "  thêm cảnh lửa  " };
    expect(reviewBody(s, 3)).toEqual({
      shots: [
        { index: 0, verdict: "hop", reason_codes: [] },
        { index: 2, verdict: "doi", reason_codes: [], note: "tối quá" },
      ],
      note: "thêm cảnh lửa",
    });
    expect(reviewBody(EMPTY_REVIEW, 3)).toEqual({ shots: [] });
  });

  it("đọc bản duyệt đã lưu ở máy chủ và so sánh hai bản", () => {
    const stored = reviewFromServer({
      review: { shots: [{ index: 1, verdict: "doi", reason_codes: [], note: "đổi cảnh" }], note: "chung" },
    } as never);
    expect(stored).toEqual({ verdicts: { 1: "doi" }, notes: { 1: "đổi cảnh" }, whole: "chung" });
    expect(sameReview(stored, { ...stored, whole: "  chung " }, 3)).toBe(true);
    expect(sameReview(stored, withVerdict(stored, 1, "doi"), 3)).toBe(false);
    expect(reviewFromServer(null)).toEqual(EMPTY_REVIEW);
  });
});

describe("hàng của bảng", () => {
  it("cảnh có trong kho: ảnh, nội dung, chữ, hiệu ứng thường, chuyển cảnh, giây (dấu phẩy)", () => {
    const rows = buildRows(
      board([
        shot(0, { on_screen_text: "Mỗi chiếc chả", effect: "push_in", look: "warm_bloom", transition: "whip", duration_ms: 2400 }),
        shot(1, { transition: null, duration_ms: 2000 }),
        shot(2, { transition: "dissolve" }),
      ]),
      null
    );
    expect(rows[0]).toMatchObject({
      number: 1,
      kind: "shot",
      imageUrl: "/api/media/keyframe-1",
      what: "Cảnh số 1",
      text: "Mỗi chiếc chả",
      effect: "Đẩy vào · Toả sáng ấm",
      transition: "Vụt ngang nhoè",
      seconds: "2,4 giây",
      reviewable: true,
    });
    expect(rows[1]).toMatchObject({ text: null, effect: "Không có", transition: "Theo mặc định", seconds: "2,0 giây" });
    expect(rows[2].transition).toBe("Hết video");
  });

  it("cột Hiệu ứng không lẫn 3D hay Flow: chúng là chip gợi ý riêng, mặc định chưa dùng", () => {
    const rows = buildRows(
      board([
        shot(0, {
          effect: "speed_ramp",
          suggestions: [
            { kind: "threejs", value: "sparks2", reason: "Lửa to", used: false },
            { kind: "flow", value: "Cận cảnh tay cuốn chả", reason: "Kho thiếu", used: false },
          ],
        }),
        shot(1),
      ]),
      null
    );
    expect(rows[0].effect).toBe("Tua nhanh rồi hãm chậm");
    expect(rows[0].effect).not.toMatch(/3D|Tia lửa|Flow/);
    expect(rows[0].suggestions.map((item) => item.label)).toEqual([
      "Gợi ý 3D: Tia lửa theo nhịp đảo",
      "Gợi ý cảnh AI: Cận cảnh tay cuốn chả",
    ]);
    expect(rows[0].suggestions.map((item) => item.kind)).toEqual(["threejs", "flow"]);
  });

  it("chip gợi ý mang chỉ số cảnh, chỉ số gợi ý (để gọi máy chủ) và trạng thái đã dùng của máy chủ", () => {
    const rows = buildRows(
      board([
        shot(0),
        shot(4, {
          suggestions: [
            { kind: "threejs", value: "sparks2", reason: "Lửa to", used: false },
            { kind: "flow", value: "Cận cảnh tay cuốn chả", reason: "Kho thiếu", used: true },
          ],
        }),
      ]),
      null
    );
    expect(rows[1].suggestions.map((item) => [item.shotIndex, item.position, item.used])).toEqual([
      [4, 0, false],
      [4, 1, true],
    ]);
  });

  it("mã 3D lạ hoặc mã hiệu ứng lạ không lộ ra: nhãn chung", () => {
    expect(threejsLabel("mystery_code")).toBe("Hiệu ứng 3D");
    expect(effectText({ effect: "mystery_motion", look: null })).toBe("Không có");
  });

  it("cảnh 'pending' của bảng là hàng thiếu, không có ảnh, không có nút Hợp/Đổi; ảnh gần giống lấy theo chỉ số cảnh", () => {
    const rows = buildRows(
      board([shot(0), shot(1, { source: "pending", scene_id: null, keyframe_url: null, content: "Cận cảnh tay cuốn chả" })]),
      cov({
        ok: false,
        missing: [
          { shot_index: 1, description: "Cận cảnh tay cuốn chả", shot_query: "q", reason: "low_relevance", best_score: 0.3, best_scene_id: "x", best_keyframe_url: "/api/media/keyframe-5" },
        ],
      })
    );
    expect(rows[1]).toMatchObject({ kind: "missing", imageUrl: null, reviewable: false });
    expect(rows[1].near).toEqual({ imageUrl: "/api/media/keyframe-5", sentence: "Có cảnh gần giống nhưng chưa đủ khớp với cảnh cần." });
  });

  it("chưa có bảng (kho thiếu): hàng chỉ từ kết quả kiểm kho, đủ thứ tự, không bịa chữ hay ảnh", () => {
    const rows = buildRows(
      null,
      cov({
        ok: false,
        covered: [
          { shot_index: 0, description: "Phòng ăn", shot_query: "a", scene_id: "s", score: 0.9, status: "covered" },
          { shot_index: 2, description: "Mẹt món", shot_query: "b", scene_id: "t", score: 0.8, status: "covered" },
        ],
        missing: [{ shot_index: 1, description: "Cận cảnh tay cuốn chả", shot_query: "c", reason: "no_match", best_score: null }],
      })
    );
    expect(rows.map((row) => [row.number, row.kind, row.what])).toEqual([
      [1, "covered", "Phòng ăn"],
      [2, "missing", "Cận cảnh tay cuốn chả"],
      [3, "covered", "Mẹt món"],
    ]);
    for (const row of rows) {
      expect(row.imageUrl).toBeNull();
      expect(row.text).toBeNull();
      expect(row.reviewable).toBe(false);
    }
    expect(rows[1].near).toBeNull();
  });

  it("không có bảng và không có kiểm kho thì không có hàng nào", () => {
    expect(buildRows(null, null)).toEqual([]);
  });

  it("số giây, số chuyển cảnh mạnh (không tính cảnh cuối) và bộ chữ", () => {
    expect(secondsLabel(14000)).toBe("14,0 giây");
    const b = board(
      [shot(0, { transition: "whip" }), shot(1, { transition: "cut" }), shot(2, { transition: "spin" }), shot(3, { transition: "cube_flip" })],
      { visual_plan: { font_pack: "vi_an" } as never }
    );
    const rules = { softTransitions: ["cut", "match_cut", "dissolve", "fade_black", "blur"], maxStrong: 2 };
    expect(strongTransitions(b, rules)).toEqual({ count: 2, max: 2 });
    // Luật lấy từ máy chủ: nhẹ nhiều hơn thì đếm ít đi; chưa có luật thì không đếm.
    expect(strongTransitions(b, { ...rules, softTransitions: [...rules.softTransitions, "whip"], maxStrong: 3 })).toEqual({ count: 1, max: 3 });
    expect(strongTransitions(b, null)).toBeNull();
    expect(fontPackName(b)).toBe("Vị An");
    expect(fontPackName(board([shot(0)], { visual_plan: { font_pack: "zz" } as never }))).toBeNull();
    expect(fontPackName(null)).toBeNull();
  });

  it("câu lý do cảnh thiếu: không bao giờ là mã hay điểm số", () => {
    for (const code of ["no_match", "low_relevance", "excluded", "reported", "too_short", "dish_unverified", "scene_taken", "lạ_hoắc", null]) {
      const text = reasonSentence(code as string | null);
      expect(text).toMatch(/[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i);
      expect(text).not.toMatch(/[a-z]+_[a-z]+/);
    }
  });
});

describe("nút OK, chuyển sang biên tập", () => {
  const ok = board([shot(0), shot(1)]);
  const input = { board: ok, coverage: cov({ ok: true }), review: EMPTY_REVIEW, dirty: false, busy: false };

  it("đủ cảnh, không cảnh nào Đổi: mở", () => {
    expect(approveGate(input)).toEqual({ enabled: true, label: "OK, chuyển sang biên tập", reason: null });
  });

  it("chưa có bảng mà kho thiếu: khoá, đổi chữ, nói số cảnh thiếu", () => {
    const gate = approveGate({
      ...input,
      board: null,
      coverage: cov({ ok: false, missing: [1, 2].map((n) => ({ shot_index: n, description: "x", shot_query: "q", reason: "no_match" })) }),
    });
    expect(gate.enabled).toBe(false);
    expect(gate.label).toBe("Chưa thể chuyển sang biên tập");
    expect(gate.reason).toMatch(/thiếu 2 cảnh/);
  });

  it("có cảnh pending trong bảng: khoá dù kiểm kho trống", () => {
    const gate = approveGate({ ...input, board: board([shot(0), shot(1, { source: "pending", scene_id: null })]), coverage: null });
    expect(gate.enabled).toBe(false);
    expect(gate.reason).toMatch(/thiếu 1 cảnh/);
  });

  it("còn cảnh đánh dấu Đổi: khoá; đổi lại thành Hợp thì mở", () => {
    const review = withVerdict(EMPTY_REVIEW, 0, "doi");
    expect(approveGate({ ...input, review }).enabled).toBe(false);
    expect(approveGate({ ...input, review: withVerdict(review, 0, "hop") }).enabled).toBe(true);
  });

  it("máy chủ nói chưa duyệt được: khoá theo lý do đó, trừ khi bản duyệt trên máy đã đổi (máy chủ sẽ kiểm lại khi bấm)", () => {
    const blocked = { ...input, board: board([shot(0)], { approve_blocked: "Ý tưởng không còn ở bước duyệt." }) };
    expect(approveGate(blocked)).toMatchObject({ enabled: false, reason: "Ý tưởng không còn ở bước duyệt." });
    expect(approveGate({ ...blocked, dirty: true }).enabled).toBe(true);
  });

  it("AI đang làm: khoá", () => {
    expect(approveGate({ ...input, busy: true }).enabled).toBe(false);
  });

  it("đếm cảnh thiếu lấy số lớn hơn của bảng và kiểm kho", () => {
    expect(missingCount(null, null)).toBe(0);
    expect(missingCount(board([shot(0, { source: "pending", scene_id: null })]), cov({ ok: true }))).toBe(1);
    expect(missingCount(board([shot(0)]), cov({ ok: false, missing: [{ shot_index: 0, description: "x", shot_query: "q", reason: "no_match" }] }))).toBe(1);
  });
});

describe("ideaFromSummary: sửa ý khi chưa có bảng", () => {
  const summary = "Đôi tay cuốn chả\nHook: Mỗi chiếc chả đều cuốn bằng tay\nKể chuyện chả lá lốt (keep_source_audio=false).";

  it("ghép mô tả ý cũ (đã đổi chữ kỹ thuật) với góp ý của chủ", () => {
    const text = ideaFromSummary(summary, "  Bỏ cảnh khách cắn chả  ");
    expect(text).toBe("Đôi tay cuốn chả\n“Mỗi chiếc chả đều cuốn bằng tay”\nKể chuyện chả lá lốt.\n\nSửa lại: Bỏ cảnh khách cắn chả");
    expect(text).not.toMatch(/keep_source_audio/);
  });

  it("không vượt 1500 ký tự: góp ý giữ nguyên, mô tả cũ bị cắt", () => {
    const long = "Tiêu đề\n" + "chữ dài ".repeat(400);
    const text = ideaFromSummary(long, "Đổi cảnh mở đầu");
    expect(text.length).toBeLessThanOrEqual(1500);
    expect(text.endsWith("Sửa lại: Đổi cảnh mở đầu")).toBe(true);
  });
});

describe("cảnh đủ có lưu ý từ kiểm kho", () => {
  it("hiện cảnh báo của cảnh đủ khi chưa có bảng phân cảnh", () => {
    const rows = buildRows(
      null,
      cov({
        ok: true,
        covered: [
          {
            shot_index: 0,
            description: "Cảnh món ăn",
            shot_query: "món ăn",
            scene_id: "s0",
            score: 0.7,
            status: "covered_with_notice",
            notice: "AI lưu ý: cảnh có chữ in sẵn",
          },
        ],
      })
    );
    expect(rows[0].kind).toBe("covered");
    expect(rows[0].warnings).toEqual(["AI lưu ý: cảnh có chữ in sẵn"]);
  });
});
