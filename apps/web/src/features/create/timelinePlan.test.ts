import { describe, expect, it } from "vitest";
import {
  cutKeyframeIndex,
  effectLabelsForClip,
  overlaysForClip,
  readTimelineBeats,
  readTimelineEffects,
  readTimelinePlan,
} from "./timelinePlan";

describe("cutKeyframeIndex: khung hình gần chỗ clip cắt nhất", () => {
  it("clip ở đầu, giữa, cuối cảnh thì lấy khung đầu, giữa, cuối", () => {
    expect(cutKeyframeIndex(0, 9000, 0, 2000, 3)).toBe(0);
    expect(cutKeyframeIndex(0, 9000, 3500, 5500, 3)).toBe(1);
    expect(cutKeyframeIndex(0, 9000, 7000, 9000, 3)).toBe(2);
  });

  it("một khung thì luôn khung 0; hai khung chia theo nửa cảnh", () => {
    expect(cutKeyframeIndex(0, 9000, 8000, 9000, 1)).toBe(0);
    expect(cutKeyframeIndex(0, 9000, 0, 2000, 2)).toBe(0);
    expect(cutKeyframeIndex(0, 9000, 7000, 9000, 2)).toBe(1);
  });

  it("cảnh dài 0 thì khung 0", () => {
    expect(cutKeyframeIndex(5000, 5000, 5000, 6000, 3)).toBe(0);
  });

  it("clip nằm ngoài cảnh (dữ liệu xấu) không ném lỗi, luôn trong khoảng khung", () => {
    expect(cutKeyframeIndex(0, 9000, 20000, 22000, 3)).toBe(2);
    expect(cutKeyframeIndex(0, 9000, -5000, -3000, 3)).toBe(0);
    expect(cutKeyframeIndex(0, 9000, 0, 0, 0)).toBe(0);
  });
});

describe("timelinePlan: đọc an toàn phần data không có kiểu", () => {
  it("đọc vai trò và cảnh của từng beat trong báo cáo kiểm tra", () => {
    const beats = readTimelineBeats({
      validation_report: {
        beats: [
          { role: "hook", start_ms: 0, end_ms: 3000, description: "mở", scene_ids: ["s1"] },
          { role: 42, scene_ids: ["s2"] },
          "rác",
        ],
      },
    });
    expect(beats).toEqual([{ role: "hook", sceneIds: ["s1"] }]);
  });

  it("thiếu báo cáo hoặc thiếu beats thì rỗng, không bịa", () => {
    expect(readTimelineBeats({ validation_report: null })).toEqual([]);
    expect(readTimelineBeats({ validation_report: {} })).toEqual([]);
  });

  it("đọc chữ trên hình và lời đọc", () => {
    const plan = readTimelinePlan({
      data: {
        tracks: {
          text: [
            { text: "Nóng hổi từng thìa", start_ms: 0, end_ms: 3000, style: "hook_primary" },
            { text: 42, start_ms: 0, end_ms: 1 },
          ],
          audio: { voiceover: { enabled: true, script: "Cơm nóng, canh ngọt." } },
        },
      },
    });
    expect(plan.overlays).toEqual([{ text: "Nóng hổi từng thìa", startMs: 0, endMs: 3000, style: "hook_primary" }]);
    expect(plan.voiceover).toEqual({ enabled: true, script: "Cơm nóng, canh ngọt." });
  });

  it("thiếu dữ liệu thì rỗng, không bịa", () => {
    expect(readTimelinePlan({ data: {} })).toEqual({ overlays: [], voiceover: null });
    expect(readTimelinePlan({ data: { tracks: { audio: { voiceover: { enabled: false, script: null } } } } }).voiceover).toEqual({
      enabled: false,
      script: null,
    });
  });

  it("gán chữ cho cảnh theo thời gian chồng nhau", () => {
    const overlays = [
      { text: "A", startMs: 0, endMs: 3000, style: "hook_primary" },
      { text: "B", startMs: 5000, endMs: 7000, style: "body" },
    ];
    expect(overlaysForClip({ timeline_in_ms: 0, duration_ms: 4000 }, overlays)).toEqual(["A"]);
    expect(overlaysForClip({ timeline_in_ms: 4000, duration_ms: 2000 }, overlays)).toEqual(["B"]);
    expect(overlaysForClip({ timeline_in_ms: 3000, duration_ms: 2000 }, overlays)).toEqual([]);
  });

  it("đọc hiệu ứng an toàn: thiếu trường là mặc định, không bịa", () => {
    const effects = readTimelineEffects({
      data: {
        end_card: true,
        tracks: {
          video: [{ scene_id: "s1", motion: "zoom_in" }, { scene_id: "s2", layout: "split2", panels: [{ scene_id: "s3" }] }, "rác"],
          text: [
            { text: "A", start_ms: 0, end_ms: 2000, style: "hook_primary", animation: "pop" },
            { text: "B", start_ms: 2000, end_ms: 4000, style: "body" },
          ],
        },
      },
    });
    expect(effects).toEqual({
      clips: [
        { motion: "zoom_in", layout: null, numeral: null, sticker: null, steam: false, glassTag: false, tick: null },
        { motion: null, layout: "split2", numeral: null, sticker: null, steam: false, glassTag: false, tick: null },
        { motion: null, layout: null, numeral: null, sticker: null, steam: false, glassTag: false, tick: null },
      ],
      texts: [{ startMs: 0, endMs: 2000, animation: "pop" }],
      endCard: true,
    });
    expect(readTimelineEffects({ data: {} })).toEqual({ clips: [], texts: [], endCard: false });
  });
});

