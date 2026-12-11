"use client";

import { useCallback, useRef, useState } from "react";
import { generateConcepts, type JobOut } from "@/lib/api";
import { type FriendlyMessage } from "@/lib/labels";
import { staffError } from "./staffError";
import { INITIAL_SOURCE, sourceReady } from "../SourcePicker";
import { useMenuCheck, type MenuCheck } from "../useMenuCheck";
import { buildGenerateIn, type CreateFormState } from "./createPayload";
import { PREFIX_EMPTY_TEXT, SEND_FAILED_TEXT } from "./createText";

export type CreateMode = "write" | "ideas";

export interface CreateForm {
  state: CreateFormState;
  set: (patch: Partial<CreateFormState>) => void;
  menu: MenuCheck;
  recheck: () => void;
  /** "Tự chọn clip" mà chưa chọn clip nào: hai nút khoá và nói lý do. */
  pickReady: boolean;
  sending: CreateMode | null;
  error: FriendlyMessage | null;
  /** Hai nút mở khi thực đơn đã kiểm xong ("ok"), không đang gửi và nguồn clip đã đủ. */
  canSend: boolean;
  submit: (mode: CreateMode) => Promise<void>;
}

const INITIAL: CreateFormState = { idea: "", format: "auto", pillar: "auto", drafts: 1, source: INITIAL_SOURCE };

/**
 * Trạng thái ô tạo video và việc gửi. `POST /concepts/generate` không tự kiểm thực đơn (worker mới báo lỗi,
 * bằng chữ kỹ thuật) nên hai nút chỉ mở khi `useMenuCheck` đã trả lời "ok": chưa biết hoặc lỗi thì vẫn khoá.
 */
export function useCreateForm(onQueued: (job: JobOut, mode: CreateMode) => void): CreateForm {
  const [state, setState] = useState<CreateFormState>(INITIAL);
  const [sending, setSending] = useState<CreateMode | null>(null);
  const [error, setError] = useState<FriendlyMessage | null>(null);
  const sendingRef = useRef(false);
  const { menu, recheck } = useMenuCheck();
  const pickReady = sourceReady(state.source);
  const canSend = menu === "ok" && sending === null && pickReady;

  const set = useCallback((patch: Partial<CreateFormState>) => setState((prev) => ({ ...prev, ...patch })), []);

  const submit = async (mode: CreateMode) => {
    if (menu !== "ok" || sendingRef.current || !pickReady) return;
    if (state.source.choice === "prefix" && !state.source.prefix.trim()) {
      setError({ text: PREFIX_EMPTY_TEXT, menuLink: false });
      return;
    }
    sendingRef.current = true;
    setSending(mode);
    setError(null);
    try {
      onQueued(await generateConcepts(buildGenerateIn(state, mode === "write")), mode);
    } catch (err) {
      setError(staffError(err, SEND_FAILED_TEXT));
    } finally {
      sendingRef.current = false;
      setSending(null);
    }
  };

  return { state, set, menu, recheck, pickReady, sending, error, canSend, submit };
}
