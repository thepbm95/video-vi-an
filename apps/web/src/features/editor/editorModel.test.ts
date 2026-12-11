import { describe, expect, it } from "vitest";
import { findBannedWords } from "@/lib/labels";
import { makeEditorTimeline, makeLegacyEditorTimeline, transitionRulesFixture } from "./editorFixtures";
import {
  PENDING_LABELS,
  REASON_LABELS,
  VERDICT_LABELS,
  clipIndexAtMs,
  createEditorState,
  detailTransitions,
  editorReducer,
  guideStep,
  isVisible,
  partList,
  pendingCounts,
  pendingSummary,
  previewTransition,
  reviewCounts,
  sceneViews,
  sendLabel,
  strongTransitionStatus,
  toReviseBatch,
  visibleIndexes,
  type EditorAction,
  type EditorState,
} from "./editorModel";

const rules = transitionRulesFixture;
const fresh = (flagged: number[] = []): EditorState =>
  createEditorState(makeEditorTimeline(), { rules, flagged });
const run = (state: EditorState, ...actions: EditorAction[]): EditorState => actions.reduce(editorReducer, state);

describe("createEditorState", () => {
  it("reads the clips, parts and original texts; every scene starts unseen", () => {
    const state = fresh();
    expect(state.clips).toHaveLength(4);
    expect(sceneViews(state).map((scene) => scene.verdict)).toEqual(["chua", "chua", "chua", "chua"]);
    expect(state.selectedIndex).toBe(0);
    expect(pendingCounts(state).total).toBe(0);
  });

  it("works on a legacy timeline (no phase B keys) and on a timeline with no clips", () => {
    expect(createEditorState(makeLegacyEditorTimeline(), { rules }).clips).toHaveLength(4);
    const empty = makeEditorTimeline();
    empty.data.tracks.video = [];
    const state = createEditorState(empty, { rules });
    expect(sceneViews(state)).toEqual([]);
    expect(visibleIndexes(state)).toEqual([]);
    expect(editorReducer(state, { type: "selectNeighbor", delta: 1 }).selectedIndex).toBe(0);
  });

  it("does not mutate the timeline it was built from", () => {
    const detail = makeEditorTimeline();
    const before = JSON.stringify(detail);
    run(createEditorState(detail, { rules }), { type: "setTransition", index: 0, transition: "spin" });
    expect(JSON.stringify(detail)).toBe(before);
  });
});

describe("verdict", () => {
  it("sets a verdict with reasons and counts a change", () => {
    const state = run(fresh(), { type: "setVerdict", index: 1, verdict: "doi", reasonCodes: ["sai_mon"] });
    expect(sceneViews(state)[1]).toMatchObject({ verdict: "doi", reasonCodes: ["sai_mon"] });
    expect(pendingCounts(state).sceneChanges).toBe(1);
  });

  it("counts a dropped scene like a changed one, and a kept scene as no change", () => {
    const state = run(
      fresh(),
      { type: "setVerdict", index: 0, verdict: "bo" },
      { type: "setVerdict", index: 1, verdict: "hop" }
    );
    expect(pendingCounts(state).sceneChanges).toBe(1);
  });

  it("clears the reasons when a scene is kept, but keeps its note", () => {
    const state = run(
      fresh(),
      { type: "setVerdict", index: 1, verdict: "doi", reasonCodes: ["sai_mon", "khac"] },
      { type: "setNote", index: 1, note: "Cảnh này hơi tối" },
      { type: "setVerdict", index: 1, verdict: "hop" }
    );
    expect(sceneViews(state)[1]).toMatchObject({ verdict: "hop", reasonCodes: [], note: "Cảnh này hơi tối" });
  });

  it("toggles a reason chip on and off, without duplicates", () => {
    const base = run(fresh(), { type: "setVerdict", index: 2, verdict: "doi" });
    const on = run(base, { type: "toggleReason", index: 2, code: "mo_rung" }, { type: "toggleReason", index: 2, code: "khac" });
    expect(sceneViews(on)[2].reasonCodes).toEqual(["mo_rung", "khac"]);
    const off = run(on, { type: "toggleReason", index: 2, code: "mo_rung" });
    expect(sceneViews(off)[2].reasonCodes).toEqual(["khac"]);
  });

  it("ignores an index that is not a scene", () => {
    const state = fresh();
    expect(editorReducer(state, { type: "setVerdict", index: 9, verdict: "doi" })).toBe(state);
    expect(editorReducer(state, { type: "setVerdict", index: -1, verdict: "doi" })).toBe(state);
  });

  it("approveRemaining marks every unseen scene as kept and leaves the others", () => {
    const state = run(
      fresh([1]),
      { type: "setVerdict", index: 2, verdict: "doi" },
      { type: "approveRemaining" }
    );
    expect(sceneViews(state).map((scene) => scene.verdict)).toEqual(["hop", "hop", "doi", "hop"]);
  });

  it("approveRemaining stays inside the chosen part", () => {
    const state = run(fresh(), { type: "setPart", part: 0 }, { type: "approveRemaining" });
    expect(sceneViews(state).map((scene) => scene.verdict)).toEqual(["hop", "chua", "chua", "chua"]);
  });
});

