import { describe, it, expect } from "vitest";
import {
  parseIdeaSummary,
  numberIdeas,
  scriptState,
  matchesQuery,
  countByFilter,
  arrangeIdeas,
  formatStamp,
  dayKey,
  groupByDay,
  isRendered,
  ideaSection,
  arrangeSections,
  type IdeaLike,
} from "./ideaCards";

function idea(
  id: string,
  createdAt: string,
  extra: Partial<IdeaLike> & { summary?: string } = {}
): IdeaLike {
  return {
    concept: {
      id,
      pillar: "food_craving",
      summary: extra.summary ?? `Tiêu đề ${id}\nHook: Câu hook ${id}\nTóm tắt ${id}`,
      status: "proposed",
      score: null,
      created_at: createdAt,
    },
    timeline: extra.timeline,
  };
}

const timeline = (id: string, extra: Record<string, unknown> = {}) =>
  ({
    id,
    concept_id: "x",
    script_id: `sc-${id}`,
    duration_ms: 30000,
    validation_status: "valid",
    needs_claim_review: false,
    created_at: "2026-10-28T10:00:00Z",
    ...extra,
  }) as NonNullable<IdeaLike["timeline"]>;

describe("parseIdeaSummary: tách tiêu đề / hook / tóm tắt", () => {
  it("dọn mã kỹ thuật trong tóm tắt (keep_source_audio, tên phần video)", () => {
    const parsed = parseIdeaSummary(
      "Tiêu đề\nHook: Câu móc\nKể bằng hình và chữ, tắt âm thanh gốc (keep_source_audio=false). Cultural_hook (0–3s): cảnh lối vào."
    );
    expect(parsed.body).toBe("Kể bằng hình và chữ, tắt âm thanh gốc. Chuyện văn hoá (0–3 giây): cảnh lối vào.");
  });

  it("dòng đầu là tiêu đề, dòng 'Hook:' là hook, phần còn lại là tóm tắt", () => {
    const parsed = parseIdeaSummary(
      "Chả cá lăng nướng than\nHook: Một miếng là nhớ mãi\nCá lăng tươi ướp nghệ, nướng trên than hoa.\nPhục vụ kèm bún."
    );
    expect(parsed.title).toBe("Chả cá lăng nướng than");
    expect(parsed.hook).toBe("Một miếng là nhớ mãi");
    expect(parsed.body).toBe("Cá lăng tươi ướp nghệ, nướng trên than hoa.\nPhục vụ kèm bún.");
  });

  it("nhận 'hook :' không phân biệt hoa thường, bỏ dòng trống thừa", () => {
    const parsed = parseIdeaSummary("\n  Tiêu đề  \n\nHOOK : Câu móc\n\nMô tả\n");
    expect(parsed.title).toBe("Tiêu đề");
    expect(parsed.hook).toBe("Câu móc");
    expect(parsed.body).toBe("Mô tả");
  });

  it("không có hook hoặc tóm tắt thì để rỗng, không bịa", () => {
    expect(parseIdeaSummary("Chỉ có tiêu đề")).toEqual({
      title: "Chỉ có tiêu đề",
      hook: null,
      body: "",
    });
    expect(parseIdeaSummary("Tiêu đề\nHook: Câu hook")).toEqual({
      title: "Tiêu đề",
      hook: "Câu hook",
      body: "",
    });
    expect(parseIdeaSummary("Tiêu đề\nMô tả không có hook").hook).toBeNull();
    expect(parseIdeaSummary("   ")).toEqual({ title: "", hook: null, body: "" });
  });
});

describe("numberIdeas: số thứ tự cố định theo thời gian tạo (cũ nhất = #1, mới nhất lớn nhất)", () => {
  it("đánh số theo created_at tăng dần, không phụ thuộc thứ tự mảng", () => {
    const items = [
      idea("c", "2026-10-30T10:00:00Z"),
      idea("a", "2026-10-28T10:00:00Z"),
      idea("b", "2026-10-29T10:00:00Z"),
    ];
    const numbers = numberIdeas(items.map((i) => i.concept));
    expect(numbers.get("a")).toBe(1);
    expect(numbers.get("b")).toBe(2);
    expect(numbers.get("c")).toBe(3);
  });

  it("cùng thời điểm thì phân định theo id để số không đổi giữa các lần tải", () => {
    const concepts = [
      idea("zz", "2026-10-28T10:00:00Z").concept,
      idea("aa", "2026-10-28T10:00:00Z").concept,
    ];
    const first = numberIdeas(concepts);
    const second = numberIdeas([...concepts].reverse());
    expect(first.get("aa")).toBe(1);
    expect(first.get("zz")).toBe(2);
    expect(second.get("aa")).toBe(1);
    expect(second.get("zz")).toBe(2);
  });
});

