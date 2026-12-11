"use client";

import { useEffect, useState } from "react";
import type { TransitionRules } from "../editorModel";
import { getFormatTransitions } from "./transitionApi";
import { rulesFromFormat } from "./transitionRules";

/**
 * Luật chuyển cảnh mạnh của một kiểu video, đọc từ máy chủ (`GET /formats/{id}/transitions`). Chưa đọc xong, không có kiểu
 * hoặc máy chủ không trả lời thì `null` (nơi dùng không đếm, không đoán).
 */
export function useTransitionRules(format: string | null | undefined): TransitionRules | null {
  const [loaded, setLoaded] = useState<{ format: string; rules: TransitionRules } | null>(null);

  useEffect(() => {
    if (!format) return;
    let cancelled = false;
    getFormatTransitions(format).then(
      (data) => {
        if (!cancelled && data) setLoaded({ format, rules: rulesFromFormat(data) });
      },
      () => undefined
    );
    return () => {
      cancelled = true;
    };
  }, [format]);

  return format && loaded && loaded.format === format ? loaded.rules : null;
}