describe("needs review and filters", () => {
  it("a flagged scene needs review until it has a verdict", () => {
    const state = fresh([1, 3]);
    expect(sceneViews(state).filter((scene) => scene.needsReview).map((scene) => scene.index)).toEqual([1, 3]);
    const seen = run(state, { type: "setVerdict", index: 1, verdict: "hop" });
    expect(sceneViews(seen).filter((scene) => scene.needsReview).map((scene) => scene.index)).toEqual([3]);
  });

  it("ignores flagged indexes that are not scenes", () => {
    expect(sceneViews(fresh([1, 9, -2])).filter((scene) => scene.flagged).map((scene) => scene.index)).toEqual([1]);
  });

  it("the 'only what needs a look' filter keeps the scenes that still need a look and the selected one", () => {
    const state = run(
      fresh([2, 3]),
      { type: "setOnlyNeedsReview", on: true },
      { type: "setVerdict", index: 3, verdict: "bo" }
    );
    expect(visibleIndexes(state)).toEqual([0, 2]); // 0 is selected, 2 still needs a look, 3 was marked so it left
    expect(isVisible(state, 1)).toBe(false);
    const moved = run(state, { type: "select", index: 1 });
    expect(visibleIndexes(moved)).toEqual([1, 2]);
  });

  it("with the filter off every scene shows", () => {
    expect(visibleIndexes(fresh([2]))).toEqual([0, 1, 2, 3]);
  });

  it("splits the video into parts by plan beat; one entry per beat, with unseen counts", () => {
    const parts = partList(fresh());
    expect(parts[0]).toMatchObject({ part: null, label: "Tất cả", total: 4, left: 4, review: 0 });
    expect(parts.slice(1).map((part) => part.label)).toEqual(["Mở đầu", "Món ăn", "Món ăn 2", "Kêu gọi"]);
    expect(parts.slice(1).map((part) => part.total)).toEqual([1, 1, 1, 1]);
    const state = run(fresh(), { type: "setVerdict", index: 0, verdict: "hop" });
    expect(partList(state)[1].left).toBe(0);
    expect(partList(state)[0].left).toBe(3);
  });

  it("a part filter shows only its scenes; null shows all", () => {
    const state = run(fresh(), { type: "setPart", part: 1 });
    expect(visibleIndexes(state)).toEqual([1]);
    expect(state.selectedIndex).toBe(1); // the selection follows into the part
    expect(visibleIndexes(run(state, { type: "setPart", part: null }))).toEqual([0, 1, 2, 3]);
  });

  it("scenes that no plan beat names go to the 'other part' entry", () => {
    const detail = makeEditorTimeline();
    detail.validation_report = { beats: [] };
    const state = createEditorState(detail, { rules });
    const parts = partList(state);
    expect(parts.map((part) => part.label)).toEqual(["Tất cả", "Phần khác"]);
    expect(visibleIndexes(run(state, { type: "setPart", part: parts[1].part }))).toEqual([0, 1, 2, 3]);
  });
});