describe("chip trạng thái", () => {
  it("scriptState: có timeline = đã có; đang lập; chưa có", () => {
    expect(scriptState(idea("a", "2026-10-28T10:00:00Z", { timeline: timeline("t") }), false)).toBe(
      "scripted"
    );
    expect(scriptState(idea("a", "2026-10-28T10:00:00Z"), true)).toBe("scripting");
    const scripting = idea("a", "2026-10-28T10:00:00Z");
    scripting.concept.status = "scripting";
    expect(scriptState(scripting, false)).toBe("scripting");
    expect(scriptState(idea("a", "2026-10-28T10:00:00Z"), false)).toBe("none");
    // Đã có timeline thì thắng cờ "đang lập" cũ.
    expect(scriptState(idea("a", "2026-10-28T10:00:00Z", { timeline: timeline("t") }), true)).toBe(
      "scripted"
    );
  });
});

describe("lọc, đếm và sắp xếp", () => {
  const scripted = idea("s1", "2026-10-28T10:00:00Z", {
    summary: "Phở bò thố đá\nHook: Nóng hổi từng thìa\nNước dùng hầm 12 tiếng",
    timeline: timeline("t1", { title: "Kịch bản phở", hook: "Hơi nóng bốc lên" }),
  });
  const plain = idea("p1", "2026-10-29T10:00:00Z", {
    summary: "Chả cá lăng\nHook: Cá lăng nướng thơm lừng\nMón mới",
  });
  const scripted2 = idea("s2", "2026-10-27T10:00:00Z", {
    timeline: timeline("t2"),
  });
  const plain2 = idea("p2", "2026-10-30T10:00:00Z");
  const all = [plain2, scripted, plain, scripted2];

  it("countByFilter: tổng, đã có kịch bản, chưa có kịch bản", () => {
    expect(countByFilter(all)).toEqual({ all: 4, scripted: 2, unscripted: 2 });
  });

  it("countByFilter xếp ý tưởng đang lập kịch bản vào 'chưa có kịch bản'", () => {
    const scripting = idea("p3", "2026-10-31T10:00:00Z");
    scripting.concept.status = "scripting";
    expect(countByFilter([...all, scripting])).toEqual({ all: 5, scripted: 2, unscripted: 3 });
  });

  it("ý tưởng chỉ có kịch bản trong kho không được đếm là 'chưa có kịch bản' và không vào nhóm đó", () => {
    const inKho: IdeaLike = { ...idea("k1", "2026-10-26T10:00:00Z"), archivedTimeline: timeline("tk") };
    expect(countByFilter([...all, inKho])).toEqual({ all: 5, scripted: 2, unscripted: 2 });
    expect(arrangeIdeas([...all, inKho], "unscripted", "").map((i) => i.concept.id)).toEqual(["p2", "p1"]);
    expect(arrangeIdeas([...all, inKho], "all", "").map((i) => i.concept.id)).toContain("k1");
    expect(ideaSection(inKho)).toBe("other");
  });

  it("matchesQuery: tìm trong tiêu đề và hook, không phân biệt hoa thường và dấu", () => {
    expect(matchesQuery(scripted, "")).toBe(true);
    expect(matchesQuery(scripted, "PHỞ BÒ")).toBe(true);
    expect(matchesQuery(scripted, "pho bo")).toBe(true);
    expect(matchesQuery(scripted, "nóng hổi")).toBe(true);
    // hook và tiêu đề của chính kịch bản cũng tìm được
    expect(matchesQuery(scripted, "hơi nóng")).toBe(true);
    expect(matchesQuery(scripted, "kịch bản phở")).toBe(true);
    expect(matchesQuery(plain, "pho bo")).toBe(false);
    expect(matchesQuery(plain, "đá")).toBe(false);
    expect(matchesQuery(plain, "thơm lừng")).toBe(true);
  });

  it("arrangeIdeas: ngày mới nhất trước; trong một ngày, đã có kịch bản lên trước rồi mới nhất trước", () => {
    // Không phá thứ tự theo ngày: kịch bản cũ (s1, s2) không nhảy lên trên ý tưởng ngày mới hơn.
    const ordered = arrangeIdeas(all, "all", "").map((i) => i.concept.id);
    expect(ordered).toEqual(["p2", "p1", "s1", "s2"]);

    const sameDay = [
      idea("n1", "2026-11-05T01:00:00Z"),
      idea("n2", "2026-11-05T05:00:00Z"),
      idea("k1", "2026-11-05T02:00:00Z", { timeline: timeline("tk1") }),
    ];
    expect(arrangeIdeas(sameDay, "all", "").map((i) => i.concept.id)).toEqual(["k1", "n2", "n1"]);
  });

  it("arrangeIdeas: lọc theo nhóm và theo chữ tìm", () => {
    expect(arrangeIdeas(all, "scripted", "").map((i) => i.concept.id)).toEqual([
      "s1",
      "s2",
    ]);
    expect(arrangeIdeas(all, "unscripted", "").map((i) => i.concept.id)).toEqual([
      "p2",
      "p1",
    ]);
    expect(arrangeIdeas(all, "all", "cá lăng").map((i) => i.concept.id)).toEqual(["p1"]);
  });
});

