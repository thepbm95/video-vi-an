"use client";

import React, { useState } from "react";
import { ShieldAlert } from "lucide-react";
import {
  approveClaim,
  approveConceptReview,
  editClaim,
  type ClaimView,
  type EditIn,
} from "@/lib/api";
import {
  IDEA_DOUBT_QUESTION,
  IDEA_EDIT_NOTE,
  IDEA_REASON_MISSING,
  IDEA_REASON_PREFIX,
  IDEA_REJECT_LABEL,
  friendlyError,
  type FriendlyMessage,
} from "@/lib/labels";
import { isUnconfirmedClaim } from "./renderGate";
import Notice from "./Notice";

type Open = { kind: "approve"; index: number } | { kind: "edit"; index: number } | { kind: "idea" } | null;

export function claimName(claim: ClaimView): string {
  return claim.dish_name?.trim() || claim.text;
}

export interface ConfirmPanelProps {
  timelineId: string;
  claims: ClaimView[];
  ideaPending: boolean;
  /** Why the AI doubts the idea (plain text from the AI); null/absent when it gave none. */
  ideaReason?: string | null;
  /** "Không hợp, báo sai": the page opens Báo sai with "Ý tưởng không hợp" chosen. */
  onReportBadIdea?: () => void;
  onChanged: () => Promise<void> | void;
}

const input = "w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm";
const primary = "px-3 py-1.5 rounded-lg bg-orange-600 hover:bg-orange-500 disabled:opacity-[0.48] text-white text-xs font-bold";
const secondary = "px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold";