describe("U-state: the part badge, the filter count and 'approve the rest' read one count", () => {
  it("a part is done only when every scene of it was marked, not merely when nothing is flagged", () => {
    const fresh0 = partList(fresh());
    expect(fresh0.map((part) => part.done)).toEqual([false, false, false, false, false]);
    const flagged = partList(fresh([1]));
    expect(flagged.map((part) => part.done)).toEqual([false, false, false, false, false]);
    const marked = run(fresh([1]), { type: "setVerdict", index: 0, verdict: "hop" });
    expect(partList(marked).map((part) => part.done)).toEqual([false, true, false, false, false]);
  });

  it("every scene marked makes every part and 'all' done; left and review are then 0", () => {
    const state = run(fresh([1, 2]), { type: "approveRemaining" });
    for (const part of partList(state)) expect(part).toMatchObject({ done: true, left: 0, review: 0 });
  });

  it("a part with no scene is never done", () => {
    expect(partList(fresh())[0].total).toBeGreaterThan(0);
    const empty = makeEditorTimeline();
    empty.data.tracks.video = [];
    expect(partList(createEditorState(empty, { rules }))[0]).toMatchObject({ total: 0, left: 0, done: false });
  });

  it("review is always at most left in every part, and a part with left 0 has review 0", () => {
    let state = fresh([0, 1, 2, 3]);
    for (const action of [
      { type: "setVerdict", index: 1, verdict: "doi" },
      { type: "setVerdict", index: 0, verdict: "bo" },
      { type: "setVerdict", index: 1, verdict: "chua" },
    ] as EditorAction[]) {
      state = run(state, action);
      for (const part of partList(state)) {
        expect(part.review).toBeLessThanOrEqual(part.left);
        expect(part.done).toBe(part.left === 0 && part.total > 0);
      }
    }
  });
});

describe("one definition of 'needs a look' (U23-fix)", () => {
  const partSum = (state: EditorState): number =>
    partList(state)
      .slice(1)
      .reduce((sum, part) => sum + part.review, 0);

  it("counts scenes the AI flagged that the owner has not marked, in total and per part", () => {
    const state = fresh([1, 3]);
    expect(reviewCounts(state).total).toBe(2);
    expect(partList(state).map((part) => part.review)).toEqual([2, 0, 1, 0, 1]);
  });

  it("a scene the AI did not flag never counts, even while unseen", () => {
    expect(reviewCounts(fresh()).total).toBe(0);
    expect(partList(fresh()).map((part) => part.review)).toEqual([0, 0, 0, 0, 0]);
  });

  it("marking keep, swap or drop takes the scene out of the group; undoing brings it back", () => {
    let state = fresh([0, 1, 2]);
    for (const verdict of ["hop", "doi", "bo"] as const) {
      const before = reviewCounts(state).total;
      state = run(state, { type: "setVerdict", index: before - 1, verdict });
      expect(reviewCounts(state).total).toBe(before - 1);
    }
    expect(reviewCounts(state).total).toBe(0);
    state = run(state, { type: "setVerdict", index: 0, verdict: "chua" });
    expect(reviewCounts(state).total).toBe(1);
  });

  it("the filter lists exactly the scenes that need a look (plus the selected one)", () => {
    const state = run(fresh([1, 2, 3]), { type: "setOnlyNeedsReview", on: true }, { type: "setVerdict", index: 2, verdict: "hop" });
    expect(sceneViews(state).filter((scene) => scene.needsReview).map((scene) => scene.index)).toEqual([1, 3]);
    expect(visibleIndexes(state)).toEqual([0, 1, 3]);
  });

  it("the part badges add up to the filter count in every state", () => {
    const states: EditorState[] = [];
    let state = fresh([0, 1, 2, 3]);
    states.push(state);
    for (const action of [
      { type: "setVerdict", index: 1, verdict: "hop" },
      { type: "setVerdict", index: 2, verdict: "doi" },
      { type: "setPart", part: 2 },
      { type: "setOnlyNeedsReview", on: true },
      { type: "select", index: 3 },
      { type: "setVerdict", index: 3, verdict: "bo" },
      { type: "setVerdict", index: 3, verdict: "chua" },
      { type: "setPart", part: null },
      { type: "approveRemaining" },
    ] as EditorAction[]) {
      state = run(state, action);
      states.push(state);
    }
    states.push(fresh(), fresh([2]));
    for (const each of states) {
      expect(partSum(each)).toBe(reviewCounts(each).total);
      expect(partList(each)[0].review).toBe(reviewCounts(each).total);
    }
  });

  it("the badges still add up when scenes sit in the 'other part' entry", () => {
    const detail = makeEditorTimeline();
    detail.validation_report = { beats: [] };
    const state = createEditorState(detail, { rules, flagged: [1, 2] });
    expect(partList(state).map((part) => part.label)).toEqual(["Tất cả", "Phần khác"]);
    expect(partSum(state)).toBe(2);
    expect(reviewCounts(state).total).toBe(2);
  });
});

