import { describe, expect, it } from "vitest";
import type { ClaimView, VoiceOut } from "@/lib/api";
import {
  buildBlockers,
  builtWithVoice,
  canSendRevision,
  claimsFrozen,
  dishCounts,
  dishItems,
  hasSound,
  readAudioPlan,
  reasonChips,
  revisionNote,
  sceneNumberAt,
  voiceInUse,
} from "./buildModel";

const claim = (over: Partial<ClaimView>): ClaimView =>
  ({ index: 0, text: "Chả lá lốt cuốn tay", kind: "dish_name", dish_name: "Chả lá lốt", evidence: [], human_review: false, approved: false, blocking: false, ...over }) as ClaimView;

describe("dishItems: món cần xác nhận", () => {
  it("món đã khớp menu hoặc đã tick là đã xác nhận; món bị chặn mà chưa tick là chưa tick; món không tên là chưa rõ", () => {
    const items = dishItems([
      claim({ index: 0 }),
      claim({ index: 1, dish_name: "Thịt kho", human_review: true, blocking: true }),
      claim({ index: 2, dish_name: "Bún", human_review: true, blocking: false, approved: true }),
      claim({ index: 3, dish_name: null, text: "Món gì đó", human_review: true, blocking: true }),
    ]);
    expect(items.map((item) => [item.name, item.state])).toEqual([
      ["Chả lá lốt", "confirmed"],
      ["Thịt kho", "needs_tick"],
      ["Bún", "confirmed"],
      ["", "unknown"],
    ]);
    expect(dishCounts(items)).toEqual({ total: 4, clear: 2, unclear: 2 });
  });

  it("câu khác (không phải tên món) chỉ hiện khi đang chặn dựng, tên lấy từ câu đó", () => {
    const items = dishItems([
      claim({ index: 0, kind: "price", dish_name: null, text: "Giá 50 nghìn", blocking: false }),
      claim({ index: 1, kind: "price", dish_name: null, text: "Giá 60 nghìn", human_review: true, blocking: true }),
    ]);
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({ index: 1, isDish: false, name: "Giá 60 nghìn", state: "needs_tick" });
  });
});

describe("tiếng của bản dựng (f)", () => {
  const plan = (data: unknown) => readAudioPlan({ data });
  it("đọc kế hoạch âm thanh phòng thủ", () => {
    expect(plan({ tracks: { audio: { keep_source_audio: true, voiceover: { enabled: true, voice_profile_id: "v1" } } } })).toEqual({
      voiceover: true,
      keepSourceAudio: true,
      voiceProfileId: "v1",
    });
    expect(plan(null)).toEqual({ voiceover: false, keepSourceAudio: false, voiceProfileId: null });
  });
  it("video im (không lời đọc, không giữ tiếng gốc) thì không có tiếng", () => {
    expect(hasSound(plan({ tracks: { audio: { keep_source_audio: false, voiceover: { enabled: false } } } }))).toBe(false);
  });
  it("có lời đọc, hoặc giữ tiếng gốc thì có tiếng", () => {
    expect(hasSound(plan({ tracks: { audio: { voiceover: { enabled: true } } } }))).toBe(true);
    expect(hasSound(plan({ tracks: { audio: { keep_source_audio: true, voiceover: { enabled: false } } } }))).toBe(true);
  });
  it("máy dựng báo đã bỏ lời đọc thì bản dựng không có lời đọc", () => {
    const withVoice = plan({ tracks: { audio: { voiceover: { enabled: true } } } });
    expect(builtWithVoice(withVoice, ["voiceover_no_voice: no active voice profile; rendered without it"])).toBe(false);
    expect(hasSound(withVoice, ["voiceover_recording_missing: upload"])).toBe(false);
    expect(builtWithVoice(withVoice, ["end_card_skipped: x"])).toBe(true);
  });
});

