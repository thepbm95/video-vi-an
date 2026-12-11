"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  approveStoryboard,
  createStoryboard,
  putStoryboardReview,
  putSuggestionUse,
  reviseIdea,
  reviseStoryboard,
  type ConceptOut,
  type JobOut,
  type StoryboardCoverageOut,
} from "@/lib/api";
import { formatLabel } from "@/lib/labels";
import { parseIdeaSummary } from "../ideaCards";
import type { WatchMode } from "../v3/jobResult";
import { useTransitionRules } from "@/features/editor/transition/useTransitionRules";
import { staffError } from "../v3/staffError";
import CoverageBlock from "./CoverageBlock";
import ShotRow, { type SuggestChoice } from "./ShotRow";
import StoryboardFooter from "./StoryboardFooter";
import StoryboardHeader from "./StoryboardHeader";
import {
  EMPTY_REVIEW,
  approveGate,
  buildRows,
  fontPackName,
  missingCount,
  reviewBody,
  reviewCounts,
  reviewFromServer,
  sameReview,
  strongTransitions,
  withNote,
  withVerdict,
  type BoardChip,
  type ReviewState,
  type SuggestionModel,
} from "./storyboardModel";
import {
  APPROVE_FAILED_TEXT,
  BOARD_LOADING_TEXT,
  BOARD_NOT_OPEN_TEXT,
  BOARD_RELOAD_LABEL,
  CHIP_DURATION,
  CHIP_FONT,
  CHIP_FORMAT,
  CHIP_SHOTS,
  CHIP_STRONG,
  MAKE_BOARD_FAILED_TEXT,
  MAKE_BOARD_LABEL,
  NO_BOARD_TEXT,
  NO_BOARD_TITLE,
  OPEN_EDITOR_LABEL,
  SAVE_FAILED_TEXT,
  SEND_FAILED_TEXT,
  SEND_NO_BOARD_NOTE,
  SEND_NEEDS_NOTE_TEXT,
  secondsText,
  shotListAria,
} from "./storyboardText";
import { BTN, FOCUS } from "./ui";
import { useStoryboard } from "./useStoryboard";

/** Ý không có kết quả kiểm kho (AI tự nghĩ) mà bảng có cảnh pending: khối vẫn phải nói còn thiếu, nên dùng kết quả rỗng "đủ". */
const NO_COVERAGE: StoryboardCoverageOut = { ok: true, covered: [], missing: [], unverified_dishes: [], offers: [] };

export interface StoryboardViewProps {
  conceptId: string;
  /** Thẻ ý tưởng (để có tiêu đề khi chưa có bảng, và để sửa ý khi chưa có bảng). */
  concept?: ConceptOut;
  /** Kịch bản đã viết cho ý tưởng này (nếu có): nút OK đổi thành "Mở màn biên tập". */
  timelineId?: string | null;
  /** Một việc của AI vừa được xếp: màn Tạo video sẽ theo dõi việc đó. */
  onJob: (job: JobOut, mode: WatchMode) => void;
  /** Kết quả kiểm kho đang hiện ở bảng này (mỗi lần đọc lại từ máy chủ): để danh sách ý tưởng cập nhật cùng số. */
  onCoverage?: (conceptId: string, ok: boolean, missing: number) => void;
}

/**
 * Màn duyệt bảng phân cảnh của một ý tưởng (U11): từng cảnh có ảnh, nội dung, chữ, hiệu ứng, chuyển cảnh, giây, Hợp/Đổi và
 * góp ý; khối kiểm kho cảnh; "Gửi AI chỉnh ý tưởng"; "OK, chuyển sang biên tập". Thiếu cảnh thì dừng ở đây: nút OK khoá,
 * hiện danh sách cảnh thiếu và 4 cách bổ sung; không bao giờ hiện cảnh do AI bịa.
 */