describe("selection", () => {
  it("moves to the next and previous visible scene and stops at the ends", () => {
    let state = fresh();
    state = run(state, { type: "selectNeighbor", delta: 1 });
    expect(state.selectedIndex).toBe(1);
    state = run(state, { type: "selectNeighbor", delta: -1 }, { type: "selectNeighbor", delta: -1 });
    expect(state.selectedIndex).toBe(0);
    state = run(state, { type: "select", index: 3 }, { type: "selectNeighbor", delta: 1 });
    expect(state.selectedIndex).toBe(3);
  });

  it("skips scenes hidden by the filter", () => {
    const state = run(fresh([2]), { type: "setOnlyNeedsReview", on: true });
    expect(run(state, { type: "selectNeighbor", delta: 1 }).selectedIndex).toBe(2);
  });

  it("select ignores an index that is not a scene", () => {
    const state = fresh();
    expect(editorReducer(state, { type: "select", index: 12 }).selectedIndex).toBe(0);
  });
});

describe("strong transition rule (server owns it)", () => {
  it("counts strong transitions from the rules it is given, never counting the last clip", () => {
    // fixture: dissolve (soft), zoom, whip (strong), cut (last)
    expect(strongTransitionStatus(fresh())).toEqual({ used: 2, max: 2, atLimit: true, overLimit: false });
  });

  it("has no opinion without rules: no count, no warning", () => {
    const state = createEditorState(makeEditorTimeline(), { rules: null });
    expect(strongTransitionStatus(state)).toBeNull();
    expect(previewTransition(state, 0, "spin")).toBeNull();
    expect(editorReducer(state, { type: "setTransition", index: 0, transition: "spin" }).transitionEdits[0]).toBe("spin");
  });

  it("follows other rules (the list and the limit are data, not constants)", () => {
    const strict = createEditorState(makeEditorTimeline(), { rules: { softTransitions: ["cut", "dissolve", "zoom"], maxStrong: 1 } });
    expect(strongTransitionStatus(strict)).toMatchObject({ used: 1, max: 1 });
    const loose = createEditorState(makeEditorTimeline(), { rules: { softTransitions: ["cut"], maxStrong: 5 } });
    expect(strongTransitionStatus(loose)).toMatchObject({ used: 3, max: 5, atLimit: false });
  });

  it("previews a change without applying it: a third strong transition is over the limit", () => {
    const state = fresh();
    expect(previewTransition(state, 0, "spin")).toEqual({ used: 3, max: 2, exceedsLimit: true });
    expect(state.transitionEdits).toEqual({});
  });

  it("previews a change to a soft transition as one strong fewer", () => {
    expect(previewTransition(fresh(), 1, "dissolve")).toEqual({ used: 1, max: 2, exceedsLimit: false });
  });

  it("previews swapping one strong for another as no change in count", () => {
    expect(previewTransition(fresh(), 1, "spin")).toEqual({ used: 2, max: 2, exceedsLimit: false });
  });

  it("applies a change in the model (the server may then correct it) and counts it as pending", () => {
    const state = run(fresh(), { type: "setTransition", index: 0, transition: "spin" });
    expect(sceneViews(state)[0]).toMatchObject({ transitionOut: "spin", transitionChanged: true });
    expect(strongTransitionStatus(state)).toMatchObject({ used: 3, overLimit: true });
    expect(pendingCounts(state).transitions).toBe(1);
  });

  it("choosing the original value again removes the pending change", () => {
    const state = run(
      fresh(),
      { type: "setTransition", index: 0, transition: "spin" },
      { type: "setTransition", index: 0, transition: "dissolve" }
    );
    expect(state.transitionEdits).toEqual({});
    expect(pendingCounts(state).transitions).toBe(0);
  });

  it("transitionsApplied: the PATCH applied them, so the model keeps the values and the pending count goes to 0", () => {
    const edited = run(
      fresh(),
      { type: "setVerdict", index: 1, verdict: "doi" },
      { type: "setTransition", index: 0, transition: "slide" },
      { type: "setTransition", index: 1, transition: "spin" }
    );
    expect(pendingCounts(edited).transitions).toBe(2);
    const next = editorReducer(edited, { type: "transitionsApplied" });
    expect(next.transitionEdits).toEqual({});
    expect(pendingCounts(next).transitions).toBe(0);
    expect(sceneViews(next)[0]).toMatchObject({ transitionOut: "slide", transitionChanged: false });
    expect(sceneViews(next)[1]).toMatchObject({ transitionOut: "spin", transitionChanged: false, verdict: "doi" });
    expect(pendingCounts(next).sceneChanges).toBe(1);
  });

  it("transitionsApplied with nothing pending returns the same state", () => {
    const state = fresh();
    expect(editorReducer(state, { type: "transitionsApplied" })).toBe(state);
  });

  it("the last clip has no transition to change", () => {
    const state = fresh();
    expect(editorReducer(state, { type: "setTransition", index: 3, transition: "spin" })).toBe(state);
    expect(previewTransition(state, 3, "spin")).toBeNull();
  });

  it("serverNormalized replaces the transitions with the server's answer and keeps the rest", () => {
    const edited = run(
      fresh(),
      { type: "setVerdict", index: 1, verdict: "doi" },
      { type: "setTransition", index: 0, transition: "spin" }
    );
    const answer = makeEditorTimeline();
    answer.data.tracks.video[0] = { ...answer.data.tracks.video[0], transition_out: "fade_black" };
    const next = editorReducer(edited, { type: "serverNormalized", detail: answer });
    expect(next.transitionEdits).toEqual({});
    expect(sceneViews(next)[0]).toMatchObject({ transitionOut: "fade_black", transitionChanged: false });
    expect(sceneViews(next)[1].verdict).toBe("doi");
  });
});