describe("giờ Việt Nam: nhãn thời gian và gom nhóm theo ngày", () => {
  it("formatStamp: dd/mm hh:mm theo giờ Việt Nam (UTC+7) từ created_at UTC", () => {
    expect(formatStamp("2026-11-05T10:23:00Z")).toBe("05/11 17:23");
    // Sau 17:00 UTC đã sang ngày hôm sau ở Việt Nam.
    expect(formatStamp("2026-11-04T17:30:00Z")).toBe("05/11 00:30");
    expect(formatStamp("2026-12-31T20:05:00Z")).toBe("01/01 03:05");
  });

  it("dayKey: ranh giới nửa đêm theo giờ Việt Nam, không theo UTC", () => {
    expect(dayKey("2026-11-04T16:59:00Z")).toBe("2026-11-04"); // 23:59 ngày 04/11 VN
    expect(dayKey("2026-11-04T17:00:00Z")).toBe("2026-11-05"); // 00:00 ngày 05/11 VN
  });

  const now = new Date("2026-11-05T10:00:00Z"); // 17:00 ngày 05/11/2026 (Thứ Năm) ở Việt Nam

  it("groupByDay: nhãn Hôm nay / Hôm qua / thứ + ngày, kèm số thẻ, nhóm mới nhất trước", () => {
    const items = [
      idea("a", "2026-11-05T09:00:00Z"), // 16:00 05/11
      idea("b", "2026-11-04T17:30:00Z"), // 00:30 05/11 -> vẫn là hôm nay
      idea("c", "2026-11-04T16:59:00Z"), // 23:59 04/11 -> hôm qua
      idea("d", "2026-11-02T03:00:00Z"), // 10:00 02/11/2026 (Thứ Hai)
      idea("e", "2026-11-01T20:00:00Z"), // 03:00 02/11 -> cùng ngày d
    ];
    const groups = groupByDay(items, now);
    expect(groups.map((g) => g.heading)).toEqual([
      "Hôm nay · 05/11/2026 (2)",
      "Hôm qua · 04/11/2026 (1)",
      "Thứ Hai, 02/11/2026 (2)",
    ]);
    expect(groups[0].items.map((i) => i.concept.id)).toEqual(["a", "b"]);
    expect(groups[2].items.map((i) => i.concept.id)).toEqual(["d", "e"]);
  });

  it("groupByDay: giữ nguyên thứ tự của danh sách đã sắp xếp, không nhóm lại ngày đã có", () => {
    const items = arrangeIdeas(
      [
        idea("x", "2026-11-05T01:00:00Z"),
        idea("y", "2026-11-05T03:00:00Z", { timeline: timeline("ty") }),
        idea("z", "2026-11-03T03:00:00Z"),
      ],
      "all",
      ""
    );
    const groups = groupByDay(items, now);
    expect(groups.map((g) => g.items.map((i) => i.concept.id))).toEqual([["y", "x"], ["z"]]);
    expect(groups[1].heading).toBe("Thứ Ba, 03/11/2026 (1)");
  });

  it("groupByDay: danh sách rỗng không có nhóm; Chủ nhật có nhãn riêng", () => {
    expect(groupByDay([], now)).toEqual([]);
    const sunday = groupByDay([idea("s", "2026-11-01T05:00:00Z")], now);
    expect(sunday[0].heading).toBe("Chủ nhật, 01/11/2026 (1)");
  });
});

