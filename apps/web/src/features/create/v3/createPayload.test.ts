import { describe, expect, it } from "vitest";
import { INITIAL_SOURCE } from "../SourcePicker";
import { buildGenerateIn, type CreateFormState } from "./createPayload";

const base: CreateFormState = { idea: "", format: "auto", pillar: "auto", drafts: 1, source: INITIAL_SOURCE };

describe("buildGenerateIn: mỗi nút gửi đúng GenerateIn", () => {
  it("Viết luôn gửi auto_script true; Xem ý tưởng trước gửi auto_script false; mặc định không gửi gì thêm", () => {
    expect(buildGenerateIn(base, true)).toEqual({ auto_script: true });
    expect(buildGenerateIn(base, false)).toEqual({ auto_script: false });
  });

  it("ý tự gõ đi vào user_idea đã cắt khoảng trắng; ô trống hoặc toàn khoảng trắng thì không gửi", () => {
    expect(buildGenerateIn({ ...base, idea: "  Chả cá lăng nóng hổi  " }, false)).toEqual({
      auto_script: false,
      user_idea: "Chả cá lăng nóng hổi",
    });
    expect(buildGenerateIn({ ...base, idea: "   " }, true)).toEqual({ auto_script: true });
  });

  it("chọn kiểu video thì gửi format và không gửi chủ đề", () => {
    expect(buildGenerateIn({ ...base, format: "top3", pillar: "brand_story" }, true)).toEqual({
      auto_script: true,
      format: "top3",
    });
  });

  it("không chọn kiểu mà chọn chủ đề thì gửi pillar", () => {
    expect(buildGenerateIn({ ...base, pillar: "food_craving" }, false)).toEqual({
      auto_script: false,
      pillar: "food_craving",
    });
  });

  it("số phương án chỉ gửi khi lớn hơn 1 và không có ý tự gõ", () => {
    expect(buildGenerateIn({ ...base, drafts: 3 }, false)).toEqual({ auto_script: false, drafts: 3 });
    expect(buildGenerateIn({ ...base, drafts: 3, idea: "Món mới" }, false)).toEqual({
      auto_script: false,
      user_idea: "Món mới",
    });
  });

  it("nguồn clip: đợt clip theo tên file, clip mới, tự chọn", () => {
    expect(
      buildGenerateIn({ ...base, source: { ...INITIAL_SOURCE, choice: "prefix", prefix: " cha-ca " } }, true)
    ).toEqual({ auto_script: true, source_caption_prefix: "cha-ca" });
    expect(buildGenerateIn({ ...base, source: { ...INITIAL_SOURCE, choice: "new", days: 7 } }, true)).toEqual({
      auto_script: true,
      source_scope: { mode: "new", days: 7 },
    });
    expect(
      buildGenerateIn(
        { ...base, source: { ...INITIAL_SOURCE, choice: "pick", picked: [{ id: "s1", name: "A" }, { id: "s2", name: "B" }] } },
        false
      )
    ).toEqual({ auto_script: false, source_scope: { mode: "pick", source_ids: ["s1", "s2"] } });
  });
});
