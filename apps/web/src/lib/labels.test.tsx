import React from "react";
import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import {
  BEAT_ROLE_LABELS,
  findBannedWords,
  formatLabel,
  formatClock,
  formatSeconds,
  formatWait,
  friendlyError,
  friendlyJobError,
  friendlyText,
  HOOK_MAX_WORDS,
  humanizeIdeaText,
  ideaReason,
  MENU_MISSING_TEXT,
  pillarLabel,
  platformLabel,
  renderProgress,
  sourceQualityLabel,
  TECHNICAL_CODE,
  videoStatus,
  videoStatusLabel,
} from "./labels";
import { visibleText } from "@/test/visibleText";

describe("labels: một bộ từ ngữ cho mọi trang", () => {
  it("trạng thái video: một bộ nhãn duy nhất cho mọi RenderStatus", () => {
    expect(videoStatusLabel(null)).toBe("Chưa dựng");
    expect(videoStatusLabel(undefined)).toBe("Chưa dựng");
    for (const s of ["queued", "rendering_preview", "technical_qc", "rendering_review", "editorial_qc"] as const) {
      expect(videoStatus(s)).toBe("rendering");
      expect(videoStatusLabel(s)).toBe("Đang dựng");
    }
    expect(videoStatusLabel("awaiting_human_review")).toBe("Chờ duyệt");
    expect(videoStatusLabel("revision_requested")).toBe("Cần sửa");
    expect(videoStatusLabel("approved")).toBe("Đã duyệt");
    expect(videoStatusLabel("rejected")).toBe("Bị từ chối");
    expect(videoStatusLabel("failed")).toBe("Lỗi khi dựng");
  });

  it("chủ đề dùng đúng từ trong bảng thuật ngữ", () => {
    expect(pillarLabel("food_craving")).toBe("Món ăn");
    expect(pillarLabel("brand_story")).toBe("Câu chuyện nhà hàng");
    expect(pillarLabel(null)).toBe("");
  });

  it("tiến độ dựng theo từng chặng, không bịa phần trăm", () => {
    expect(renderProgress("queued")).toEqual({ step: 1, total: 4, label: "Đang chờ tới lượt dựng" });
    expect(renderProgress("rendering_review")).toEqual({ step: 2, total: 4, label: "Đang dựng bản đầy đủ" });
    expect(renderProgress("technical_qc")).toEqual({ step: 3, total: 4, label: "AI đang kiểm tra hình và tiếng" });
    expect(renderProgress("editorial_qc")).toEqual({ step: 4, total: 4, label: "AI đang xem lại nội dung" });
    // Video chỉ dựng một lần: không còn chặng "bản xem nhanh".
    expect(renderProgress("rendering_preview")).toBeNull();
    expect(renderProgress("approved")).toBeNull();
    expect(renderProgress(null)).toBeNull();
  });

  it("lý do ý tưởng chưa có kịch bản bằng lời thường, theo trạng thái API trả", () => {
    expect(ideaReason("proposed", false)).toBe("Chưa có kịch bản. Bấm “Viết kịch bản” để AI viết.");
    expect(ideaReason("scripting", false)).toBe("AI đang viết kịch bản cho ý tưởng này.");
    expect(ideaReason("rejected", false)).toBe("Ý tưởng này đã bị loại nên không viết kịch bản được.");
    expect(ideaReason("archived", false)).toBe("Ý tưởng này đã được cất đi.");
    expect(ideaReason("validated", false)).toBe("Ý tưởng này chưa có kịch bản.");
    expect(ideaReason("proposed", true)).toBeNull();
  });

  it("bắt từ cấm, không bắt câu tiếng Việt thường", () => {
    expect(
      findBannedWords("Kịch bản · Món cần xác nhận · Đang xử lý · Kết quả AI kiểm tra · Chữ mở đầu · clip_01.mp4")
    ).toEqual([]);
    expect(findBannedWords("Duyệt concept")).toEqual(["concept"]);
    expect(findBannedWords("Sửa claim")).toEqual(["claim"]);
    expect(findBannedWords("Mã tác vụ: 123")).toEqual(["mã tác vụ"]);
    expect(findBannedWords("Mã tiến trình: 123")).toEqual(["mã tác vụ"]);
    expect(findBannedWords("[text_overflow] chữ tràn")).toEqual(["[khoá]"]);
    expect(findBannedWords("3 trùng mã băm")).toEqual(["mã băm"]);
    expect(findBannedWords("Đánh chỉ mục tìm cảnh")).toEqual(["chỉ mục"]);
    expect(findBannedWords("Trùng tệp đã có · Chuẩn bị để tìm cảnh")).toEqual([]);
    expect(
      findBannedWords(
        "Job #1, QC, verdict, evidence, CSRF, cookie, .env, start-lan.ps1, 127.0.0.1, proxy, tunnel, SHA-256, vector, timeline, storyboard, Semantic, JSON"
      )
    ).toEqual([
      "job", "QC", "verdict", "evidence", "CSRF", "cookie", ".env", ".ps1", "127.0.0.1",
      "proxy", "tunnel", "SHA-256", "vector", "timeline", "storyboard", "Semantic", "JSON",
    ]);
  });

  it("lỗi sửa chữ của máy chủ: mỗi mã thành câu dùng từ trong bảng thuật ngữ", () => {
    const hookCodes = ["blank_hook", "hook_too_long", "hook_too_many_words"];
    const captionCodes = ["blank_caption", "caption_too_long"];
    const otherCodes = ["empty_edit", "undeclared_dish_name", "text_safe_zone", "text_timing"];
    const all = [...hookCodes, ...captionCodes, ...otherCodes];
    for (const code of all) {
      const err = Object.assign(new Error("Câu hook có 20 từ; Caption không được để trống."), { code });
      const { text, menuLink } = friendlyError(err, "dự phòng");
      expect(text, code).not.toBe("");
      expect(text, code).not.toBe("dự phòng");
      expect(text, code).not.toMatch(/hook|caption/i);
      expect(findBannedWords(text), code).toEqual([]);
      expect(menuLink).toBe(false);
    }
    for (const code of hookCodes) {
      expect(friendlyError(Object.assign(new Error("x"), { code }), "d").text).toContain("Chữ mở đầu");
    }
    for (const code of captionCodes) {
      expect(friendlyError(Object.assign(new Error("x"), { code }), "d").text).toContain("Chú thích");
    }
    expect(HOOK_MAX_WORDS).toBe(14);
    expect(friendlyError(Object.assign(new Error("x"), { code: "hook_too_many_words" }), "d").text).toContain("14 từ");
  });

  it("Báo sai: lời đọc đang làm và lý do quá dài có câu riêng, dễ hiểu", () => {
    const voice = friendlyError(Object.assign(new Error("x"), { code: "script_voiceover_pending" }), "d").text;
    expect(voice).toBe("Lời đọc của kịch bản này đang được làm; chờ xong rồi mới xoá.");
    const long = friendlyError(Object.assign(new Error("x"), { code: "feedback_reason_too_long" }), "d").text;
    expect(long).toBe("Lý do dài quá 1000 ký tự. Hãy viết ngắn lại.");
    expect(findBannedWords(voice + long)).toEqual([]);
  });

  it("mã lỗi trùng tên thuộc tính có sẵn của object (constructor, toString…) không bị coi là mã đã biết", () => {
    for (const code of ["constructor", "toString", "__proto__", "hasOwnProperty"]) {
      expect(friendlyError({ code }, "dự phòng"), code).toEqual({ text: "dự phòng", menuLink: false });
    }
  });

  it("lỗi máy chủ: mã đã biết thành câu dễ hiểu; chữ kỹ thuật thay bằng câu dự phòng", () => {
    const menu = Object.assign(new Error("Chưa có thực đơn đã duyệt ... POST /api/brand/menu"), {
      code: "brand_menu_missing",
    });
    expect(friendlyError(menu, "x")).toEqual({ text: MENU_MISSING_TEXT, menuLink: true });
    const review = Object.assign(new Error("Ý tưởng đang chờ người duyệt (concept-review/approve)"), {
      code: "concept_needs_review",
    });
    expect(friendlyError(review, "x").text).toBe(
      "Ý tưởng này cần bạn bấm “Đồng ý” ở khung “Cần bạn xác nhận” trước khi dựng."
    );
    expect(friendlyError(new Error("Không đủ tư liệu cảnh quay"), "x")).toEqual({
      text: "Không đủ tư liệu cảnh quay",
      menuLink: false,
    });
    expect(friendlyError(new Error("409: concept_needs_review: chờ duyệt"), "Dự phòng")).toEqual({
      text: "Dự phòng",
      menuLink: false,
    });
    expect(friendlyError("not an error", "Dự phòng").text).toBe("Dự phòng");
    expect(friendlyText("Chưa có thực đơn đã duyệt nên hệ thống không kiểm tra được", "x")).toEqual({
      text: MENU_MISSING_TEXT,
      menuLink: true,
    });
  });

  it("lỗi của việc đang xử lý: giữ câu tiếng Việt, thay câu kỹ thuật", () => {
    expect(friendlyJobError({ last_error: "không có clip nào có tên bắt đầu bằng 'xyz'" }, "x").text).toBe(
      "không có clip nào có tên bắt đầu bằng 'xyz'"
    );
    expect(friendlyJobError({ last_error: "concept_generate payload has an unknown pillar" }, "Dự phòng").text).toBe(
      "Dự phòng"
    );
    expect(friendlyJobError({ last_error: null }, "Dự phòng").text).toBe("Dự phòng");
  });

  it("định dạng thời gian", () => {
    expect(formatWait(45)).toBe("45 giây");
    expect(formatWait(65)).toBe("1 phút 05 giây");
    expect(formatClock(5000)).toBe("00:05");
    expect(formatClock(75000)).toBe("01:15");
    expect(formatSeconds(3500)).toBe("3,5 giây");
  });

  it("visibleText bỏ khối Nâng cao, đọc cả placeholder / title / aria-label", () => {
    const { container } = render(
      <div>
        Kịch bản
        <details data-advanced="">job 1</details>
        <input placeholder="timeline" />
        <button aria-label="Duyệt concept">x</button>
      </div>
    );
    expect(findBannedWords(visibleText(container))).toEqual(["concept", "timeline"]);
  });
});

