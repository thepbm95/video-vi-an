import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api";
import { findBannedWords } from "@/lib/labels";
import type { AnimatedOptions, FlowJob } from "./addSceneApi";
import { FIXTURE_IDS, keyframeUrl, makeEditorTimeline } from "../editorFixtures";
import {
  ANIMATION_SECONDS,
  animCandidateGroups,
  animDishesOf,
  animErrorText,
  animLockReason,
  animJobStep,
  animSceneIdsToInsert,
  animSourceStep,
  apiErrorText,
  buildTimelineFlowJobIn,
  defaultAnimSeconds,
  firstAvailableTemplate,
  isAnimatedDisabled,
  jobsToApply,
  isPlaceBetweenScenes,
  middleKeyframe,
  placeFrames,
  usedSceneIds,
  verifiedDishesOf,
} from "./addSceneModel";

const clips = () => makeEditorTimeline().lineage.clips;

describe("usedSceneIds", () => {
  it("gom mã cảnh của mọi clip, kể cả ô của cảnh ghép", () => {
    const list = clips();
    list[1] = { ...list[1], panels: [{ scene_id: "ghep-1", source_in_ms: 0, source_out_ms: 1000 }] };
    const used = usedSceneIds(list);
    expect([...used].sort()).toEqual([...FIXTURE_IDS.scenes.slice(0, 4), "ghep-1"].sort());
  });
});

describe("middleKeyframe", () => {
  it("lấy ảnh giữa như máy chủ: 3 ảnh -> ảnh thứ 2, 4 ảnh -> ảnh thứ 2, 1 ảnh -> ảnh đó, không ảnh -> null", () => {
    expect(middleKeyframe(["a", "b", "c"])).toBe("b");
    expect(middleKeyframe(["a", "b", "c", "d"])).toBe("b");
    expect(middleKeyframe(["a"])).toBe("a");
    expect(middleKeyframe([])).toBeNull();
    expect(middleKeyframe(undefined)).toBeNull();
  });
});

describe("isPlaceBetweenScenes: máy chủ chỉ nhận chỗ nằm giữa hai cảnh có sẵn", () => {
  it("vị trí 1 tới (số cảnh - 1) thì được; đầu và cuối video thì không", () => {
    expect([0, 1, 2, 3, 4].map((at) => isPlaceBetweenScenes(4, at))).toEqual([false, true, true, true, false]);
    expect(isPlaceBetweenScenes(0, 0)).toBe(false);
    expect(isPlaceBetweenScenes(1, 1)).toBe(false);
  });
});

describe("placeFrames: ảnh thật của hai cảnh bên chỗ chèn, chọn ảnh khung gần chỗ cắt như máy chủ", () => {
  it("khung đầu là ảnh gần điểm ra của cảnh trước, khung cuối là ảnh gần điểm vào của cảnh sau", () => {
    const list = clips();
    list[1] = { ...list[1], source_out_ms: 6000 };
    list[2] = { ...list[2], source_in_ms: 0 };
    const frames = placeFrames(list, 2);
    expect(frames).toEqual({
      start: { sceneId: FIXTURE_IDS.scenes[1], picture: keyframeUrl(FIXTURE_IDS.scenes[1], 3) },
      end: { sceneId: FIXTURE_IDS.scenes[2], picture: keyframeUrl(FIXTURE_IDS.scenes[2], 1) },
    });
  });

  it("làm tròn nửa về số chẵn như Python: giữa hai ảnh thì lấy ảnh có số thứ tự chẵn", () => {
    const list = clips();
    list[1] = { ...list[1], source_out_ms: 1500 }; // 0,25 của cảnh, 3 ảnh: 0,5 -> 0 -> ảnh 1
    list[2] = { ...list[2], source_in_ms: 4500 }; // 0,75 của cảnh: 1,5 -> 2 -> ảnh 3
    const frames = placeFrames(list, 2);
    expect(frames?.start.picture).toBe(keyframeUrl(FIXTURE_IDS.scenes[1], 1));
    expect(frames?.end.picture).toBe(keyframeUrl(FIXTURE_IDS.scenes[2], 3));
  });

  it("đầu hoặc cuối video, hoặc không có cảnh nào: null, không bịa mốc", () => {
    expect(placeFrames(clips(), 0)).toBeNull();
    expect(placeFrames(clips(), 4)).toBeNull();
    expect(placeFrames([], 0)).toBeNull();
  });

  it("cảnh bên cạnh không có ảnh khung thì ảnh đó là null", () => {
    const list = clips();
    list[1] = { ...list[1], scene: { ...list[1].scene!, keyframe_urls: [] } };
    const frames = placeFrames(list, 2);
    expect(frames?.start.picture).toBeNull();
    expect(frames?.end.picture).not.toBeNull();
  });
});