describe("transitionsApplied: the server's answer after set_transition", () => {
  it("marks every transition that now differs from the start of the session, the softened one included", () => {
    const answer = makeEditorTimeline();
    answer.data.tracks.video[0] = { ...answer.data.tracks.video[0], transition_out: "spin" };
    answer.data.tracks.video[2] = { ...answer.data.tracks.video[2], transition_out: "dissolve" };
    const next = editorReducer(run(fresh(), { type: "setVerdict", index: 1, verdict: "doi" }), { type: "transitionsApplied", detail: answer });
    expect(next.transitionEdits).toEqual({ 0: "spin", 2: "dissolve" });
    expect(sceneViews(next)[0]).toMatchObject({ transitionOut: "spin", transitionChanged: true });
    expect(sceneViews(next)[2]).toMatchObject({ transitionOut: "dissolve", transitionChanged: true });
    expect(sceneViews(next)[1].verdict).toBe("doi");
    expect(pendingCounts(next).transitions).toBe(2);
  });

  it("an answer that puts the originals back clears the marks (undo)", () => {
    const changed = makeEditorTimeline();
    changed.data.tracks.video[0] = { ...changed.data.tracks.video[0], transition_out: "spin" };
    const edited = editorReducer(fresh(), { type: "transitionsApplied", detail: changed });
    expect(pendingCounts(edited).transitions).toBe(1);
    const undone = editorReducer(edited, { type: "transitionsApplied", detail: makeEditorTimeline() });
    expect(undone.transitionEdits).toEqual({});
    expect(pendingCounts(undone).transitions).toBe(0);
  });

  it("a different number of scenes falls back to serverNormalized", () => {
    const shorter = makeEditorTimeline();
    shorter.data.tracks.video = shorter.data.tracks.video.slice(0, 3);
    const next = editorReducer(fresh(), { type: "transitionsApplied", detail: shorter });
    expect(next.clips).toHaveLength(3);
    expect(next.transitionEdits).toEqual({});
  });

  it("detailTransitions lists transition_out of every scene in order", () => {
    expect(detailTransitions(makeEditorTimeline())).toEqual(["dissolve", "zoom", "whip", "cut"]);
  });
});