describe("labels: kiểu video", () => {
  it("tên kiểu video lấy từ một chỗ; khoá lạ thì không hiện gì", () => {
    expect(formatLabel("fast_montage")).toBe("Nhanh dồn dập");
    expect(formatLabel("story")).toBe("Kể chuyện món");
    expect(formatLabel(null)).toBe("");
    expect(formatLabel("dance")).toBe("");
  });
});

describe("labels: câu của máy chủ", () => {
  it("câu máy chủ quen thuộc bằng tiếng Anh được đổi sang lời thường", () => {
    expect(friendlyText("no brand_story concept has enough eligible scenes (need 8); import or analyze more footage", "x").text).toBe(
      "Kho clip chưa đủ cảnh phù hợp để viết kịch bản. Nhập thêm clip hoặc chọn kiểu video khác."
    );
    expect(friendlyText("concept_generate payload has an unknown pillar", "Câu dự phòng").text).toBe("Câu dự phòng");
  });

  it("câu tiếng Việt của máy chủ (có số, có tên kiểu) đi qua nguyên vẹn", () => {
    for (const sentence of [
      "Clip mới chưa đủ cảnh để làm kiểu này (có 6, cần 8). Chọn Mới + cũ hoặc nhập thêm clip. Gợi ý kiểu khác: Kể chuyện món.",
      "Các clip đã chọn chưa đủ cảnh để làm kiểu này (có 3, cần 8). Chọn thêm clip.",
      "Chưa có ý tưởng nào theo kiểu “Nhanh dồn dập” tìm được đủ cảnh phù hợp (có 5, cần 16). Nhập hoặc phân tích thêm clip.",
      "Các clip đã chọn không còn dùng được (đã xoá hoặc chưa xử lý xong). Tạo ý tưởng mới và chọn lại clip.",
    ]) {
      expect(friendlyText(sentence, "x")).toEqual({ text: sentence, menuLink: false });
    }
  });
});

