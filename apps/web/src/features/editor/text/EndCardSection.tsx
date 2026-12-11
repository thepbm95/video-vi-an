"use client";

/**
 * Công tắc "Thẻ kết" của từng video (K4-endcard), ở màn "Lời & chữ". Mặc định thẻ kết theo kiểu video (Cận cảnh chậm, Dựng nhanh: không thẻ);
 * ở đây người dùng bật / tắt riêng cho video này. Chưa có thông tin quán (Cài đặt): công tắc tắt mờ kèm lời nhắc có liên kết.
 * Đổi xong máy chủ trả bản kịch bản mới; bản dựng cũ cần dựng lại (câu nhắc ngay dưới công tắc).
 */
import { useEffect, useState } from "react";
import Link from "next/link";
import { getRestaurantInfo, type TimelineDetail } from "@/lib/api";
import { friendlyError } from "@/lib/labels";
import { setEndCard } from "./endCardApi";
import {
  END_CARD_ADD_INFO,
  END_CARD_ARIA,
  END_CARD_FAILED,
  END_CARD_HINT_OFF,
  END_CARD_HINT_ON,
  END_CARD_LABEL,
  END_CARD_REBUILD,
  END_CARD_SETTINGS_HREF,
} from "./endCardText";

export interface EndCardSectionProps {
  timeline: Pick<TimelineDetail, "id" | "data">;
  /** Video đã được duyệt: chỉ xem. */
  locked?: boolean;
  /** Máy chủ trả bản kịch bản mới sau khi đổi. */
  onTimeline: (detail: TimelineDetail) => void;
}

export default function EndCardSection({ timeline, locked = false, onTimeline }: EndCardSectionProps) {
  // null: chưa biết (đang hỏi máy chủ); công tắc tắt mờ cho tới khi biết.
  const [hasInfo, setHasInfo] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);
  const on = (timeline.data as { end_card?: boolean | null } | undefined)?.end_card === true;

  useEffect(() => {
    let alive = true;
    Promise.resolve()
      .then(() => getRestaurantInfo())
      .then(
      (info) => {
        if (alive) setHasInfo(info?.saved === true);
      },
      () => {
        if (alive) setHasInfo(false);
      }
    );
    return () => {
      alive = false;
    };
  }, []);

  const toggle = async () => {
    if (busy || locked) return;
    setBusy(true);
    setError(null);
    try {
      const out = await setEndCard(timeline.id, !on);
      setChanged(true);
      onTimeline(out.timeline);
    } catch (err) {
      setError(friendlyError(err, END_CARD_FAILED).text);
    } finally {
      setBusy(false);
    }
  };

  // Tắt luôn được (kể cả khi thông tin quán bị xoá sau khi bật); bật cần có thông tin quán.
  const blocked = hasInfo !== true && !on;
  const disabled = locked || busy || blocked;

  return (
    <section aria-label={END_CARD_LABEL} data-testid="end-card-toggle" className="space-y-1.5 rounded-2xl border border-[rgba(221,197,165,0.12)] bg-[#2A221E] px-4 py-3">
      <div className="flex items-center gap-3">
        <span className={`flex-1 text-sm font-bold ${blocked ? "text-[#BFB3A6]" : "text-[#F5EFE8]"}`}>{END_CARD_LABEL}</span>
        <button
          type="button"
          role="switch"
          aria-checked={on}
          aria-label={END_CARD_ARIA}
          disabled={disabled}
          onClick={() => void toggle()}
          className={`relative h-6 w-11 flex-none rounded-full border transition-colors disabled:cursor-not-allowed disabled:opacity-[0.48] ${on ? "border-ed-primary bg-ed-primary" : "border-[rgba(221,197,165,0.3)] bg-[#201A17]"}`}
        >
          <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-[#F5EFE8] transition-all ${on ? "left-[22px]" : "left-0.5"}`} />
        </button>
      </div>
      {blocked && hasInfo === false ? (
        <p className="m-0 text-xs text-[#BFB3A6]">
          <Link href={END_CARD_SETTINGS_HREF} className="font-semibold text-[#DDC5A5] underline underline-offset-2">
            {END_CARD_ADD_INFO}
          </Link>
        </p>
      ) : (
        <p className="m-0 text-xs text-[#BFB3A6]">{on ? END_CARD_HINT_ON : END_CARD_HINT_OFF}</p>
      )}
      {error ? (
        <p role="alert" className="m-0 text-xs text-ed-bad">
          {error}
        </p>
      ) : changed ? (
        <p role="status" className="m-0 text-xs text-ed-warn">
          {END_CARD_REBUILD}
        </p>
      ) : null}
    </section>
  );
}