describe("buildTimelineFlowJobIn", () => {
  it("chỉ có chỗ chèn, tình huống và confirm_cost: true (máy chủ tự lấy hai khung hình)", () => {
    expect(buildTimelineFlowJobIn(2, "cau_thu")).toEqual({ insert_at: 2, situation: "cau_thu", confirm_cost: true });
  });
});

describe("jobsToApply: gói đã chèn mà video đang xem chưa có cảnh", () => {
  const job = (id: string, inserted: string[] | null | undefined) => ({ id, inserted }) as unknown as FlowJob;
  it("chỉ lấy gói có cảnh đã chèn nhưng chưa nằm trong video và chưa xử lý", () => {
    const used = new Set(["a"]);
    const jobs = [job("1", ["a"]), job("2", ["b"]), job("3", null), job("4", undefined), job("5", []), job("6", ["a", "c"])];
    expect(jobsToApply(jobs, used, new Set()).map((j) => j.id)).toEqual(["2", "6"]);
    expect(jobsToApply(jobs, used, new Set(["2"])).map((j) => j.id)).toEqual(["6"]);
  });
});

describe("verifiedDishesOf", () => {
  it("lấy danh sách món đã xác minh của kết quả tìm, bỏ chuỗi rỗng và trùng; không có thì rỗng", () => {
    expect(verifiedDishesOf({ verified_dishes: ["Chả cá lăng", " ", "Chả cá lăng", "Bún đậu"] })).toEqual(["Chả cá lăng", "Bún đậu"]);
    expect(verifiedDishesOf({ verified_dishes: [] })).toEqual([]);
    expect(verifiedDishesOf(undefined)).toEqual([]);
    expect(verifiedDishesOf({})).toEqual([]);
  });
});

describe("apiErrorText", () => {
  it("lỗi biết trước của máy chủ có câu riêng, tiếng Việt, qua lọc từ cấm", () => {
    for (const code of ["flow_place_needs_neighbours", "flow_cost_unconfirmed", "flow_job_exists", "flow_frame_missing", "flow_spec_refused", "flow_job_not_waiting", "timeline_approved"]) {
      const text = apiErrorText(new ApiError(409, "x", code, code), "dự phòng");
      expect(text).not.toBe("dự phòng");
      expect(findBannedWords(text)).toEqual([]);
    }
  });

  it("lỗi mạng bằng tiếng Anh thì dùng câu dự phòng", () => {
    expect(apiErrorText(new Error("Failed to fetch"), "Câu dự phòng có dấu")).toBe("Câu dự phòng có dấu");
  });
});