describe("text edits, marks, notes", () => {
  it("records a text edit and drops it when the text goes back to the original", () => {
    const edited = run(fresh(), { type: "setTextEdit", overlayIndex: 1, text: "Nóng hổi, thơm lừng" });
    expect(pendingCounts(edited).textEdits).toBe(1);
    const reverted = run(edited, { type: "setTextEdit", overlayIndex: 1, text: "Nóng hổi từng thìa" });
    expect(pendingCounts(reverted).textEdits).toBe(0);
  });

  it("ignores a text edit for a line that does not exist", () => {
    const state = fresh();
    expect(editorReducer(state, { type: "setTextEdit", overlayIndex: 9, text: "x" })).toBe(state);
  });

  it("adds a timed mark on the scene playing at that time and removes it by position", () => {
    // clips start at 0, 3000, 6500, 9500
    let state = run(fresh(), { type: "addMark", atMs: 4200, text: "  Đoạn này hơi tối  " });
    expect(state.marks).toEqual([{ at_ms: 4200, clip_index: 1, text: "Đoạn này hơi tối" }]);
    state = run(state, { type: "addMark", atMs: 100, text: "Mở đầu chậm" });
    expect(state.marks.map((mark) => mark.clip_index)).toEqual([1, 0]);
    expect(pendingCounts(state).marks).toBe(2);
    state = run(state, { type: "removeMark", position: 0 });
    expect(state.marks).toEqual([{ at_ms: 100, clip_index: 0, text: "Mở đầu chậm" }]);
  });

  it("setMarkText edits the note of a mark, keeps the time and scene, ignores blank text and bad positions", () => {
    let state = run(fresh(), { type: "addMark", atMs: 4200, text: "tối" });
    state = run(state, { type: "setMarkText", position: 0, text: "  Đoạn này tối quá " });
    expect(state.marks).toEqual([{ at_ms: 4200, clip_index: 1, text: "Đoạn này tối quá" }]);
    expect(editorReducer(state, { type: "setMarkText", position: 0, text: "   " })).toBe(state);
    expect(editorReducer(state, { type: "setMarkText", position: 3, text: "x" })).toBe(state);
    expect(editorReducer(state, { type: "setMarkText", position: -1, text: "x" })).toBe(state);
  });

  it("ignores an empty mark", () => {
    const state = fresh();
    expect(editorReducer(state, { type: "addMark", atMs: 100, text: "   " })).toBe(state);
  });

  it("finds the scene at a time: edges, the end and out of range", () => {
    const { clips } = fresh();
    expect(clipIndexAtMs(clips, 0)).toBe(0);
    expect(clipIndexAtMs(clips, 2999)).toBe(0);
    expect(clipIndexAtMs(clips, 3000)).toBe(1);
    expect(clipIndexAtMs(clips, 99_000)).toBe(3);
    expect(clipIndexAtMs(clips, -5)).toBe(0);
    expect(clipIndexAtMs([], 100)).toBe(0);
  });

  it("counts a scene note only when it has words; a whole-video note counts once", () => {
    const state = run(
      fresh(),
      { type: "setNote", index: 0, note: "vòng to hơn" },
      { type: "setNote", index: 1, note: "   " },
      { type: "setWholeNote", note: "Nhịp hơi chậm" }
    );
    expect(pendingCounts(state)).toMatchObject({ sceneNotes: 1, wholeNote: 1 });
  });

  it("counts effects and scenes added by hand", () => {
    const state = run(fresh(), { type: "noteEffectEdit", key: "1:sticker" }, { type: "noteEffectEdit", key: "1:sticker" }, { type: "noteSceneAdded", sceneId: "abc" });
    expect(pendingCounts(state)).toMatchObject({ effects: 1, addedScenes: 1 });
  });
});