export default function StoryboardView({ conceptId, concept, timelineId = null, onJob, onCoverage }: StoryboardViewProps) {
  const sb = useStoryboard(conceptId);
  const shownCoverage = sb.state.status === "ready" ? sb.state.coverage : null;
  // Kiểm kho của ý VÀ cảnh pending của bảng: còn cảnh pending thì chưa "đủ" (danh sách ý tưởng cũng lấy số này).
  const shownPending = sb.state.status === "ready" && sb.state.board ? sb.state.board.shots.filter((shot) => shot.source === "pending").length : 0;
  const coverageOk = shownCoverage ? shownCoverage.ok && shownPending === 0 : shownPending > 0 ? false : null;
  const coverageMissing = shownCoverage ? Math.max(shownCoverage.ok ? 0 : shownCoverage.missing.length, shownPending) : shownPending;
  const onCoverageRef = useRef(onCoverage);
  onCoverageRef.current = onCoverage;
  useEffect(() => {
    if (coverageOk !== null) onCoverageRef.current?.(conceptId, coverageOk, coverageMissing);
  }, [conceptId, coverageOk, coverageMissing]);
  // Luật chuyển cảnh mạnh của kiểu video này, từ máy chủ (hook đứng trước mọi return sớm).
  const rules = useTransitionRules(sb.state.status === "ready" ? (sb.state.board?.format ?? null) : null);
  const [review, setReview] = useState<ReviewState>(EMPTY_REVIEW);
  const [skipped, setSkipped] = useState<Record<string, boolean | undefined>>({});
  const [sending, setSending] = useState(false);
  const [approving, setApproving] = useState(false);
  const [making, setMaking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const busyRef = useRef(false);
  const wholeRef = useRef<HTMLInputElement>(null);

  // A fresh read from the server resets the draft to what the server holds (not after our own save).
  const [seenVersion, setSeenVersion] = useState(-1);
  if (seenVersion !== sb.version) {
    setSeenVersion(sb.version);
    setReview(reviewFromServer(sb.state.status === "ready" ? sb.state.board : null));
    setError(null);
  }

  if (sb.state.status === "loading") {
    return (
      <p role="status" className="m-0 p-6 text-sm text-ed-muted">
        {BOARD_LOADING_TEXT}
      </p>
    );
  }
  if (sb.state.status === "error") {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
        <p role="alert" className="m-0 text-sm text-ed-bad">
          {sb.state.message.text}
        </p>
        <button type="button" onClick={sb.reload} className={`${BTN} border-ed-line2 bg-ed-sub text-ed-text ${FOCUS}`}>
          {BOARD_RELOAD_LABEL}
        </button>
      </div>
    );
  }

  const { board, coverage, conceptStatus } = sb.state;
  const shotCount = board?.shots.length ?? 0;
  const rows = buildRows(board, coverage);
  const pendingRows = rows.filter((row) => row.boardPending);
  const dirty = board ? !sameReview(review, reviewFromServer(board), shotCount) : false;
  const counts = board ? reviewCounts(review, shotCount) : null;
  const missing = missingCount(board, coverage);
  const gate = approveGate({ board, coverage, review, dirty, busy: sending || approving || making });
  const whole = review.whole;
  const wholeText = whole.trim();
  const canSend = board ? (counts?.change ?? 0) > 0 || wholeText.length > 0 : wholeText.length > 0;

  const run = async (flag: (on: boolean) => void, work: () => Promise<void>, fallback: string) => {
    if (busyRef.current) return;
    busyRef.current = true;
    flag(true);
    setError(null);
    try {
      await work();
    } catch (err) {
      setError(staffError(err, fallback).text);
    } finally {
      busyRef.current = false;
      flag(false);
    }
  };

  const save = async () => {
    if (!board) return;
    try {
      sb.replaceBoard(await putStoryboardReview(conceptId, reviewBody(review, shotCount)));
    } catch (err) {
      throw new Error(staffError(err, SAVE_FAILED_TEXT).text);
    }
  };

  const send = () =>
    run(setSending, async () => {
      if (board) {
        await save();
        onJob(await reviseStoryboard(conceptId), "revise");
        return;
      }
      // No storyboard yet: the AI rewrites this same idea from the note (no new idea).
      try {
        onJob(await reviseIdea(conceptId, wholeText), "reviseIdea");
      } catch (err) {
        if ((err as { code?: unknown } | null)?.code === "storyboard_exists") sb.reload();
        throw err;
      }
    }, SEND_FAILED_TEXT);

  // A chip decision is kept by the server: "Dùng" is stored, "Bỏ qua" / "Hoàn tác" clear it. "Bỏ qua" shows only here.
  const decide = async (item: SuggestionModel, choice: SuggestChoice | null) => {
    if (!(choice === null && skipped[item.key])) {
      sb.replaceBoard(await putSuggestionUse(conceptId, item.shotIndex, item.position, choice === "used"));
    }
    setSkipped((prev) => ({ ...prev, [item.key]: choice === "skipped" ? true : undefined }));
  };

  const approve = () =>
    run(setApproving, async () => {
      if (dirty) await save();
      onJob(await approveStoryboard(conceptId), "write");
    }, APPROVE_FAILED_TEXT);

  const makeBoard = () => run(setMaking, async () => onJob(await createStoryboard(conceptId), "board"), MAKE_BOARD_FAILED_TEXT);

  const editIdea = (hint: string) => {
    setReview((prev) => ({ ...prev, whole: prev.whole.trim() ? `${prev.whole.trim()}; ${hint}` : hint }));
    wholeRef.current?.focus();
  };

  // Header: the storyboard's own words when there is a storyboard, else the idea card's.
  const parsed = parseIdeaSummary(board?.concept_summary ?? concept?.summary ?? "");
  const strong = strongTransitions(board, rules);
  const fontName = fontPackName(board);
  const fmt = formatLabel(board?.format ?? concept?.format);
  const chips: BoardChip[] = [
    ...(board ? [{ key: "dur", label: CHIP_DURATION, value: secondsText(Math.round(board.duration_ms / 1000)) }] : []),
    ...(fmt ? [{ key: "fmt", label: CHIP_FORMAT, value: fmt }] : []),
    ...(fontName ? [{ key: "font", label: CHIP_FONT, value: fontName }] : []),
    ...(rows.length > 0 ? [{ key: "shots", label: CHIP_SHOTS, value: String(rows.length) }] : []),
    ...(board && strong ? [{ key: "strong", label: CHIP_STRONG, value: `${strong.count}/${strong.max}` }] : []),
  ];
  const cover = board ? (rows.find((row) => row.imageUrl)?.imageUrl ?? null) : (concept?.cover_url ?? null);
  const about = board ? board.summary : parsed.body;

  const header = (
    <StoryboardHeader title={parsed.title} hook={parsed.hook} about={about} coverUrl={cover} chips={chips} compact={Boolean((coverage && !coverage.ok) || pendingRows.length > 0)} />
  );

  // Nothing stored yet: an idea that was proposed without a library check or storyboard.
  if (!board && !coverage) {
    const status = conceptStatus ?? concept?.status ?? null;
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        {header}
        <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
          <div className="text-base font-semibold">{NO_BOARD_TITLE}</div>
          <p className="m-0 max-w-[420px] text-[13px] text-ed-muted">{status === "proposed" || status === null ? NO_BOARD_TEXT : BOARD_NOT_OPEN_TEXT}</p>
          {status === "proposed" || status === null ? (
            <button type="button" disabled={making} aria-busy={making} onClick={() => void makeBoard()} className={`${BTN} min-h-10 border-ed-primary bg-ed-primary px-4 text-white ${FOCUS}`}>
              {MAKE_BOARD_LABEL}
            </button>
          ) : null}
          {timelineId ? (
            <Link href={`/edit?timeline=${encodeURIComponent(timelineId)}`} className="text-sm font-semibold text-ed-accent underline">
              {OPEN_EDITOR_LABEL}
            </Link>
          ) : null}
          {error ? (
            <p role="alert" className="m-0 text-xs text-ed-bad">
              {error}
            </p>
          ) : null}
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {header}
      {coverage || pendingRows.length > 0 ? (
        <CoverageBlock
          conceptId={conceptId}
          coverage={coverage ?? NO_COVERAGE}
          hasBoard={Boolean(board)}
          shotCount={rows.length || coverage?.covered.length || 0}
          onChanged={sb.reload}
          onEditIdea={editIdea}
          onMakeBoard={() => void makeBoard()}
          makingBoard={making}
          pending={pendingRows.map((row) => ({ index: row.index, what: row.what }))}
        />
      ) : null}
      <ul aria-label={shotListAria} className="relative m-0 min-h-0 flex-1 list-none overflow-auto px-[18px] py-2">
        {rows.map((row) => (
          <ShotRow
            key={row.index}
            row={row}
            verdict={review.verdicts[row.index]}
            note={review.notes[row.index] ?? ""}
            onVerdict={(verdict) => setReview((prev) => withVerdict(prev, row.index, verdict))}
            onNote={(text) => setReview((prev) => withNote(prev, row.index, text))}
            skipped={skipped}
            onChoice={decide}
            conceptId={conceptId}
            onCardMade={sb.reload}
          />
        ))}
      </ul>
      <StoryboardFooter
        counts={counts}
        have={!board && coverage ? coverage.covered.length : null}
        missing={missing}
        whole={whole}
        onWhole={(text) => setReview((prev) => ({ ...prev, whole: text }))}
        wholeRef={wholeRef}
        canSend={canSend}
        sending={sending}
        onSend={() => void send()}
        gate={gate}
        approving={approving}
        onApprove={() => void approve()}
        timelineId={timelineId}
        notice={!board && wholeText ? SEND_NO_BOARD_NOTE : null}
        sendHint={canSend ? null : SEND_NEEDS_NOTE_TEXT}
        error={error}
      />
    </div>
  );
}
