"use client";

import React, { useState } from "react";
import Link from "next/link";
import CostConfirm from "@/features/editor/CostConfirm";
import { useMoreBelow } from "@/features/editor/useMoreBelow";
import AnimatedMaker from "@/features/editor/addScene/AnimatedMaker";
import { ANIM_MAKE_BUTTON, ANIM_RECHECKING } from "@/features/editor/addScene/addSceneText";
import {
  recheckCoverage,
  resolveCoverage,
  type CoverageAction,
  type CoverageResolutionOut,
  type StoryboardCoverageOut,
} from "@/lib/api";
import { MENU_SETTINGS_HREF } from "@/lib/labels";
import { staffError } from "../v3/staffError";
import {
  COVERAGE_MISSING_NOTE,
  COVERAGE_MISSING_TITLE,
  COVERAGE_OK_NOTE,
  COVERAGE_OK_TITLE,
  CHOICE_WAITING_TEXT,
  DISH_MENU_LINK,
  DISH_QUESTION_TEXT,
  EDIT_IDEA_HINT_FALLBACK,
  FLOW_CONFIRM_QUESTION,
  MAKE_BOARD_LABEL,
  MISSING_LIST_ARIA,
  OFFERS_ARIA,
  PENDING_ANIMATED_HINT,
  PENDING_EDIT_BUTTON,
  PENDING_NOTE,
  PENDING_TITLE,
  PENDING_UPLOAD_NOTE,
  OFFER_COST_PILL,
  OFFER_FREE_PILL,
  READY_TO_MAKE_BOARD_TEXT,
  RECHECKING_LABEL,
  RECHECK_FAILED_TEXT,
  RECHECK_LABEL,
  RESOLVE_FAILED_TEXT,
  UPLOAD_LINK_LABEL,
  UPLOAD_LIST_TITLE,
  choiceText,
  coverageShotLabel,
  dishQuestionTitle,
} from "./storyboardText";
import { BTN, FOCUS } from "./ui";

export interface CoverageBlockProps {
  conceptId: string;
  coverage: StoryboardCoverageOut;
  hasBoard: boolean;
  /** Số cảnh của bảng hoặc của kết quả kiểm kho (cho dòng "đủ cảnh"). */
  shotCount: number;
  /** Kết quả kiểm kho đổi (kiểm lại xong, hoặc ghi lựa chọn): đọc lại bảng. */
  onChanged: () => void;
  /** "Sửa ý tưởng": điền gợi ý vào ô góp ý cả ý tưởng và đưa con trỏ vào đó. */
  onEditIdea: (hint: string) => void;
  onMakeBoard: () => void;
  makingBoard: boolean;
  /** Cảnh "pending" của bảng phân cảnh (chưa có clip). Còn cảnh nào thì khối không hiện xanh dù kiểm kho của ý báo đủ. */
  pending?: ReadonlyArray<{ index: number; what: string }>;
}

const FALLBACK_OFFERS: StoryboardCoverageOut["offers"] = [
  { action: "upload", label: "Bổ sung clip", note: "Quay hoặc tải thêm clip cho các cảnh thiếu, rồi kiểm kho lại.", needs_confirm: false },
  { action: "animated", label: "Dùng cảnh hoạt hoạ", note: "Miễn phí: tạo clip hoạt hoạ cho từng cảnh thiếu rồi kiểm kho lại.", needs_confirm: false },
  { action: "flow", label: "Tạo bằng AI Flow", note: "Tốn lượt: chỉ chạy khi bạn đồng ý dùng lượt.", needs_confirm: true },
  { action: "edit_idea", label: "Sửa ý tưởng", note: "Bỏ hoặc đổi các cảnh thiếu trong ý tưởng.", needs_confirm: false },
];

function DishQuestion({ dishes }: { dishes: readonly string[] }) {
  if (dishes.length === 0) return null;
  return (
    <div role="group" aria-label="Món cần xác nhận" className="mx-[18px] mt-2.5 rounded-[10px] border border-ed-warn/45 bg-ed-warn/[0.06] px-3 py-2.5">
      <div className="text-[13px] font-semibold text-ed-warn">{dishQuestionTitle(dishes)}</div>
      <p className="m-0 mt-1 text-xs text-ed-muted">{DISH_QUESTION_TEXT}</p>
      <Link href={MENU_SETTINGS_HREF} className="mt-1.5 inline-block text-xs font-semibold text-ed-accent underline">
        {DISH_MENU_LINK}
      </Link>
    </div>
  );
}

/**
 * Khối kiểm kho cảnh (mock B0.5 bản sửa b). Đủ cảnh: một dòng xanh. Thiếu: nói số cảnh thiếu, liệt kê nguyên văn từng
 * cảnh, rồi 4 cách bổ sung (bổ sung clip, hoạt hoạ miễn phí, AI Flow tốn lượt có hỏi lại, sửa ý tưởng).
 * Không nút nào bịa cảnh; mỗi cách đều kết thúc bằng "Kiểm kho lại".
 */