describe("voiceInUse", () => {
  const voice = (id: string) => ({ id, display_name: id, active: true, has_sample: true }) as VoiceOut;
  it("kế hoạch ghi giọng nào thì giọng đó; không ghi mà chỉ có một giọng thì giọng đó; nhiều giọng thì chưa biết", () => {
    const plan = { voiceover: true, keepSourceAudio: false, voiceProfileId: null };
    expect(voiceInUse([voice("a"), voice("b")], { ...plan, voiceProfileId: "b" })?.id).toBe("b");
    expect(voiceInUse([voice("a")], plan)?.id).toBe("a");
    expect(voiceInUse([voice("a"), voice("b")], plan)).toBeNull();
    expect(voiceInUse([voice("a")], { ...plan, voiceProfileId: "zzz" })).toBeNull();
    // id trong kế hoạch có thể không có gạch ngang hoặc khác hoa thường
    expect(voiceInUse([voice("AAAA-bbbb")], { ...plan, voiceProfileId: "aaaabbbb" })?.id).toBe("AAAA-bbbb");
  });
});

describe("yêu cầu sửa (e)", () => {
  it("không còn chip 'Nhạc át lời đọc', có chip 'Chữ khó đọc'", () => {
    for (const voice of [true, false]) {
      const chips = reasonChips(voice);
      expect(chips).not.toContain("Nhạc át lời đọc");
      expect(chips).toContain("Chữ khó đọc");
    }
  });
  it("video không có lời đọc thì không có chip về giọng đọc", () => {
    expect(reasonChips(false)).not.toContain("Giọng đọc chưa tự nhiên");
    expect(reasonChips(true)).toContain("Giọng đọc chưa tự nhiên");
  });
  it("gửi bị khoá tới khi có lý do hoặc chữ ghi", () => {
    expect(canSendRevision([], "")).toBe(false);
    expect(canSendRevision([], "   ")).toBe(false);
    expect(canSendRevision(["Sai tên món"], "")).toBe(true);
    expect(canSendRevision([], "Cảnh 9 sai")).toBe(true);
  });
  it("ghi chú gửi đi gồm các lý do rồi chữ tự ghi", () => {
    expect(revisionNote(["Sai tên món", "Chữ khó đọc"], " Cảnh 9 ")).toBe("Lý do: Sai tên món; Chữ khó đọc.\nCảnh 9");
    expect(revisionNote([], "Cảnh 9")).toBe("Cảnh 9");
    expect(revisionNote(["Sai tên món"], "")).toBe("Lý do: Sai tên món.");
  });
});

describe("buildBlockers và claimsFrozen", () => {
  const base = { menu: "ok" as const, menuCheckingText: "Đang kiểm tra menu…", menuFailedText: "Chưa kiểm tra được menu.", uploading: false, claims: [], ideaPending: false };
  it("không có gì chặn thì danh sách rỗng", () => {
    expect(buildBlockers(base)).toEqual([]);
  });
  it("món chưa xác nhận chặn nút Dựng (luật cứng của máy chủ), ý tưởng chưa đồng ý cũng chặn", () => {
    const out = buildBlockers({ ...base, claims: [claim({ blocking: true, human_review: true }), claim({ index: 1, blocking: true })], ideaPending: true, menu: "missing" });
    expect(out).toEqual(["Chưa có menu đã duyệt", "Còn 2 món chưa đánh dấu xác nhận", "Cần bấm “Đồng ý” cho ý tưởng ở cột bên trái"]);
  });
  it("câu của kịch bản đóng băng khi đang dựng, chờ duyệt, đã duyệt; mở lại khi lỗi, bị từ chối, cần sửa, chưa dựng", () => {
    expect(claimsFrozen("awaiting_human_review", false)).toBe(true);
    expect(claimsFrozen("approved", false)).toBe(true);
    expect(claimsFrozen("editorial_qc", false)).toBe(true);
    expect(claimsFrozen(null, true)).toBe(true);
    for (const status of ["failed", "rejected", "revision_requested", null] as const) expect(claimsFrozen(status, false)).toBe(false);
  });
});

describe("sceneNumberAt", () => {
  const clips = [
    { index: 0, timeline_in_ms: 0, duration_ms: 3000 },
    { index: 1, timeline_in_ms: 3000, duration_ms: 3000 },
  ];
  it("cảnh đang phát ở mốc giờ", () => {
    expect(sceneNumberAt(clips, 0)).toBe(1);
    expect(sceneNumberAt(clips, 3500)).toBe(2);
    expect(sceneNumberAt([], 100)).toBeNull();
  });
});
