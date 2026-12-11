import { describe, expect, it } from "vitest";
import { AI_CHECK_GENERIC, AI_CHECK_TEXT, aiCheckItems, aiCheckPoints, aiCheckSummary } from "./aiCheck";
import { findBannedWords, TECHNICAL_CODE } from "@/lib/labels";

describe("Kết quả AI kiểm tra bằng lời thường", () => {
  const detail = {
    technical: {
      preview: { status: "passed", findings: [], metrics: { width: 540 } },
      review: { status: "failed", findings: [{ code: "text_overflow", severity: "error", message: "overlay overflows", at_ms: 5000 }] },
    },
    editorial: {
      result: {
        decision: "revise",
        summary: "Đoạn kết hơi yếu, nên thêm cảnh khách ăn.",
        issues: [
          { code: "weak_ending", severity: "warning", message: "weak ending" },
          { code: "something_new", severity: "warning", message: "x" },
        ],
      },
    },
    warnings: ["voiceover_disabled: voice-over is turned off; rendered without it"],
  };

  it("mỗi điểm là một câu tiếng Việt; không mã, không ngoặc vuông, không tên chỉ số", () => {
    const items = aiCheckItems(detail);
    expect(items).toEqual([
      { text: "Chữ trên hình bị tràn khung (lúc 00:05)", serious: true },
      { text: "Đoạn kết chưa đủ hấp dẫn", serious: false },
      { text: "AI ghi nhận một điểm cần xem lại", serious: false },
      { text: "Video dựng không có lời đọc", serious: false },
    ]);
    expect(findBannedWords(items.map((i) => i.text).join("\n"))).toEqual([]);
    expect(items.map((i) => i.text).join(" ")).not.toMatch(/text_overflow|width|\[/);
  });

  it("tóm tắt chỉ hiện khi là câu thường", () => {
    expect(aiCheckSummary(detail)).toBe("Đoạn kết hơi yếu, nên thêm cảnh khách ăn.");
    expect(aiCheckSummary({ editorial: { result: { summary: "QC verdict: revise" } } })).toBeNull();
    expect(aiCheckSummary({ editorial: null })).toBeNull();
    expect(aiCheckSummary({ editorial: { result: { summary: "Lỗi weak_ending ở cuối" } } })).toBeNull();
  });

  it("clip đã chọn bị bỏ ra (planning/service.py GONE_CLIPS_WARNING) có câu riêng, không phải câu chung", () => {
    const items = aiCheckItems({
      technical: {},
      editorial: null,
      warnings: ["scope_clips_gone: 2 clip đã chọn không còn dùng được nên không có trong video."],
    });
    expect(items).toEqual([{ text: "Một số clip đã chọn không còn dùng được nên không có trong video", serious: false }]);
    expect(findBannedWords(items[0].text)).toEqual([]);
  });

  it("không có báo cáo thì danh sách rỗng", () => {
    expect(aiCheckItems({ technical: {}, editorial: null, warnings: [] })).toEqual([]);
  });

  it("không có thẻ kết thúc thì chỉ đường tới Thông tin nhà hàng", () => {
    const items = aiCheckItems({ technical: {}, editorial: {}, warnings: ["end_card_skipped: chưa nhập"] });
    expect(items).toEqual([
      { text: "Chưa có thẻ kết thúc: hãy nhập Thông tin nhà hàng trong Cài đặt, hoặc thông tin quá dài.", serious: false },
    ]);
  });

  it("cảnh cuối đã là thẻ địa chỉ thì nói rõ vì sao không có thẻ kết, mảng đen mép hình cũng có lời thường", () => {
    const items = aiCheckItems({
      technical: { preview: { findings: [{ code: "black_edge", severity: "error", at_ms: 0 }] } },
      editorial: {},
      warnings: ["end_card_place_card: cảnh cuối đã là thẻ địa chỉ quán nên không thêm thẻ kết thúc thường nữa"],
    });
    expect(items.map((i) => i.text)).toEqual([
      "Có lúc một mảng đen lớn che mép hình: hãy xem lại đoạn đó. (lúc 00:00)",
      "Không thêm thẻ kết thúc vì cảnh cuối đã là thẻ địa chỉ quán.",
    ]);
    for (const item of items) expect(findBannedWords(item.text)).toEqual([]);
  });

  it("thẻ kết thúc thiếu bản đồ hoặc lời mời thì nói bằng lời thường, không lộ mã", () => {
    const items = aiCheckItems({
      technical: {},
      editorial: {},
      warnings: [
        "end_card_map_dropped: the restaurant details leave no room for the map; the end card goes without it",
        "end_card_invite_dropped: the invitation does not fit the end card (x); the card goes without it",
      ],
    });
    expect(items.map((i) => i.text)).toEqual([
      "Thẻ kết thúc không có bản đồ vì thông tin nhà hàng dài: viết ngắn lại trong Cài đặt nếu muốn hiện bản đồ.",
      "Thẻ kết thúc không có lời mời vì câu mời quá dài cho thẻ.",
    ]);
    for (const item of items) {
      expect(item.serious).toBe(false);
      expect(findBannedWords(item.text)).toEqual([]);
    }
  });

  it("nhãn ô bị bỏ và chữ tô nổi không khớp được nói bằng lời thường, không lộ mã", () => {
    const items = aiCheckItems({
      technical: {},
      editorial: {},
      warnings: [
        "panel_label_dropped: label of panel 1 has no free spot",
        "highlight of overlay 0: the phrase 'x' is not in the drawn text; the words are drawn plain",
      ],
    });
    expect(items.map((i) => i.text)).toEqual([
      "Một nhãn tên món trong đoạn nhiều ô được bỏ để không đè chữ.",
      "Chữ cần tô nổi không có trong câu nên được để như chữ thường.",
    ]);
    for (const item of items) {
      expect(item.serious).toBe(false);
      expect(findBannedWords(item.text)).toEqual([]);
    }
  });

  it("chữ không dựng được kiểu hiện đã chọn được nói bằng lời thường, không lộ mã", () => {
    const items = aiCheckItems({
      technical: {},
      editorial: {},
      warnings: [
        "text_animation_simplified: overlay 1 has 15 words; karaoke suits at most 14, so it is drawn as fade",
        "text_animation_simplified: overlay 0 is turned -20 degrees; typewriter is drawn as fade",
        "text_animation_simplified: overlay 2 is drawn as a text look; wave is drawn as fade",
      ],
    });
    expect(items.map((i) => i.text)).toEqual([
      "Một dòng chữ không dựng được kiểu hiện đã chọn nên được dùng kiểu hiện dần.",
    ]);
    expect(items[0].serious).toBe(false);
    expect(findBannedWords(items[0].text)).toEqual([]);
  });

  it("kiểu chữ chưa vẽ được báo bằng lời thường, không lộ mã", () => {
    const items = aiCheckItems({
      technical: {},
      editorial: {},
      warnings: ["text_look_skipped: overlay 1 is drawn as plain text: look 11 is not drawn yet"],
    });
    expect(items.map((i) => i.text)).toEqual([
      "Một dòng chữ chưa vẽ được kiểu chữ đã chọn nên được để kiểu chữ thường.",
    ]);
    expect(items[0].serious).toBe(false);
    expect(findBannedWords(items[0].text)).toEqual([]);
  });
});

describe("Hiệu ứng đã đặt vị trí", () => {
  it("góc xoay không dùng được cho thẻ tên món hoặc danh sách món được nói bằng lời thường, không lộ mã", () => {
    const items = aiCheckItems({
      technical: {},
      editorial: {},
      warnings: [
        "effect_rotation_ignored: clip 3 glass_tag is drawn upright; its turn is not used",
        "effect_rotation_ignored: the checklist is drawn upright; its turn is not used",
      ],
    });
    expect(items.map((i) => i.text)).toEqual([
      "Thẻ tên món và danh sách món luôn được vẽ thẳng nên góc xoay đã chọn cho chúng không được dùng.",
    ]);
    expect(items[0].serious).toBe(false);
    expect(findBannedWords(items[0].text)).toEqual([]);
  });
});

describe("Kiểu chữ tốn thời gian dựng và nhãn", () => {
  it("kiểu chữ vượt trần và nhãn thiếu món đã xác minh được nói bằng lời thường, không lộ mã", () => {
    const items = aiCheckItems({
      technical: {},
      editorial: {},
      warnings: [
        "look_cost_capped: overlay 1 (look 20) is drawn with a fade: a video keeps at most 1 looks that cost render time",
        "label_look_skipped: overlay 2 is not drawn: a label look (16b) needs a dish that the timeline verified for the clip",
      ],
    });
    expect(items.map((i) => i.text)).toEqual([
      "Một dòng chữ dùng kiểu chữ tốn nhiều thời gian dựng nên chỉ hiện dần: mỗi video giữ một kiểu như vậy.",
      "Một nhãn không được vẽ vì clip đó chưa có món đã xác minh trên thực đơn.",
    ]);
    for (const item of items) {
      expect(item.serious).toBe(false);
      expect(findBannedWords(item.text)).toEqual([]);
    }
  });
});

describe("Cảnh báo dựng của giai đoạn B (U12)", () => {
  const CODES = [
    "text_over_source_text",
    "plan_deviation",
    "text_look_skipped",
    "look_cost_capped",
    "look_label_unverified",
    "text_overlap",
    "effect_rotation_ignored",
    "steam_needs_lid_time",
  ];

  it("mỗi mã có một câu tiếng Việt riêng, không từ cấm, không lộ mã", () => {
    const sentences = CODES.map((code) => AI_CHECK_TEXT[code]);
    for (const [index, sentence] of sentences.entries()) {
      expect(sentence, CODES[index]).toBeTruthy();
      expect(sentence).not.toBe(AI_CHECK_GENERIC);
      expect(findBannedWords(sentence)).toEqual([]);
      expect(sentence).not.toMatch(TECHNICAL_CODE);
    }
    expect(new Set(sentences).size).toBe(CODES.length);
  });

  it("cảnh báo của máy dựng (mã trước dấu hai chấm) thành câu thường", () => {
    const items = aiCheckItems({
      technical: {},
      editorial: {},
      warnings: [
        "text_over_source_text: overlay 1 covers the text that is already in the clip: move it to a free place",
        "plan_deviation: Kịch bản khác bảng phân cảnh đã duyệt ở 2 chỗ mà chưa ghi lý do. Xem lại trước khi dựng.",
        "look_label_unverified: overlay 2 is a label look (16b) but no dish is verified for the clip under it",
        "text_overlap: overlay 0 and overlay 1 touch and there is no free place",
        "steam_needs_lid_time: clip 2 has a pot with a lid but no time for opening it",
      ],
    });
    expect(items.map((i) => i.text)).toEqual([
      "Chữ đang đè lên chữ có sẵn trong clip gốc: hãy dời sang chỗ trống.",
      "Kịch bản khác bảng phân cảnh đã duyệt ở vài chỗ mà chưa ghi lý do. Hãy xem lại trước khi dựng.",
      "Một nhãn kiểu chữ nói về món nhưng clip bên dưới chưa có món đã xác minh trên thực đơn.",
      "Hai dòng chữ chồng lên nhau mà chưa tìm được chỗ trống: hãy dời hoặc rút ngắn một dòng.",
      "Khói nóng cần biết vung nồi mở ở giây nào: hãy đặt mốc mở vung cho cảnh này.",
    ]);
    for (const item of items) {
      expect(item.serious).toBe(false);
      expect(findBannedWords(item.text)).toEqual([]);
    }
  });
});

describe("Điểm AI kiểm có mốc giờ (để vẽ lên thanh tua)", () => {
  const detail = {
    technical: {
      preview: { status: "passed", findings: [{ code: "black_frames", severity: "warning", at_ms: 2000 }] },
      review: { status: "failed", findings: [{ code: "text_overflow", severity: "error", at_ms: 5000 }, { code: "loudness", severity: "warning" }] },
    },
    editorial: { result: { issues: [{ code: "pacing", severity: "warning", at_ms: 3500 }, { code: "weak_ending", severity: "warning" }] } },
    warnings: ["voiceover_disabled: off"],
  };

  it("chỉ lấy điểm có mốc giờ, xếp theo giờ, câu không kèm mã hay giờ", () => {
    const points = aiCheckPoints(detail);
    expect(points).toEqual([
      { text: "Có đoạn hình bị đen", serious: false, atMs: 2000 },
      { text: "Nhịp chuyển cảnh chưa hợp", serious: false, atMs: 3500 },
      { text: "Chữ trên hình bị tràn khung", serious: true, atMs: 5000 },
    ]);
    expect(findBannedWords(points.map((p) => p.text).join("\n"))).toEqual([]);
  });

  it("bỏ điểm trùng mã và giờ; mã lạ rơi về câu chung; không có báo cáo thì rỗng", () => {
    const twice = { technical: { preview: { findings: [{ code: "x_new", at_ms: 100 }, { code: "x_new", at_ms: 100 }] } }, editorial: null };
    expect(aiCheckPoints(twice)).toEqual([{ text: "AI ghi nhận một điểm cần xem lại", serious: false, atMs: 100 }]);
    expect(aiCheckPoints({ technical: {}, editorial: null })).toEqual([]);
  });

  it("aiCheckItems giữ nguyên câu cũ (kèm giờ)", () => {
    expect(aiCheckItems(detail)[0].text).toContain("(lúc 00:02)");
  });
});