describe("labels: câu chờ tài khoản Claude", () => {
  it("đi qua nguyên vẹn, không bị thay bằng câu dự phòng", () => {
    for (const sentence of [
      "Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.",
      "Claude chưa đăng nhập (có thể đang đổi tài khoản). Hệ thống sẽ tự thử lại sau ít phút.",
      "Đã chờ tài khoản Claude quá 24 giờ mà vẫn chưa dùng được nên đã dừng. Đổi sang tài khoản Claude còn lượt rồi bấm Thử lại.",
    ]) {
      expect(friendlyText(sentence, "x")).toEqual({ text: sentence, menuLink: false });
    }
  });
});

describe("labels: phần của video", () => {
  it("mọi vai trò của beat có nhãn tiếng Việt, không chữ kỹ thuật", () => {
    const roles = [
      "hook",
      "preparation",
      "food",
      "experience",
      "interaction",
      "cultural_hook",
      "table",
      "resolution",
      "item",
      "detail",
      "process",
      "arrival",
      "ambience",
      "reaction",
      "cta",
    ];
    for (const role of roles) {
      const label = BEAT_ROLE_LABELS[role];
      expect(label, role).toBeTruthy();
      expect(findBannedWords(label), role).toEqual([]);
    }
    expect(BEAT_ROLE_LABELS.hook).toBe("Mở đầu");
    expect(BEAT_ROLE_LABELS.cta).toBe("Kêu gọi");
  });
});

