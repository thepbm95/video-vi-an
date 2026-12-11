"use client";

import { useCallback, useEffect, useState } from "react";
import { getMenuItems } from "@/lib/api";

/** "ok" is the only state that lets planning or rendering through (hard rule 1 fails closed). */
export type MenuCheck = "unknown" | "ok" | "missing" | "failed";

export const MENU_CHECKING_TEXT = "Đang kiểm tra menu…";
export const MENU_CHECK_FAILED_TEXT = "Chưa kiểm tra được menu. Thử lại.";
export const MENU_RECHECK_LABEL = "Kiểm tra lại menu";

/** Asks once on mount whether an approved menu exists; `recheck` asks again (e.g. after a failed check). */
export function useMenuCheck(): { menu: MenuCheck; recheck: () => void } {
  const [menu, setMenu] = useState<MenuCheck>("unknown");
  const [round, setRound] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setMenu("unknown");
    getMenuItems()
      .then((items) => {
        if (!cancelled) setMenu((items ?? []).length === 0 ? "missing" : "ok");
      })
      .catch(() => {
        if (!cancelled) setMenu("failed");
      });
    return () => {
      cancelled = true;
    };
  }, [round]);

  const recheck = useCallback(() => setRound((value) => value + 1), []);
  return { menu, recheck };
}
