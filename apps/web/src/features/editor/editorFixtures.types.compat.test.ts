import { describe, expect, it } from "vitest";
import type { components } from "@/lib/generated";
import type { FeedbackEvent, Placement, ReviseBatchIn } from "./editorFixtures.types";
import { feedbackEventSample, makePlacement, makeReviseBatch } from "./editorFixtures";
import { toWireBatch } from "./footer/reviseApi";

type Gen = components["schemas"];
type Same<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;

/**
 * Các kiểu viết tay của màn biên tập khớp `generated.ts` (U13): lệch thì tsc không biên dịch được (ở `tsc --noEmit`, không cần chạy).
 * Bộ giả của test dùng đúng các kiểu này, nên bộ giả không thể lệch API thật mà không bị bắt ở đây.
 */
const placementMatches: Same<Placement, Gen["Placement"]> = true;
const eventFitsApi = (event: FeedbackEvent): Gen["FeedbackEventOut"] => event;
const batchFitsApi = (batch: ReviseBatchIn): Gen["ReviseBatchIn"] => toWireBatch(batch);

describe("kiểu viết tay khớp generated.ts", () => {
  it("Placement, sự kiện góp ý và gói góp ý gom đều gán được cho kiểu của máy chủ", () => {
    expect(placementMatches).toBe(true);
    expect(eventFitsApi(feedbackEventSample[0]).id).toBe(feedbackEventSample[0].id);
    expect(batchFitsApi(makeReviseBatch()).scene_reviews).toBeDefined();
    expect(makePlacement().scale).toBeGreaterThan(0);
  });
});