describe("pending counter", () => {
  const busy = (): EditorState =>
    run(
      fresh(),
      { type: "setVerdict", index: 1, verdict: "doi", reasonCodes: ["sai_mon"] },
      { type: "setVerdict", index: 2, verdict: "bo" },
      { type: "setNote", index: 1, note: "đổi sang cảnh cận tay" },
      { type: "setTextEdit", overlayIndex: 0, text: "Món ngon đang chờ" },
      { type: "setTransition", index: 0, transition: "slide" },
      { type: "addMark", atMs: 4200, text: "tối" },
      { type: "setWholeNote", note: "chậm" }
    );

  it("adds every kind of pending change", () => {
    expect(pendingCounts(busy())).toEqual({
      sceneChanges: 2, sceneNotes: 1, textEdits: 1, transitions: 1, marks: 1, wholeNote: 1, effects: 0, addedScenes: 0, total: 7,
    });
  });

  it("writes the summary in Vietnamese, only for the kinds that have something", () => {
    expect(pendingSummary(busy())).toBe(
      "2 cảnh cần đổi hoặc bỏ, 1 góp ý cho cảnh, 1 chỗ sửa chữ, 1 chuyển cảnh đã đổi, 1 ghi chú khi xem, 1 góp ý chung"
    );
    expect(pendingSummary(fresh())).toBe("");
  });

  it("labels the send button with the count, and nothing to send is no label count", () => {
    expect(sendLabel(busy())).toBe("Gửi AI sửa (7)");
    expect(sendLabel(fresh())).toBe("Gửi AI sửa");
  });

  it("after sending, the model says it is sent and the guide is at step 2 (revise running or done)", () => {
    const sent = run(busy(), { type: "markSent" });
    expect(sent.sent).toBe(true);
    expect(guideStep(sent)).toBe(2);
  });
});

describe("guide step: tính từ trạng thái thật", () => {
  it("1 khi chưa có góp ý, dù đã xem hay chưa; xem một lượt không tự đưa sang bước 2", () => {
    expect(guideStep(fresh([1]))).toBe(1);
    expect(guideStep(run(fresh([1]), { type: "markWatched" }))).toBe(1);
    expect(guideStep(run(fresh([1]), { type: "setVerdict", index: 1, verdict: "hop" }))).toBe(1);
  });

  it("2 khi có góp ý chờ gửi, và khi đã gửi (revise đang chạy hoặc xong)", () => {
    const pending = run(fresh([1]), { type: "setVerdict", index: 1, verdict: "doi", reasonCodes: ["sai_mon"] });
    expect(guideStep(pending)).toBe(2);
    expect(guideStep(run(fresh(), { type: "markSent" }))).toBe(2);
  });

  it("U-state: luật chuyển bước theo thứ tự thật: chưa có bản dựng không bao giờ là bước 3, xem/đánh dấu/sửa chữ xong vẫn chờ dựng", () => {
    // Chưa có bản dựng, đã xem và đánh dấu hết cảnh: việc kế tiếp là dựng thử, nhưng bước vẫn là 1 (chưa có gì để chốt).
    const allMarked = run(fresh([1]), { type: "markWatched" }, { type: "approveRemaining" });
    expect(guideStep(allMarked)).toBe(1);
    // Chữ đã sửa là một thay đổi chờ gửi: bước 2.
    const edited = run(fresh([1]), { type: "setTextEdit", overlayIndex: 0, text: "Chữ mới" });
    expect(guideStep(edited)).toBe(2);
    // Chưa xem gì mà đã có bản dựng (mở lại video đã dựng): bước 3 là đúng trạng thái thật, không phải lỗi hiển thị.
    expect(guideStep(fresh([1]), true)).toBe(3);
    expect(guideStep(fresh([1]), false)).toBe(1);
  });

  it("3 khi đã có bản dựng (hasBuild) và chưa có góp ý chờ gửi; có góp ý chờ gửi thì vẫn là 2", () => {
    expect(guideStep(fresh(), true)).toBe(3);
    expect(guideStep(fresh([1]), true)).toBe(3);
    const pending = run(fresh([1]), { type: "setVerdict", index: 1, verdict: "doi", reasonCodes: ["sai_mon"] });
    expect(guideStep(pending, true)).toBe(2);
  });
});

