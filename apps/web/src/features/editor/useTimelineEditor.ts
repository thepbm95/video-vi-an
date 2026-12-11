/**
 * Móc React mỏng quanh `editorModel.ts` (task U1): `useReducer` + các giá trị suy ra đã ghi nhớ + bộ hành động
 * có danh tính ổn định. Mọi luật nằm ở editorModel.ts; ở đây không có luật nào.
 */
import { useMemo, useReducer } from "react";
import type { EditorTimelineDetail } from "./editorFixtures.types";
import {
  createEditorState,
  editorReducer,
  guideStep,
  partList,
  pendingCounts,
  pendingSummary,
  previewTransition,
  sceneViews,
  sendLabel,
  strongTransitionStatus,
  toReviseBatch,
  visibleIndexes,
  type CreateOptions,
  type EditorState,
  type Verdict,
} from "./editorModel";

export type TimelineEditor = ReturnType<typeof useTimelineEditor>;

/** `hasBuild`: đã có bản dựng (bước 3 của hướng dẫn khi chưa có góp ý); nơi gọi truyền giá trị hiện tại. */
export function useTimelineEditor(detail: EditorTimelineDetail, options: CreateOptions = {}, hasBuild = false) {
  // Chỉ dựng trạng thái đầu một lần: bản mới từ server đi vào qua `serverNormalized`, hoặc nơi gọi đổi `key`.
  const [state, dispatch] = useReducer(editorReducer, undefined, (): EditorState => createEditorState(detail, options));

  const actions = useMemo(
    () => ({
      select: (index: number) => dispatch({ type: "select", index }),
      next: () => dispatch({ type: "selectNeighbor", delta: 1 }),
      previous: () => dispatch({ type: "selectNeighbor", delta: -1 }),
      setVerdict: (index: number, verdict: Verdict, reasonCodes?: string[]) =>
        dispatch({ type: "setVerdict", index, verdict, reasonCodes }),
      toggleReason: (index: number, code: string) => dispatch({ type: "toggleReason", index, code }),
      setNote: (index: number, note: string) => dispatch({ type: "setNote", index, note }),
      approveRemaining: () => dispatch({ type: "approveRemaining" }),
      setPart: (part: number | null) => dispatch({ type: "setPart", part }),
      setOnlyNeedsReview: (on: boolean) => dispatch({ type: "setOnlyNeedsReview", on }),
      setTransition: (index: number, transition: string) => dispatch({ type: "setTransition", index, transition }),
      setTextEdit: (overlayIndex: number, text: string) => dispatch({ type: "setTextEdit", overlayIndex, text }),
      addMark: (atMs: number, text: string) => dispatch({ type: "addMark", atMs, text }),
      removeMark: (position: number) => dispatch({ type: "removeMark", position }),
      setMarkText: (position: number, text: string) => dispatch({ type: "setMarkText", position, text }),
      setWholeNote: (note: string) => dispatch({ type: "setWholeNote", note }),
      noteEffectEdit: (key: string) => dispatch({ type: "noteEffectEdit", key }),
      noteSceneAdded: (sceneId: string) => dispatch({ type: "noteSceneAdded", sceneId }),
      markWatched: () => dispatch({ type: "markWatched" }),
      markSent: () => dispatch({ type: "markSent" }),
      serverNormalized: (answer: EditorTimelineDetail) => dispatch({ type: "serverNormalized", detail: answer }),
      sceneInserted: (index: number, sceneId: string, answer: EditorTimelineDetail) =>
        dispatch({ type: "sceneInserted", index, sceneId, detail: answer }),
      transitionsApplied: (answer?: EditorTimelineDetail) => dispatch({ type: "transitionsApplied", detail: answer }),
    }),
    []
  );

  return useMemo(
    () => ({
      state,
      actions,
      scenes: sceneViews(state),
      visible: visibleIndexes(state),
      parts: partList(state),
      selected: state.selectedIndex,
      pending: pendingCounts(state),
      summary: pendingSummary(state),
      sendLabel: sendLabel(state),
      guideStep: guideStep(state, hasBuild),
      strong: strongTransitionStatus(state),
      previewTransition: (index: number, transition: string) => previewTransition(state, index, transition),
      batch: () => toReviseBatch(state),
    }),
    [state, actions, hasBuild]
  );
}
