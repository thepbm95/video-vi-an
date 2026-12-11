import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { makeEditorTimeline, transitionRulesFixture } from "./editorFixtures";
import { useTimelineEditor } from "./useTimelineEditor";

const setup = (flagged: number[] = []) =>
  renderHook(() => useTimelineEditor(makeEditorTimeline(), { rules: transitionRulesFixture, flagged }));

describe("useTimelineEditor", () => {
  it("guideStep is 3 once a build exists and nothing is pending", () => {
    const { result } = renderHook(() =>
      useTimelineEditor(makeEditorTimeline(), { rules: transitionRulesFixture, flagged: [] }, true)
    );
    expect(result.current.guideStep).toBe(3);
  });

  it("starts with every scene unseen and nothing to send", () => {
    const { result } = setup([1]);
    expect(result.current.scenes).toHaveLength(4);
    expect(result.current.pending.total).toBe(0);
    expect(result.current.sendLabel).toBe("Gửi AI sửa");
    expect(result.current.guideStep).toBe(1);
    expect(result.current.strong).toMatchObject({ used: 2, max: 2 });
  });

  it("verdict changes move the counter, the summary and the payload", () => {
    const { result } = setup();
    act(() => result.current.actions.setVerdict(1, "doi", ["sai_mon"]));
    act(() => result.current.actions.setNote(1, "Cảnh này hơi tối"));
    expect(result.current.pending.sceneChanges).toBe(1);
    expect(result.current.sendLabel).toBe("Gửi AI sửa (2)");
    expect(result.current.summary).toBe("1 cảnh cần đổi hoặc bỏ, 1 góp ý cho cảnh");
    expect(result.current.batch().scene_reviews).toEqual([
      { clip_index: 1, verdict: "doi", reason_codes: ["sai_mon"], note: "Cảnh này hơi tối" },
    ]);
  });

  it("filters and selection follow the actions", () => {
    const { result } = setup([2]);
    act(() => result.current.actions.setOnlyNeedsReview(true));
    expect(result.current.visible).toEqual([0, 2]);
    act(() => result.current.actions.next());
    expect(result.current.selected).toBe(2);
    act(() => result.current.actions.previous());
    expect(result.current.selected).toBe(2); // scene 0 is no longer shown by the filter
    act(() => result.current.actions.setPart(null));
    expect(result.current.parts[0].label).toBe("Tất cả");
  });

  it("previews a transition without changing the state", () => {
    const { result } = setup();
    expect(result.current.previewTransition(0, "spin")).toEqual({ used: 3, max: 2, exceedsLimit: true });
    expect(result.current.pending.transitions).toBe(0);
    act(() => result.current.actions.setTransition(0, "spin"));
    expect(result.current.strong?.overLimit).toBe(true);
  });

  it("the action functions keep the same identity across renders", () => {
    const { result, rerender } = setup();
    const before = result.current.actions;
    act(() => result.current.actions.setVerdict(1, "doi"));
    rerender();
    expect(result.current.actions).toBe(before);
    expect(result.current.guideStep).toBe(2);
  });

  it("setMarkText edits the note of a timed mark and keeps its scene", () => {
    const { result } = setup();
    act(() => result.current.actions.addMark(4200, "tối"));
    act(() => result.current.actions.setMarkText(0, "Tối quá"));
    expect(result.current.state.marks).toEqual([{ at_ms: 4200, clip_index: 1, text: "Tối quá" }]);
    expect(result.current.pending.marks).toBe(1);
  });

  it("transitionsApplied sends the pending transitions to 0 and keeps the new values", () => {
    const { result } = setup();
    act(() => result.current.actions.setTransition(0, "slide"));
    expect(result.current.pending.transitions).toBe(1);
    act(() => result.current.actions.transitionsApplied());
    expect(result.current.pending.transitions).toBe(0);
    expect(result.current.scenes[0].transitionOut).toBe("slide");
  });

  it("serverNormalized replaces the transitions; markSent moves the guide to step 2", () => {
    const { result } = setup();
    act(() => result.current.actions.setTransition(0, "spin"));
    const answer = makeEditorTimeline();
    act(() => result.current.actions.serverNormalized(answer));
    expect(result.current.pending.transitions).toBe(0);
    act(() => result.current.actions.markSent());
    expect(result.current.guideStep).toBe(2);
  });
});