describe("toReviseBatch", () => {
  it("builds the payload of POST /timelines/{id}/revise-batch from the pending changes", () => {
    const state = run(
      fresh(),
      { type: "setVerdict", index: 0, verdict: "hop" },
      { type: "setVerdict", index: 1, verdict: "doi", reasonCodes: ["sai_mon"] },
      { type: "setNote", index: 1, note: " Cảnh này hơi tối " },
      { type: "setVerdict", index: 2, verdict: "bo" },
      { type: "setTextEdit", overlayIndex: 1, text: "Nóng hổi, thơm lừng" },
      { type: "addMark", atMs: 4200, text: "Đoạn này hơi tối" },
      { type: "setWholeNote", note: "Nhịp hơi chậm" },
      { type: "setTransition", index: 0, transition: "slide" }
    );
    expect(toReviseBatch(state)).toEqual({
      scene_reviews: [
        { clip_index: 0, verdict: "hop", reason_codes: [], note: null },
        { clip_index: 1, verdict: "doi", reason_codes: ["sai_mon"], note: "Cảnh này hơi tối" },
        { clip_index: 2, verdict: "bo", reason_codes: [], note: null },
      ],
      text_edits: [{ index: 1, text: "Nóng hổi, thơm lừng" }],
      marks: [{ at_ms: 4200, clip_index: 1, text: "Đoạn này hơi tối" }],
      whole_note: "Nhịp hơi chậm",
    });
  });

  it("a note on a scene nobody ruled on is sent with verdict null, never as a kept scene", () => {
    const state = run(fresh(), { type: "setNote", index: 3, note: "chữ nhỏ quá" });
    expect(toReviseBatch(state).scene_reviews).toEqual([{ clip_index: 3, verdict: null, reason_codes: [], note: "chữ nhỏ quá" }]);
  });

  it("is empty when nothing changed", () => {
    expect(toReviseBatch(fresh())).toEqual({ scene_reviews: [], text_edits: [], marks: [], whole_note: null });
  });
});

describe("Vietnamese text", () => {
  it("passes the banned-word filter", () => {
    const all = [...Object.values(VERDICT_LABELS), ...Object.values(PENDING_LABELS), ...REASON_LABELS.map((reason) => reason.label)];
    expect(all.length).toBeGreaterThan(10);
    for (const text of all) expect(findBannedWords(text)).toEqual([]);
  });

  it("uses the approved labels for the verdicts", () => {
    expect(VERDICT_LABELS).toMatchObject({ hop: "Cảnh hợp", doi: "Đổi cảnh", bo: "Bỏ cảnh", chua: "Chưa xem" });
  });
});

describe("sceneInserted: một cảnh mới chèn vào video (E1 insert_scene)", () => {
  /** Bản máy chủ trả sau khi chèn một clip ở vị trí `at`. */
  const answerWithInsert = (at: number) => {
    const answer = makeEditorTimeline();
    const clip = { ...answer.data.tracks.video[0], scene_id: "canh-moi", transition_out: "cut" as const };
    answer.data.tracks.video.splice(at, 0, clip);
    return answer;
  };

  it("thêm clip, chọn cảnh mới và ghi nhớ cảnh đã thêm", () => {
    const next = editorReducer(fresh(), { type: "sceneInserted", index: 2, sceneId: "canh-moi", detail: answerWithInsert(2) });
    expect(next.clips).toHaveLength(5);
    expect(next.clips[2].sceneId).toBe("canh-moi");
    expect(next.selectedIndex).toBe(2);
    expect(next.addedScenes).toEqual(["canh-moi"]);
    expect(pendingCounts(next).addedScenes).toBe(1);
    expect(sceneViews(next)[2].verdict).toBe("chua");
  });

  it("dời quyết định, ghi chú, dấu AI báo và mốc góp ý của các cảnh từ chỗ chèn trở đi", () => {
    const before = run(
      fresh([1, 3]),
      { type: "setVerdict", index: 1, verdict: "doi", reasonCodes: ["sai_mon"] },
      { type: "setNote", index: 3, note: "Ghi chú cảnh cuối" },
      { type: "addMark", atMs: 7000, text: "Chỗ này chậm" }
    );
    const markClip = before.marks[0].clip_index;
    const next = editorReducer(before, { type: "sceneInserted", index: 1, sceneId: "canh-moi", detail: answerWithInsert(1) });
    const views = sceneViews(next);
    expect(views[1].verdict).toBe("chua");
    expect(views[2]).toMatchObject({ verdict: "doi", reasonCodes: ["sai_mon"] });
    expect(views[4].note).toBe("Ghi chú cảnh cuối");
    expect(next.flagged).toEqual([2, 4]);
    expect(next.marks[0].clip_index).toBe(markClip + 1);
  });

  it("cảnh ở trước chỗ chèn giữ nguyên quyết định", () => {
    const before = run(fresh(), { type: "setVerdict", index: 0, verdict: "hop" });
    const next = editorReducer(before, { type: "sceneInserted", index: 3, sceneId: "canh-moi", detail: answerWithInsert(3) });
    expect(sceneViews(next)[0].verdict).toBe("hop");
    expect(next.selectedIndex).toBe(3);
  });
});