describe("labels: chữ kỹ thuật lọt vào ý tưởng và thẻ clip (D1)", () => {
  const RAW =
    "Kể bằng hình và chữ, tắt hoàn toàn âm thanh gốc (keep_source_audio=false), có thể không nhạc. " +
    "Hook (0–2s): cận đĩa chả cá. Cultural_hook (0–3s): cảnh lối vào. Table (3–24s): bàn đã bày sẵn. " +
    "Item 1: một món kho. Giữ âm thanh gốc (keep_source_audio=true).";

  it("humanizeIdeaText bỏ keep_source_audio và đổi tên phần video sang tiếng Việt", () => {
    const out = humanizeIdeaText(RAW);
    expect(out).not.toMatch(TECHNICAL_CODE);
    expect(out).not.toContain("keep_source_audio");
    expect(out).toContain("tắt hoàn toàn âm thanh gốc, có thể không nhạc.");
    expect(out).toContain("Mở đầu (0–2 giây): cận đĩa chả cá.");
    expect(out).toContain("Chuyện văn hoá (0–3 giây): cảnh lối vào.");
    expect(out).toContain("Bày mâm (3–24 giây): bàn đã bày sẵn.");
    expect(out).toContain("Món 1: một món kho.");
    expect(out).toContain("Giữ âm thanh gốc.");
  });

  it("humanizeIdeaText giữ nguyên câu thường và chữ Hook đứng một mình", () => {
    const plain = "Hook mạnh ở đầu, cận cảnh món ăn nóng hổi.";
    expect(humanizeIdeaText(plain)).toBe(plain);
    expect(humanizeIdeaText("")).toBe("");
  });

  it("humanizeIdeaText không để lọt mã snake_case lạ: bỏ dấu gạch dưới", () => {
    expect(humanizeIdeaText("Cảnh food_close_up rõ nét")).toBe("Cảnh food close up rõ nét");
    expect(humanizeIdeaText("Cảnh table_setting")).not.toMatch(TECHNICAL_CODE);
  });

  it("platformLabel và sourceQualityLabel: nhãn Việt, không bao giờ trả mã thô", () => {
    expect(platformLabel("tiktok")).toBe("TikTok");
    expect(platformLabel("manual")).toBe("Tải lên thủ công");
    expect(platformLabel("something_new")).toBe("Nguồn khác");
    expect(sourceQualityLabel("original")).toBe("Bản gốc");
    expect(sourceQualityLabel("platform_ok")).toBe("Bản tải từ mạng, đủ nét");
    expect(sourceQualityLabel("platform_low")).toBe("Bản tải từ mạng, kém nét");
    expect(sourceQualityLabel("unknown")).toBe("Chưa rõ");
    expect(sourceQualityLabel("1080p")).toBe("Chưa rõ");
    for (const key of ["original", "platform_ok", "platform_low", "unknown", "x_y"]) {
      expect(sourceQualityLabel(key)).not.toMatch(TECHNICAL_CODE);
    }
  });
});