describe("cảnh hoạt hoạ (J4)", () => {
  const options = (templates: AnimatedOptions["templates"]) => ({ templates });
  const tpl = (id: string, available: boolean, extra: Record<string, unknown> = {}) =>
    ({ id, label: id, note: "", needs_dish: false, available, reason: available ? null : "Thiếu ở nguồn: chưa có món", dishes: [], ...extra }) as AnimatedOptions["templates"][number];

  it("độ dài dự phòng 2/3/5 giây; mặc định 3 giây nếu máy chủ nhận, không thì độ dài đầu", () => {
    expect(ANIMATION_SECONDS).toEqual([2, 3, 5]);
    expect(defaultAnimSeconds([2, 3, 5])).toBe(3);
    expect(defaultAnimSeconds([5, 2])).toBe(5);
  });

  it("mẫu đầu tiên dựng được; không mẫu nào dựng được thì null; món bỏ rỗng và trùng", () => {
    expect(firstAvailableTemplate(options([tpl("a", false), tpl("b", true), tpl("c", true)]))?.id).toBe("b");
    expect(firstAvailableTemplate(options([tpl("a", false)]))).toBeNull();
    expect(animDishesOf({ dishes: [" Chả cá lăng ", "", "Chả cá lăng", "Bún đậu"] })).toEqual(["Chả cá lăng", "Bún đậu"]);
    expect(animDishesOf(null)).toEqual([]);
  });

  it("job: chờ khi xếp hàng hoặc chạy; xong khi có mã clip; còn lại là lỗi", () => {
    expect(animJobStep({ status: "queued", result: null })).toEqual({ kind: "wait" });
    expect(animJobStep({ status: "running", result: null })).toEqual({ kind: "wait" });
    expect(animJobStep({ status: "succeeded", result: { source_id: "s1" } })).toEqual({ kind: "done", sourceId: "s1" });
    expect(animJobStep({ status: "succeeded", result: {} })).toEqual({ kind: "failed" });
    expect(animJobStep({ status: "failed", result: null })).toEqual({ kind: "failed" });
    expect(animJobStep({ status: "cancelled", result: null })).toEqual({ kind: "failed" });
  });

  it("clip nguồn: sẵn sàng khi đã lập chỉ mục và có cảnh; chờ khi chưa; lỗi khi hỏng hoặc bị chặn", () => {
    const scene = (id: string, blocked = false) => ({ id, blocked, start_ms: 0, end_ms: 1, keyframe_urls: [] });
    expect(animSourceStep({ import_status: "downloaded", scenes: [] })).toBe("wait");
    expect(animSourceStep({ import_status: "analyzing", scenes: [scene("a")] })).toBe("wait");
    expect(animSourceStep({ import_status: "indexed", scenes: [] })).toBe("wait");
    expect(animSourceStep({ import_status: "indexed", scenes: [scene("a")] })).toBe("ready");
    expect(animSourceStep({ import_status: "eligible", scenes: [scene("a")] })).toBe("ready");
    expect(animSourceStep({ import_status: "failed", scenes: [] })).toBe("failed");
    expect(animSourceStep({ import_status: "blocked", scenes: [scene("a")] })).toBe("failed");
  });

  it("cảnh để chèn: đúng thứ tự, bỏ cảnh bị chặn và cảnh đã có trong video", () => {
    const scene = (id: string, blocked = false) => ({ id, blocked, start_ms: 0, end_ms: 1, keyframe_urls: [] });
    expect(animSceneIdsToInsert({ scenes: [scene("a"), scene("b", true), scene("c"), scene("d")] }, new Set(["c"]))).toEqual(["a", "d"]);
  });

  it("lỗi: cờ tắt có câu riêng; thiếu nguồn giữ lý do của máy chủ; mã lạ dùng câu dự phòng; mọi câu qua lọc từ cấm", () => {
    const disabled = new ApiError(409, "Cảnh hoạt hoạ 3D đang tắt trên máy này: chưa dựng được.", undefined, "animated_disabled");
    expect(animErrorText(disabled, "dự phòng có dấu")).toBe("Cảnh hoạt hoạ đang tắt trên máy này. Bạn vẫn có thể chọn cảnh từ Kho clip.");
    expect(isAnimatedDisabled(disabled)).toBe(true);
    expect(isAnimatedDisabled(new ApiError(409, "x", undefined, "animated_unavailable"))).toBe(false);
    expect(isAnimatedDisabled(new Error("lạ"))).toBe(false);
    const missing = new ApiError(409, "Thiếu ở nguồn: món chưa có trong thực đơn đã duyệt.", undefined, "animated_unavailable");
    expect(animErrorText(missing, "dự phòng có dấu")).toBe("Thiếu ở nguồn: món chưa có trong thực đơn đã duyệt.");
    const english = new ApiError(409, "unavailable", undefined, "animated_unavailable");
    expect(animErrorText(english, "dự phòng có dấu")).toMatch(/^Thiếu ở nguồn/);
    expect(animErrorText(new ApiError(409, "x", undefined, "animated_refused"), "dự phòng có dấu")).toMatch(/Chưa dựng được mẫu này/);
    expect(animErrorText(new Error("Failed to fetch"), "dự phòng có dấu")).toBe("dự phòng có dấu");
    for (const code of ["animated_disabled", "animated_refused", "concept_not_open", "animated_unavailable"]) {
      expect(findBannedWords(animErrorText(new ApiError(409, "x", undefined, code), "dự phòng có dấu"))).toEqual([]);
    }
  });
});