export default function CoverageBlock({ conceptId, coverage, hasBoard, shotCount, onChanged, onEditIdea, onMakeBoard, makingBoard, pending: pendingShots = [] }: CoverageBlockProps) {
  // Hộp thiếu cảnh: cuộn được khi bị cắt ở đáy, có dải mờ báo còn nội dung (K3).
  const [boxRef, boxMore] = useMoreBelow<HTMLDivElement>();
  const [busy, setBusy] = useState<"resolve" | "recheck" | null>(null);
  const [result, setResult] = useState<CoverageResolutionOut | null>(null);
  const [confirmFlow, setConfirmFlow] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [rechecked, setRechecked] = useState<string | null>(null);
  const [animOpen, setAnimOpen] = useState(false);
  // Phương án vừa bấm (để ô tô chọn đi cùng khung đang mở); chưa bấm thì theo lựa chọn đã lưu ở máy chủ.
  const [picked, setPicked] = useState<CoverageAction | null>(null);
  const missing = coverage.missing;

  const resolve = async (action: CoverageAction, confirmCost = false) => {
    if (busy) return;
    setBusy("resolve");
    setError(null);
    setRechecked(null);
    try {
      const done = await resolveCoverage(conceptId, action, confirmCost);
      setResult(done);
      setConfirmFlow(false);
      setPicked(action);
      // Khung tạo mẫu hoạt hoạ chỉ mở cho phương án hoạt hoạ; chọn phương án khác thì đóng.
      setAnimOpen(action === "animated");
      if (action === "edit_idea") onEditIdea(done.idea_hint?.trim() || EDIT_IDEA_HINT_FALLBACK);
      onChanged();
    } catch (err) {
      setError(staffError(err, RESOLVE_FAILED_TEXT).text);
    } finally {
      setBusy(null);
    }
  };

  const recheck = async () => {
    if (busy) return;
    setBusy("recheck");
    setError(null);
    try {
      const state = await recheckCoverage(conceptId);
      setResult(null);
      setRechecked(state.coverage.ok ? null : `Vẫn còn thiếu ${state.coverage.missing.length} cảnh.`);
      onChanged();
    } catch (err) {
      setError(staffError(err, RECHECK_FAILED_TEXT).text);
    } finally {
      setBusy(null);
    }
  };

  /** Clip hoạt hoạ đã vào Kho và có cảnh: máy chủ đã/đang kiểm lại ý tưởng; đọc kết quả mới rồi làm mới bảng. */
  const recheckAfterAnimated = async () => {
    try {
      const state = await recheckCoverage(conceptId);
      setResult(null);
      setRechecked(state.coverage.ok ? null : `Vẫn còn thiếu ${state.coverage.missing.length} cảnh.`);
      onChanged();
    } catch (err) {
      throw new Error(staffError(err, RECHECK_FAILED_TEXT).text);
    }
  };

  if (coverage.ok && pendingShots.length > 0) {
    // Gộp kiểm kho của ý VÀ cảnh pending của bảng: còn pending thì cảnh báo, cùng các cách bổ sung (Flow cần danh sách cảnh của ý nên không có ở đây).
    return (
      <div className="flex-none">
        <section aria-labelledby="pending-title" className="mx-[18px] mt-2.5 rounded-xl border border-ed-warn/50 bg-ed-warn/[0.05] px-3.5 py-3">
          <h3 id="pending-title" className="m-0 flex items-center gap-2 text-[15px] font-semibold">
            <span aria-hidden="true" className="text-ed-warn">
              ⚠
            </span>
            {PENDING_TITLE(pendingShots.length)}
          </h3>
          <p className="m-0 mt-1 text-[13px] text-ed-muted">{PENDING_NOTE}</p>
          <ul aria-label={MISSING_LIST_ARIA} className="m-0 mt-2 flex list-none flex-wrap gap-1.5 p-0">
            {pendingShots.map((item) => (
              <li key={item.index} className="rounded-full border border-ed-warn/40 bg-ed-bg/30 px-2.5 py-0.5 text-[13px]">
                <span className="text-ed-warn">{coverageShotLabel(item.index + 1)}</span> · {item.what}
              </li>
            ))}
          </ul>
          <div role="group" aria-label={OFFERS_ARIA} className="mt-2.5 grid grid-cols-3 gap-2">
            <div className="flex min-h-[62px] flex-col items-start gap-0.5 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 py-2 text-[13px]">
              <span className="font-semibold">{FALLBACK_OFFERS[0].label}</span>
              <span className="text-xs text-ed-muted">{PENDING_UPLOAD_NOTE}</span>
              <Link href="/sources" className="text-xs font-semibold text-ed-accent underline">
                {UPLOAD_LINK_LABEL}
              </Link>
            </div>
            <div className="flex min-h-[62px] flex-col items-start gap-0.5 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 py-2 text-[13px]">
              <span className="flex w-full flex-wrap items-start justify-between gap-1.5">
                <span className="font-semibold">{FALLBACK_OFFERS[1].label}</span>
                <span className="flex-none rounded-md border border-ed-free/45 px-1.5 py-px text-xs font-medium leading-4 text-ed-free">{OFFER_FREE_PILL}</span>
              </span>
              <span className="text-xs text-ed-muted">{PENDING_ANIMATED_HINT}</span>
            </div>
            <button
              type="button"
              onClick={() => onEditIdea(`${EDIT_IDEA_HINT_FALLBACK} ${pendingShots.map((item) => item.what).join("; ")}`)}
              className={`flex min-h-[62px] flex-col items-start gap-0.5 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 py-2 text-left text-[13px] ${FOCUS}`}
            >
              <span className="font-semibold">{PENDING_EDIT_BUTTON}</span>
              <span className="text-xs text-ed-muted">{FALLBACK_OFFERS[3].note}</span>
            </button>
          </div>
        </section>
        <DishQuestion dishes={coverage.unverified_dishes} />
      </div>
    );
  }

  if (coverage.ok) {
    return (
      <div className="flex-none">
        <div role="status" className="mx-[18px] mt-2.5 flex flex-wrap items-center gap-2 rounded-[10px] border border-ed-ok/40 bg-ed-ok/[0.08] px-3 py-2 text-[13px]">
          <span aria-hidden="true" className="text-ed-ok">
            ✓
          </span>
          <span className="font-semibold">{COVERAGE_OK_TITLE(shotCount)}</span>
          <span className="text-ed-muted">· {COVERAGE_OK_NOTE}</span>
        </div>
        {!hasBoard ? (
          <div className="mx-[18px] mt-2 flex flex-wrap items-center gap-2">
            <span className="text-xs text-ed-muted">{READY_TO_MAKE_BOARD_TEXT}</span>
            <button type="button" disabled={makingBoard} onClick={onMakeBoard} className={`${BTN} border-ed-primary bg-ed-primary text-white ${FOCUS}`}>
              {MAKE_BOARD_LABEL}
            </button>
          </div>
        ) : null}
        <DishQuestion dishes={coverage.unverified_dishes} />
      </div>
    );
  }

  const offers = coverage.offers.length > 0 ? coverage.offers : FALLBACK_OFFERS;
  const pending = coverage.choice && (coverage.choice.action === "animated" || coverage.choice.action === "flow");
  const chosen: CoverageAction | null = confirmFlow ? "flow" : (picked ?? (coverage.choice?.action as CoverageAction | undefined) ?? null);
  const showAnimated = chosen === null ? animOpen || coverage.choice?.action === "animated" : chosen === "animated";
  const active: CoverageAction | null = chosen ?? (showAnimated ? "animated" : null);
  const choiceLabel = coverage.choice ? offers.find((offer) => offer.action === coverage.choice?.action)?.label : undefined;

  return (
    <div className="flex-none">
      <section aria-labelledby="coverage-title" className="mx-[18px] mt-2.5 flex max-h-[60vh] flex-col overflow-hidden rounded-xl border border-ed-warn/50 bg-ed-warn/[0.05]">
        {/* Phần nội dung cuộn được; nút Kiểm kho lại ghim dưới đáy để luôn thấy (K3 vòng 2). */}
        <div ref={boxRef} className={`ed-scroll-bar min-h-0 flex-1 overflow-y-auto px-3.5 pb-4 pt-3 ${boxMore ? "ed-more-below" : ""}`}>
        <h3 id="coverage-title" className="m-0 flex items-center gap-2 text-[15px] font-semibold">
          <span aria-hidden="true" className="text-ed-warn">
            ⚠
          </span>
          {COVERAGE_MISSING_TITLE(missing.length)}
        </h3>
        <p className="m-0 mt-1 text-[13px] text-ed-muted">{COVERAGE_MISSING_NOTE}</p>
        <ul aria-label={MISSING_LIST_ARIA} className="m-0 mt-2 flex list-none flex-wrap gap-1.5 p-0">
          {missing.map((item) => (
            <li key={item.shot_index} className="rounded-full border border-ed-warn/40 bg-ed-bg/30 px-2.5 py-0.5 text-[13px]">
              <span className="text-ed-warn">{coverageShotLabel(item.shot_index + 1)}</span> · {item.description}
            </li>
          ))}
        </ul>

        <div role="group" aria-label={OFFERS_ARIA} className="mt-2.5 grid grid-cols-4 gap-2">
          {offers.map((offer) => {
            // Ô đang được chọn: phương án đã chọn, hoặc khung hoạt hoạ đang mở (chưa ghi). Chỉ khi không có gì được chọn thì "Bổ sung clip" là gợi ý chính.
            const selected = active === offer.action;
            const primary = active === null && offer.action === "upload";
            return (
              <button
                key={offer.action}
                type="button"
                aria-pressed={selected}
                disabled={busy !== null}
                onClick={() => {
                  if (offer.action === "flow") {
                    setConfirmFlow(true);
                    return;
                  }
                  setConfirmFlow(false);
                  void resolve(offer.action);
                }}
                className={`relative flex min-h-[62px] flex-col items-start gap-0.5 rounded-[10px] border px-3 py-2 text-left transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS} ${
                  selected ? "border-[1.5px] border-ed-accent bg-ed-sel text-ed-text" : primary ? "border-ed-primary bg-ed-primary text-white" : "border-ed-line2 bg-ed-sub text-ed-text"
                }`}
              >
                <span className="flex w-full flex-wrap items-start justify-between gap-x-1.5 gap-y-0.5">
                  <span className="whitespace-nowrap text-[13px] font-semibold">{offer.label}</span>
                  {offer.action === "animated" ? (
                    <span className="flex-none rounded-md border border-ed-free/45 bg-transparent px-1.5 py-px text-xs font-medium leading-4 text-ed-free">{OFFER_FREE_PILL}</span>
                  ) : null}
                  {offer.action === "flow" ? (
                    <span className="flex-none rounded-full bg-ed-cost/[0.14] px-1.5 text-xs font-medium leading-5 text-ed-cost">{OFFER_COST_PILL}</span>
                  ) : null}
                </span>
                <span className={`text-xs ${primary ? "text-white/85" : "text-ed-muted"}`}>{offer.note}</span>
              </button>
            );
          })}
        </div>

        {confirmFlow ? (
          <div className="mt-2">
            <CostConfirm cost={missing.length} question={FLOW_CONFIRM_QUESTION(missing.length)} onConfirm={() => void resolve("flow", true)} onCancel={() => setConfirmFlow(false)} />
          </div>
        ) : null}

        {result ? (
          <div role="status" className="mt-2 space-y-1.5 rounded-[10px] border border-ed-line bg-ed-bg/40 px-3 py-2 text-[13px]">
            <p className="m-0">{result.message}</p>
            {result.action === "upload" && result.shots.length > 0 ? (
              <>
                <div className="text-xs font-semibold text-ed-accent">{UPLOAD_LIST_TITLE}</div>
                <ul className="m-0 list-disc pl-5 text-xs">
                  {result.shots.map((shot) => (
                    <li key={shot.shot_index}>
                      {coverageShotLabel(shot.shot_index + 1)} · {shot.description}
                    </li>
                  ))}
                </ul>
                <Link href="/sources" className="inline-block text-xs font-semibold text-ed-accent underline">
                  {UPLOAD_LINK_LABEL}
                </Link>
              </>
            ) : null}
          </div>
        ) : coverage.choice && choiceLabel ? (
          <p className="m-0 mt-2 text-xs text-ed-muted">
            {choiceText(choiceLabel, coverage.choice.shots)} {pending ? CHOICE_WAITING_TEXT : ""}
          </p>
        ) : null}

        {showAnimated ? (
          <div className="mt-3 max-w-2xl border-t border-ed-line pt-3">
            <AnimatedMaker
              conceptId={conceptId}
              wide
              shots={missing.map((item) => ({ index: item.shot_index, label: `${coverageShotLabel(item.shot_index + 1)} · ${item.description}` }))}
              actionLabel={ANIM_MAKE_BUTTON}
              finishingText={ANIM_RECHECKING}
              finishFailedText={RECHECK_FAILED_TEXT}
              onMade={recheckAfterAnimated}
            />
          </div>
        ) : null}

        </div>
        <div className="flex flex-wrap items-center gap-2 border-t border-ed-warn/30 px-3.5 py-2.5">
          <button type="button" disabled={busy !== null} aria-busy={busy === "recheck"} onClick={() => void recheck()} className={`${BTN} border-ed-line2 bg-transparent text-ed-text ${FOCUS}`}>
            {busy === "recheck" ? RECHECKING_LABEL : RECHECK_LABEL}
          </button>
          {rechecked ? <span className="text-xs text-ed-warn">{rechecked}</span> : null}
          {error ? (
            <span role="alert" className="text-xs text-ed-bad">
              {error}
            </span>
          ) : null}
        </div>
      </section>
      <DishQuestion dishes={coverage.unverified_dishes} />
    </div>
  );
}
