import { describe, expect, it } from "vitest";
import { createHref, createQueryParams, parseCreateQuery, reachableSteps, resolveStep } from "./createUrl";

const q = (search: string) => parseCreateQuery(new URLSearchParams(search));

describe("createUrl: bước nằm trên đường dẫn, tải lại vẫn đúng bước", () => {
  it("đọc query, bỏ giá trị rỗng và bước lạ", () => {
    expect(q("?step=ideas&job=job-1&concept=&timeline=")).toEqual({
      step: "ideas",
      job: "job-1",
      concept: null,
      timeline: null,
    });
    expect(q("?step=xyz").step).toBeNull();
  });

  it("chọn bước: kịch bản theo trạng thái video, ý tưởng khi có việc đang chạy, mặc định là mô tả", () => {
    expect(resolveStep(q(""), null)).toBe("describe");
    expect(resolveStep(q("?job=job-1"), null)).toBe("ideas");
    expect(resolveStep(q("?step=ideas"), null)).toBe("ideas");
    expect(resolveStep(q("?timeline=tl-1"), null)).toBe("script");
    expect(resolveStep(q("?timeline=tl-1"), "awaiting_human_review")).toBe("render");
    expect(resolveStep(q("?timeline=tl-1&step=script"), "approved")).toBe("script");
    expect(resolveStep(q("?timeline=tl-1&step=render"), null)).toBe("render");
    expect(resolveStep(q("?step=script"), null)).toBe("describe");
  });

  it("bước ① / ② ghi rõ trên đường dẫn thì được tôn trọng kể cả khi đã có kịch bản (thanh bước quay lại được)", () => {
    expect(resolveStep(q("?timeline=tl-1&step=ideas"), "approved")).toBe("ideas");
    expect(resolveStep(q("?timeline=tl-1&step=describe"), null)).toBe("describe");
    expect(reachableSteps(q("?timeline=tl-1&step=describe"), null)).toEqual(["describe", "ideas", "script"]);
  });

  it("bước đã qua bấm lại được; bước ④ chỉ khi đã có video hoặc vừa gửi dựng", () => {
    expect(reachableSteps(q(""), null)).toEqual(["describe", "ideas"]);
    expect(reachableSteps(q("?timeline=tl-1"), null)).toEqual(["describe", "ideas", "script"]);
    expect(reachableSteps(q("?timeline=tl-1"), "failed")).toEqual(["describe", "ideas", "script", "render"]);
    expect(reachableSteps(q("?timeline=tl-1&step=render&job=j"), null)).toEqual([
      "describe",
      "ideas",
      "script",
      "render",
    ]);
  });

  it("ghi query theo thứ tự cố định", () => {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(createQueryParams({ timeline: "tl-1", step: "render", job: "j-2" }))) {
      if (v) params.set(k, v);
    }
    expect(params.toString()).toBe("step=render&job=j-2&timeline=tl-1");
  });

  it("createHref: đường dẫn Tạo video từ các nơi khác, chỉ giữ giá trị có thật", () => {
    expect(createHref({ timeline: "tl-1", step: "script" })).toBe("/?step=script&timeline=tl-1");
    expect(createHref({ step: "ideas", job: "job 9", concept: "c-1" })).toBe("/?step=ideas&job=job+9&concept=c-1");
    expect(createHref({})).toBe("/");
  });
});