describe("animLockReason: lý do khoá mẫu viết lại cho chủ quán (U-polish mục 12)", () => {
  it("đúng điều kiện thật của máy chủ (sources/animated.py): ảnh món bay cần >= 2 cảnh đã xác nhận đúng món và không dính chữ", () => {
    for (const real of [
      "Chưa món nào có đủ hai cảnh đã xác nhận đúng món và không dính chữ trong kho: Thiếu ở nguồn.",
      "Món Chả cá lăng mới có 1 cảnh đã xác nhận đúng món và không dính chữ, cần ít nhất 2: Thiếu ở nguồn.",
      "Thiếu ở nguồn: cần ít nhất 2 cảnh thật đã xác nhận món.",
    ]) {
      expect(animLockReason(real)).toBe("Cần ít nhất 2 cảnh thật đã xác nhận đúng món và không dính chữ");
    }
  });

  it("thẻ địa chỉ: chưa nhập thông tin quán ở Cài đặt", () => {
    expect(animLockReason("Chưa nhập thông tin nhà hàng trong Cài đặt: Thiếu ở nguồn.")).toBe("Chưa nhập địa chỉ quán trong Cài đặt");
  });

  it("lý do khác: giữ câu của máy chủ, bỏ cụm 'Thiếu ở nguồn', viết hoa chữ đầu; không còn gì thì câu dự phòng", () => {
    expect(animLockReason("Thực đơn không ghi giá món nào: Thiếu ở nguồn.")).toBe("Thực đơn không ghi giá món nào");
    expect(animLockReason("chưa có tên quán: Thiếu ở nguồn.")).toBe("Chưa có tên quán");
    expect(animLockReason("Thiếu ở nguồn.")).toBe("Chưa đủ thông tin để dựng mẫu này.");
  });
});

describe("cảnh ứng viên của mẫu ảnh bay (bỏ cảnh này)", () => {
  const cand = (scene: string, dish: string, excluded = false) => ({ scene_id: scene, dish, excluded, thumbnail_url: `/api/media/keyframe-${scene}-1` });
  const template = (candidates: ReturnType<typeof cand>[]) => ({ candidates });

  it("chưa chọn món: chỉ hiện nhóm món có cảnh đã bỏ (để còn dùng lại được)", () => {
    const groups = animCandidateGroups(template([cand("a", "Chả cá lăng"), cand("b", "Chả cá lăng"), cand("c", "Bún đậu"), cand("d", "Bún đậu", true)]), "", new Map());
    expect(groups.map((g) => [g.dish, g.items.map((i) => i.scene_id)])).toEqual([["Bún đậu", ["c", "d"]]]);
  });

  it("đã chọn món: nhóm của món đó (đủ cảnh, theo thứ tự máy chủ) rồi các nhóm khác có cảnh đã bỏ", () => {
    const groups = animCandidateGroups(template([cand("a", "Chả cá lăng"), cand("c", "Bún đậu", true), cand("b", "Chả cá lăng", true)]), "Chả cá lăng", new Map());
    expect(groups.map((g) => [g.dish, g.items.map((i) => i.scene_id)])).toEqual([
      ["Chả cá lăng", ["a", "b"]],
      ["Bún đậu", ["c"]],
    ]);
  });

  it("lựa chọn vừa bấm (chờ máy chủ đọc lại) đè lên cờ của máy chủ; mã cảnh trùng chỉ giữ một", () => {
    const groups = animCandidateGroups(template([cand("a", "Bún đậu"), cand("a", "Bún đậu"), cand("b", "Bún đậu", true)]), "Bún đậu", new Map([["a", true], ["b", false]]));
    expect(groups).toHaveLength(1);
    expect(groups[0].items.map((i) => [i.scene_id, i.excluded])).toEqual([["a", true], ["b", false]]);
  });

  it("mẫu không có cảnh ứng viên (hoặc không có mẫu): danh sách rỗng", () => {
    expect(animCandidateGroups(template([]), "Bún đậu", new Map())).toEqual([]);
    expect(animCandidateGroups({}, "Bún đậu", new Map())).toEqual([]);
    expect(animCandidateGroups(null, "Bún đậu", new Map())).toEqual([]);
  });
});