export default function ConfirmPanel({ timelineId, claims, ideaPending, ideaReason, onReportBadIdea, onChanged }: ConfirmPanelProps) {
  const [open, setOpen] = useState<Open>(null);
  const [note, setNote] = useState("");
  const [editText, setEditText] = useState("");
  const [editDish, setEditDish] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<FriendlyMessage | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const pending = claims.filter(isUnconfirmedClaim);
  if (pending.length === 0 && !ideaPending) {
    return message ? <p className="text-xs text-emerald-400">{message}</p> : null;
  }

  const start = (next: Open, claim?: ClaimView) => {
    setOpen(next);
    setNote("");
    setError(null);
    setMessage(null);
    if (claim) {
      setEditText(claim.text);
      setEditDish(claim.dish_name ?? "");
    }
  };

  const run = async (action: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      setOpen(null);
      setNote("");
      setMessage(done);
      await onChanged();
    } catch (err) {
      setError(friendlyError(err, "Chưa lưu được. Thử lại."));
    } finally {
      setBusy(false);
    }
  };

  const approve = (claim: ClaimView) =>
    run(() => approveClaim(timelineId, claim.index, { note: note.trim() }), `Đã xác nhận món “${claimName(claim)}”.`);

  const saveEdit = (claim: ClaimView) => {
    // Only a dish claim carries a dish name (the API refuses it on any other claim).
    const payload: EditIn = { text: editText.trim() };
    if (claim.kind === "dish_name") payload.dish_name = editDish.trim();
    return run(() => editClaim(timelineId, claim.index, payload), "Đã sửa. Bấm “Đúng” để xác nhận lại món này.");
  };

  const approveIdea = () => run(() => approveConceptReview(timelineId, { note: note.trim() }), "Đã đồng ý ý tưởng.");

  return (
    <section aria-label="Cần bạn xác nhận" className="space-y-3 p-4 rounded-2xl bg-amber-500/5 border border-amber-500/30">
      <h3 className="text-sm font-bold text-amber-200 flex items-center gap-2">
        <ShieldAlert className="w-4 h-4" aria-hidden />
        Cần bạn xác nhận
      </h3>
      <ul className="space-y-3">
        {pending.map((claim) => {
          const name = claimName(claim);
          const isApproving = open?.kind === "approve" && open.index === claim.index;
          const isEditing = open?.kind === "edit" && open.index === claim.index;
          return (
            <li key={claim.index} data-testid="confirm-claim" className="p-3 rounded-xl bg-slate-900 border border-slate-800 space-y-2">
              <p className="text-sm font-semibold text-white">{`Món “${name}” có đúng tên trong menu không?`}</p>
              {claim.dish_name && claim.text !== claim.dish_name && (
                <p className="text-xs text-slate-400">{`Câu trong kịch bản: ${claim.text}`}</p>
              )}
              {!isApproving && !isEditing && (
                <div className="flex flex-wrap gap-2">
                  <button type="button" aria-label={`Đúng: ${name}`} onClick={() => start({ kind: "approve", index: claim.index })} className={primary}>
                    Đúng
                  </button>
                  <button type="button" aria-label={`Sửa tên: ${name}`} onClick={() => start({ kind: "edit", index: claim.index }, claim)} className={secondary}>
                    Sửa tên
                  </button>
                </div>
              )}
              {isApproving && (
                <div className="space-y-2">
                  <label htmlFor={`claim-note-${claim.index}`} className="block text-xs font-semibold text-slate-300">
                    Ghi chú của bạn (bắt buộc)
                  </label>
                  <input id={`claim-note-${claim.index}`} type="text" value={note} onChange={(e) => setNote(e.target.value)} className={input} />
                  <div className="flex gap-2 justify-end">
                    <button type="button" onClick={() => setOpen(null)} className={secondary}>
                      Huỷ
                    </button>
                    <button type="button" disabled={busy || !note.trim()} onClick={() => approve(claim)} className={primary}>
                      Xác nhận
                    </button>
                  </div>
                </div>
              )}
              {isEditing && (
                <div className="space-y-2">
                  <label htmlFor={`claim-text-${claim.index}`} className="block text-xs font-semibold text-slate-300">
                    Câu trong kịch bản
                  </label>
                  <input id={`claim-text-${claim.index}`} type="text" maxLength={300} value={editText} onChange={(e) => setEditText(e.target.value)} className={input} />
                  {claim.kind === "dish_name" && (
                    <>
                      <label htmlFor={`claim-dish-${claim.index}`} className="block text-xs font-semibold text-slate-300">
                        Tên món
                      </label>
                      <input id={`claim-dish-${claim.index}`} type="text" maxLength={120} value={editDish} onChange={(e) => setEditDish(e.target.value)} className={input} />
                    </>
                  )}
                  <div className="flex gap-2 justify-end">
                    <button type="button" onClick={() => setOpen(null)} className={secondary}>
                      Huỷ
                    </button>
                    <button type="button" disabled={busy || !editText.trim()} onClick={() => saveEdit(claim)} className={primary}>
                      Lưu
                    </button>
                  </div>
                </div>
              )}
            </li>
          );
        })}
        {ideaPending && (
          <li data-testid="confirm-idea" className="p-3 rounded-xl bg-slate-900 border border-slate-800 space-y-2">
            <p className="text-sm font-semibold text-white">{IDEA_DOUBT_QUESTION}</p>
            <p className="text-xs text-slate-300">{`${IDEA_REASON_PREFIX}${ideaReason || IDEA_REASON_MISSING}`}</p>
            <p className="text-xs text-slate-400">{IDEA_EDIT_NOTE}</p>
            {open?.kind !== "idea" ? (
              <div className="flex flex-wrap gap-2">
                <button type="button" onClick={() => start({ kind: "idea" })} className={primary}>
                  Đồng ý
                </button>
                {onReportBadIdea && (
                  <button type="button" onClick={onReportBadIdea} className={secondary}>
                    {IDEA_REJECT_LABEL}
                  </button>
                )}
              </div>
            ) : (
              <div className="space-y-2">
                <label htmlFor="idea-note" className="block text-xs font-semibold text-slate-300">
                  Lý do của bạn (bắt buộc)
                </label>
                <input id="idea-note" type="text" value={note} onChange={(e) => setNote(e.target.value)} className={input} />
                <div className="flex gap-2 justify-end">
                  <button type="button" onClick={() => setOpen(null)} className={secondary}>
                    Huỷ
                  </button>
                  <button type="button" disabled={busy || !note.trim()} onClick={approveIdea} className={primary}>
                    Xác nhận đồng ý
                  </button>
                </div>
              </div>
            )}
          </li>
        )}
      </ul>
      {error && <Notice message={error} />}
      {message && <p className="text-xs text-emerald-400">{message}</p>}
    </section>
  );
}