describe("Số lớn: nhãn cho clip có numeral (chỉ mã đặt, không do Claude chọn)", () => {
  it("đọc numeral là số; chữ hay thiếu trường thì null", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", numeral: 2 }, { scene_id: "s2", numeral: "2" }, { scene_id: "s3" }] } },
    });
    expect(effects.clips.map((clip) => clip.numeral)).toEqual([2, null, null]);
  });

  it("clip có numeral có nhãn Số lớn sau hiệu ứng; clip không có numeral thì không có nhãn đó", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", numeral: 1, motion: "zoom_in" }, { scene_id: "s2" }] } },
    });
    expect(effectLabelsForClip({ index: 0, timeline_in_ms: 0, duration_ms: 2000 }, effects)).toEqual(["Phóng chậm", "Số lớn"]);
    expect(effectLabelsForClip({ index: 1, timeline_in_ms: 2000, duration_ms: 2000 }, effects)).toEqual([]);
  });
});

describe("Sticker: chip cho clip có hình emoji bật lên", () => {
  it("đọc sticker là chuỗi; số hay thiếu trường thì null", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", sticker: "yum" }, { scene_id: "s2", sticker: 3 }, { scene_id: "s3" }] } },
    });
    expect(effects.clips.map((clip) => clip.sticker)).toEqual(["yum", null, null]);
  });

  it("clip có sticker có chip \"Sticker: <nhãn>\" sau các nhãn khác", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", sticker: "star_eyes", motion: "zoom_in", numeral: 1 }, { scene_id: "s2", sticker: "fire" }] } },
    });
    expect(effectLabelsForClip({ index: 0, timeline_in_ms: 0, duration_ms: 2000 }, effects)).toEqual([
      "Phóng chậm",
      "Số lớn",
      "Sticker: Mê tít",
    ]);
    expect(effectLabelsForClip({ index: 1, timeline_in_ms: 2000, duration_ms: 2000 }, effects)).toEqual(["Sticker: Nóng hổi"]);
  });

  it("sticker none, lạ hoặc không có thì không có chip (không hiện giá trị thô)", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", sticker: "none" }, { scene_id: "s2", sticker: "banana" }, { scene_id: "s3" }] } },
    });
    for (const index of [0, 1, 2]) {
      expect(effectLabelsForClip({ index, timeline_in_ms: 0, duration_ms: 2000 }, effects)).toEqual([]);
    }
  });
});

describe("Khói nóng: chip cho clip có hơi nóng bay lên", () => {
  it("đọc steam là boolean; thiếu hoặc không phải true thì false", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", steam: true }, { scene_id: "s2", steam: false, glassTag: false, tick: null }, { scene_id: "s3" }, { scene_id: "s4", steam: "yes" }] } },
    });
    expect(effects.clips.map((clip) => clip.steam)).toEqual([true, false, false, false]);
  });

  it("clip có steam có chip \"Khói nóng\" sau sticker; clip không có thì không có chip", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", steam: true, sticker: "fire", motion: "zoom_in" }, { scene_id: "s2" }] } },
    });
    expect(effectLabelsForClip({ index: 0, timeline_in_ms: 0, duration_ms: 2000 }, effects)).toEqual([
      "Phóng chậm",
      "Sticker: Nóng hổi",
      "Khói nóng",
    ]);
    expect(effectLabelsForClip({ index: 1, timeline_in_ms: 2000, duration_ms: 2000 }, effects)).toEqual([]);
  });
});

describe("Nhãn tên món: chip cho clip có nhãn kính mờ ghi tên món", () => {
  it("đọc glass_tag là boolean; thiếu hoặc không phải true thì false", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", glass_tag: true }, { scene_id: "s2", glass_tag: false }, { scene_id: "s3" }, { scene_id: "s4", glass_tag: 1 }] } },
    });
    expect(effects.clips.map((clip) => clip.glassTag)).toEqual([true, false, false, false]);
  });

  it("clip có glass_tag có chip \"Nhãn tên món\" sau khói nóng; clip không có thì không có chip", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", glass_tag: true, steam: true, motion: "zoom_in" }, { scene_id: "s2" }] } },
    });
    expect(effectLabelsForClip({ index: 0, timeline_in_ms: 0, duration_ms: 2000 }, effects)).toEqual([
      "Phóng chậm",
      "Khói nóng",
      "Nhãn tên món",
    ]);
    expect(effectLabelsForClip({ index: 1, timeline_in_ms: 2000, duration_ms: 2000 }, effects)).toEqual([]);
  });
});

describe("Tích món: chip cho clip mà món của nó được tích trong danh sách", () => {
  it("đọc tick là số; thiếu hoặc không phải số thì null", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", tick: 1 }, { scene_id: "s2", tick: "2" }, { scene_id: "s3" }, { scene_id: "s4", tick: 3 }] } },
    });
    expect(effects.clips.map((clip) => clip.tick)).toEqual([1, null, null, 3]);
  });

  it("clip có tick có chip \"Tích món\" sau \"Số lớn\"; clip không có thì không có chip", () => {
    const effects = readTimelineEffects({
      data: { tracks: { video: [{ scene_id: "s1", tick: 1, numeral: 1, motion: "zoom_in" }, { scene_id: "s2" }] } },
    });
    expect(effectLabelsForClip({ index: 0, timeline_in_ms: 0, duration_ms: 2000 }, effects)).toEqual([
      "Phóng chậm",
      "Số lớn",
      "Tích món",
    ]);
    expect(effectLabelsForClip({ index: 1, timeline_in_ms: 2000, duration_ms: 2000 }, effects)).toEqual([]);
  });
});
