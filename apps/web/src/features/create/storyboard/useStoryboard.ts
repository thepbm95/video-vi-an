"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  getCoverage,
  getStoryboard,
  type ConceptStatus,
  type StoryboardCoverageOut,
  type StoryboardOut,
} from "@/lib/api";
import type { FriendlyMessage } from "@/lib/labels";
import { staffError } from "../v3/staffError";
import { BOARD_LOAD_FAILED_TEXT } from "./storyboardText";

export interface BoardData {
  /** Bảng phân cảnh, hoặc null khi ý tưởng chưa có bảng (kho thiếu cảnh nên dừng, hoặc chưa lập). */
  board: StoryboardOut | null;
  /** Kết quả kiểm kho, hoặc null khi ý tưởng chưa từng được kiểm. */
  coverage: StoryboardCoverageOut | null;
  conceptStatus: ConceptStatus | null;
}

export type BoardState =
  | { status: "loading" }
  | { status: "error"; message: FriendlyMessage }
  | ({ status: "ready" } & BoardData);

const isNotFound = (err: unknown): boolean => (err as { status?: unknown } | null)?.status === 404;

/** Đọc bảng phân cảnh; chưa có bảng (404) thì đọc kết quả kiểm kho; chưa có cả hai thì trả rỗng. */
export async function loadBoard(conceptId: string): Promise<BoardData> {
  try {
    const board = await getStoryboard(conceptId);
    return { board, coverage: board.coverage ?? null, conceptStatus: board.status };
  } catch (err) {
    if (!isNotFound(err)) throw err;
  }
  try {
    const state = await getCoverage(conceptId);
    return { board: null, coverage: state.coverage, conceptStatus: state.status };
  } catch (err) {
    if (!isNotFound(err)) throw err;
    return { board: null, coverage: null, conceptStatus: null };
  }
}

export interface UseStoryboard {
  state: BoardState;
  /** Tăng sau mỗi lần ĐỌC từ máy chủ (không tăng khi chỉ cập nhật bảng sau khi lưu bản duyệt). */
  version: number;
  reload: () => void;
  /** Thay bảng bằng bản máy chủ vừa trả (sau khi lưu bản duyệt). */
  replaceBoard: (board: StoryboardOut) => void;
}

export function useStoryboard(conceptId: string): UseStoryboard {
  const [state, setState] = useState<BoardState>({ status: "loading" });
  const [version, setVersion] = useState(0);
  const [round, setRound] = useState(0);
  const conceptRef = useRef(conceptId);

  useEffect(() => {
    let cancelled = false;
    if (conceptRef.current !== conceptId) {
      conceptRef.current = conceptId;
      setState({ status: "loading" });
    }
    loadBoard(conceptId).then(
      (data) => {
        if (cancelled) return;
        setState({ status: "ready", ...data });
        setVersion((value) => value + 1);
      },
      (err: unknown) => {
        if (!cancelled) setState({ status: "error", message: staffError(err, BOARD_LOAD_FAILED_TEXT) });
      }
    );
    return () => {
      cancelled = true;
    };
  }, [conceptId, round]);

  const reload = useCallback(() => setRound((value) => value + 1), []);
  const replaceBoard = useCallback(
    (board: StoryboardOut) =>
      setState((prev) =>
        prev.status === "ready" ? { ...prev, board, coverage: board.coverage ?? prev.coverage, conceptStatus: board.status } : prev
      ),
    []
  );
  return { state, version, reload, replaceBoard };
}