describe("phân nhóm theo thứ tự ưu tiên: Đã dựng > Được chọn > Khác > Chưa có kịch bản", () => {
  const now = new Date("2026-11-05T10:00:00Z");
  const rendered = idea("r1", "2026-10-20T10:00:00Z", {
    timeline: timeline("tr1", { render_id: "rd1", render_status: "awaiting_human_review", created_at: "2026-10-20T11:00:00Z" }),
  });
  const rendered2 = idea("r2", "2026-10-25T10:00:00Z", {
    timeline: timeline("tr2", { render_id: "rd2", render_status: "approved", created_at: "2026-10-25T11:00:00Z" }),
  });
  // Vừa được chọn vừa đã dựng: nằm ở "Đã dựng".
  const both = idea("b1", "2026-10-22T10:00:00Z", {
    timeline: timeline("tb1", { render_id: "rd3", render_status: "approved", featured: true, created_at: "2026-10-22T11:00:00Z" }),
  });
  const feat1 = idea("f1", "2026-10-26T10:00:00Z", {
    timeline: timeline("tf1", { featured: true, created_at: "2026-10-26T11:00:00Z" }),
  });
  const feat2 = idea("f2", "2026-10-27T10:00:00Z", {
    timeline: timeline("tf2", { featured: true, created_at: "2026-10-27T11:00:00Z" }),
  });
  const other1 = idea("o1", "2026-11-05T01:00:00Z", { timeline: timeline("to1", { featured: false }) });
  const other2 = idea("o2", "2026-11-04T01:00:00Z", { timeline: timeline("to2") });
  const none1 = idea("n1", "2026-11-05T02:00:00Z");
  const none2 = idea("n2", "2026-11-03T02:00:00Z");
  const all = [none2, other2, rendered, feat1, none1, both, other1, feat2, rendered2];

  it("isRendered: có render_id hoặc render_status; ideaSection chọn nhóm, Đã dựng thắng featured", () => {
    expect(isRendered(rendered.timeline)).toBe(true);
    expect(isRendered(timeline("t", { render_status: "queued" }))).toBe(true);
    expect(isRendered(timeline("t", { render_id: null, render_status: null }))).toBe(false);
    expect(isRendered(undefined)).toBe(false);
    expect(ideaSection(both)).toBe("rendered");
    expect(ideaSection(feat1)).toBe("featured");
    expect(ideaSection(other1)).toBe("other");
    expect(ideaSection(none1)).toBe("unscripted");
  });

  it("bốn nhóm theo đúng thứ tự, tiêu đề có số đếm, mỗi nhóm mới nhất trước", () => {
    const sections = arrangeSections(all, "all", "", now);
    expect(sections.map((s) => s.key)).toEqual(["rendered", "featured", "other", "unscripted"]);
    expect(sections.map((s) => s.title)).toEqual([
      "Đã dựng video (3)",
      "Kịch bản được chọn (2)",
      "Kịch bản khác (2)",
      "Ý tưởng chưa có kịch bản (2)",
    ]);
    expect(sections[0].items.map((i) => i.concept.id)).toEqual(["r2", "b1", "r1"]);
    expect(sections[1].items.map((i) => i.concept.id)).toEqual(["f2", "f1"]);
    // Nhóm khác và chưa có kịch bản gom theo ngày; hai nhóm đầu để phẳng.
    expect(sections[0].dayGroups).toBeNull();
    expect(sections[1].dayGroups).toBeNull();
    expect(sections[2].dayGroups?.map((g) => g.heading)).toEqual([
      "Hôm nay · 05/11/2026 (1)",
      "Hôm qua · 04/11/2026 (1)",
    ]);
    expect(sections[3].dayGroups?.map((g) => g.items.map((i) => i.concept.id))).toEqual([["n1"], ["n2"]]);
  });

  it("lọc 'đã có kịch bản' chỉ giữ nhóm 1-3, 'chưa có kịch bản' chỉ giữ nhóm 4", () => {
    expect(arrangeSections(all, "scripted", "", now).map((s) => s.key)).toEqual([
      "rendered",
      "featured",
      "other",
    ]);
    expect(arrangeSections(all, "unscripted", "", now).map((s) => s.key)).toEqual(["unscripted"]);
  });

  it("ô tìm áp vào mọi nhóm và nhóm rỗng bị ẩn", () => {
    const sections = arrangeSections(all, "all", "Tiêu đề f2", now);
    expect(sections.map((s) => s.key)).toEqual(["featured"]);
    expect(sections[0].title).toBe("Kịch bản được chọn (1)");
    expect(arrangeSections(all, "all", "không khớp gì cả", now)).toEqual([]);
    expect(arrangeSections([none1], "all", "", now).map((s) => s.key)).toEqual(["unscripted"]);
  });
});
