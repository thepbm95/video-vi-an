import { describe, expect, it } from "vitest";
import { aiCheckItems, aiCheckSummary } from "./aiCheck";
import { findBannedWords } from "@/lib/labels";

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

  it("chữ quá dài cho kiểu đổi màu được nói bằng lời thường, không lộ mã", () => {
    const items = aiCheckItems({
      technical: {},
      editorial: {},
      warnings: ["text_animation_simplified: overlay 1 has 15 words; karaoke suits at most 14, so it is drawn as fade"],
    });
    expect(items.map((i) => i.text)).toEqual(["Một dòng chữ quá dài cho kiểu đổi màu nên được dùng kiểu hiện dần."]);
    expect(items[0].serious).toBe(false);
    expect(findBannedWords(items[0].text)).toEqual([]);
  });
});
