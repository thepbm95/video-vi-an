"use client";

import { useEffect, useState, type ReactNode } from "react";
import { getTimelineDetail, type StoryboardOut, type TimelineDetail } from "@/lib/api";
import { staffError } from "@/features/create/v3/staffError";
import { SUGGEST_FLOW_QUESTION, SUGGEST_FLOW_YES } from "@/features/create/storyboard/storyboardText";
import { BTN, FOCUS } from "@/features/create/storyboard/ui";
import CostConfirm from "../CostConfirm";
import HelpButton from "../HelpButton";
import type { StrongStatus } from "../editorModel";
import Suggest3dBlock from "../suggest3d/Suggest3dBlock";
import type { Suggestion3dOut } from "@/lib/api";
import { loadPlanBoard, putSuggestionUse, saveFontPack } from "./planApi";
import {
  FONT_PACK_SAMPLE,
  currentFontPack,
  fontName,
  fontOptions,
  isFontPack,
  isSame3dAsJ3,
  planSuggestions,
  plannedAccent,
  plannedFontPack,
  plannedLook,
  type FontPackCode,
  type PlanSuggestion,
} from "./planModel";
import {
  ACCENT_LABEL,
  AI_EMPTY,
  AI_HELP,
  AI_HELP_ARIA,
  AI_LIST_ARIA,
  AI_LOADING,
  AI_LOAD_FAILED,
  AI_NO_BOARD,
  AI_MOVED_TO_3D,
  AI_TITLE,
  FLOW_CREDITS,
  FONT_LABEL,
  FONT_SELECT_ARIA,
  FONT_LOCKED,
  FONT_PACK_NOTES,
  FONT_SAMPLE_TEXT,
  FONT_SAVED,
  FONT_SAVE_FAILED,
  FONT_SAVING,
  LOOK_LABEL,
  NOT_PLANNED,
  PLAN_HELP,
  PLAN_HELP_ARIA,
  PLAN_TITLE,
  STRONG_LABEL,
  SUGGEST_SAVE_FAILED,
  SUGGEST_SKIP,
  SUGGEST_SKIPPED,
  SUGGEST_UNDO,
  SUGGEST_USE,
  SUGGEST_USED,
  TAG_3D,
  TAG_FLOW,
  aiFontText,
  sceneNumber,
  strongValue,
} from "./planText";

export interface PlanPanelProps {
  /** Kịch bản đang xem (`GET /timelines/{id}`): bộ chữ nằm trong `data.font_pack`. */
  detail: TimelineDetail;
  /** Máy chủ vừa lưu bản kịch bản mới (sau khi đổi bộ chữ). */
  onDetail: (detail: TimelineDetail) => void;
  /** Máy chủ ghi hiệu ứng 3D lên chính video này và bản mới đã đọc lại: làm mới cả bộ sửa (dải cảnh, chữ). Mặc định như `onDetail`. */
  onReloaded?: (detail: TimelineDetail) => void;
  /** Video đã duyệt: chỉ xem. */
  locked?: boolean;
  /** Số chuyển cảnh mạnh của kịch bản đang sửa (luật của máy chủ); null khi chưa có luật. */
  strong?: StrongStatus | null;
}

type BoardState = { status: "loading" } | { status: "error" } | { status: "ready"; board: StoryboardOut | null };

const SECTION = "rounded-[14px] border border-ed-line bg-ed-panel px-3.5 py-3";
const LABEL = "mt-3 block text-xs font-medium text-ed-muted";
const SELECT = `mt-1 min-h-9 w-full rounded-[10px] border border-ed-line2 bg-ed-sub px-2.5 text-sm text-ed-text disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS}`;
const BTN_PRIMARY = `${BTN} min-h-8 border-ed-primary bg-ed-primary px-3 text-xs font-semibold text-white disabled:opacity-[0.48] disabled:text-ed-text ${FOCUS}`;
const BTN_QUIET = `${BTN} min-h-8 border-ed-line2 bg-transparent px-3 text-xs text-ed-text disabled:opacity-[0.48] ${FOCUS}`;
/** "Hoàn tác": chữ gạch chân mờ, một kiểu duy nhất cho mọi thẻ gợi ý (U-polish mục 11). */
const BTN_UNDO = `inline-flex min-h-8 items-center border-0 bg-transparent px-1 text-xs text-ed-muted underline underline-offset-2 hover:text-ed-text disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS}`;

function Heading({ title, helpLabel, children }: { title: string; helpLabel: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <h2 className="m-0 flex-1 text-sm font-semibold">{title}</h2>
      <HelpButton label={helpLabel}>{children}</HelpButton>
    </div>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="mt-2 flex items-center justify-between gap-2 text-xs">
      <span className="text-ed-muted">{label}</span>
      <span className="flex items-center gap-1.5 font-semibold text-ed-accent">{children}</span>
    </div>
  );
}

function VisualPlan({ detail, onDetail, locked, strong, board }: PlanPanelProps & { locked: boolean; board: StoryboardOut | null }) {
  const current = currentFontPack(detail);
  const [pending, setPending] = useState<FontPackCode | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const shown = pending ?? current;
  const planned = plannedFontPack(board);
  const look = plannedLook(board);
  const accent = plannedAccent(board);

  const change = async (value: string) => {
    if (!isFontPack(value) || value === current || pending) return;
    setPending(value);
    setSaved(false);
    setError(null);
    try {
      onDetail(await saveFontPack(detail, value));
      setSaved(true);
    } catch (err) {
      setError(staffError(err, FONT_SAVE_FAILED).text);
    } finally {
      setPending(null);
    }
  };

  return (
    <section className={SECTION} aria-label={PLAN_TITLE}>
      <Heading title={PLAN_TITLE} helpLabel={PLAN_HELP_ARIA}>
        {PLAN_HELP}
      </Heading>
      <label htmlFor="plan-font-pack" className={LABEL}>
        {FONT_LABEL}
      </label>
      <select id="plan-font-pack" aria-label={FONT_SELECT_ARIA} value={shown} disabled={locked || pending !== null} onChange={(event) => void change(event.target.value)} className={SELECT}>
        {fontOptions().map((option) => (
          <option key={option.code} value={option.code}>
            {option.label}
          </option>
        ))}
      </select>
      <p
        data-testid="font-sample"
        style={{ fontFamily: FONT_PACK_SAMPLE[shown].family, fontWeight: FONT_PACK_SAMPLE[shown].weight, fontVariationSettings: FONT_PACK_SAMPLE[shown].variation }}
        className="mb-0 mt-2 rounded-[10px] bg-ed-sel px-2 py-2.5 text-center text-2xl leading-tight text-ed-text"
      >
        {FONT_SAMPLE_TEXT}
      </p>
      <p className="mb-0 mt-1.5 text-xs text-ed-muted">{FONT_PACK_NOTES[shown]}</p>
      {pending ? (
        <p role="status" className="mb-0 mt-1 text-xs text-ed-muted">
          {FONT_SAVING}
        </p>
      ) : saved ? (
        <p role="status" className="mb-0 mt-1 text-xs text-ed-ok">
          {FONT_SAVED}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="mb-0 mt-1 text-xs text-ed-bad">
          {error}
        </p>
      ) : null}
      {locked ? <p className="mb-0 mt-1 text-xs text-ed-faint">{FONT_LOCKED}</p> : null}
      {planned && planned !== current ? <p className="mb-0 mt-1.5 text-xs text-ed-accent">{aiFontText(fontName(planned))}</p> : null}
      <Row label={LOOK_LABEL}>{look ?? <span className="font-normal text-ed-faint">{NOT_PLANNED}</span>}</Row>
      <Row label={ACCENT_LABEL}>
        {accent ? (
          <>
            {accent.color ? <span aria-hidden="true" className="inline-block h-3 w-3 rounded-full border border-ed-line2" style={{ background: accent.color }} /> : null}
            {accent.label}
          </>
        ) : (
          <span className="font-normal text-ed-faint">{NOT_PLANNED}</span>
        )}
      </Row>
      {strong ? <Row label={STRONG_LABEL}>{strongValue(strong.used, strong.max)}</Row> : null}
    </section>
  );
}

function Suggestion({
  item,
  skipped,
  locked,
  onChoice,
}: {
  item: PlanSuggestion;
  skipped: boolean;
  locked: boolean;
  onChoice: (item: PlanSuggestion, choice: "used" | "skipped" | null) => Promise<void>;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const flow = item.kind === "flow";
  const choice = item.used ? "used" : skipped ? "skipped" : null;

  const choose = async (next: "used" | "skipped" | null) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await onChoice(item, next);
    } catch (err) {
      setError(staffError(err, SUGGEST_SAVE_FAILED).text);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className={`rounded-[10px] border bg-ed-sub p-2.5 ${flow ? "border-ed-cost/40" : "border-ed-line"}`}>
      <div className="flex items-center justify-between gap-2">
        <span
          className={`rounded-full border px-2 text-xs leading-5 ${flow ? "border-ed-cost/45 bg-ed-cost/10 text-ed-cost" : "border-ed-free/45 bg-ed-free/10 text-ed-free"}`}
        >
          {flow ? TAG_FLOW : TAG_3D}
        </span>
        <span className="text-xs text-ed-muted">{sceneNumber(item.number)}</span>
      </div>
      <p className="my-1.5 text-[13px] font-medium" title={item.reason || undefined}>
        {item.label}
      </p>
      {confirming ? (
        <CostConfirm
          cost={FLOW_CREDITS}
          question={SUGGEST_FLOW_QUESTION}
          yesLabel={SUGGEST_FLOW_YES}
          onConfirm={() => {
            setConfirming(false);
            void choose("used");
          }}
          onCancel={() => setConfirming(false)}
        />
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          {choice ? (
            <>
              <span className="flex-1 text-xs text-ed-accent">{choice === "used" ? SUGGEST_USED : SUGGEST_SKIPPED}</span>
              <button type="button" disabled={busy || locked} onClick={() => void choose(null)} className={BTN_UNDO}>
                {SUGGEST_UNDO}
              </button>
            </>
          ) : (
            <>
              <span className="flex-1" />
              <button type="button" disabled={busy || locked} onClick={() => (flow ? setConfirming(true) : void choose("used"))} className={BTN_PRIMARY}>
                {SUGGEST_USE}
              </button>
              <button type="button" disabled={busy || locked} onClick={() => void choose("skipped")} className={BTN_QUIET}>
                {SUGGEST_SKIP}
              </button>
            </>
          )}
        </div>
      )}
      {error ? (
        <p role="alert" className="mb-0 mt-1.5 text-xs text-ed-bad">
          {error}
        </p>
      ) : null}
    </li>
  );
}

function AiSuggestions({
  state,
  conceptId,
  locked,
  onBoard,
  j3Items,
}: {
  state: BoardState;
  conceptId: string;
  locked: boolean;
  onBoard: (board: StoryboardOut) => void;
  j3Items: readonly Suggestion3dOut[];
}) {
  // Máy chủ chỉ giữ "Dùng"; "Bỏ qua" chỉ hiện ở đây (như bảng phân cảnh).
  const [skipped, setSkipped] = useState<Record<string, boolean>>({});
  // Mục vừa Dùng / Bỏ qua / Hoàn tác trong phiên: giữ hiện để chọn lại tại chỗ, kể cả khi khối 3D đã có (K3 vòng 3).
  const [touched, setTouched] = useState<Record<string, boolean>>({});

  const decide = async (item: PlanSuggestion, choice: "used" | "skipped" | null) => {
    if (!(choice === null && skipped[item.key])) {
      onBoard(await putSuggestionUse(conceptId, item.shotIndex, item.position, choice === "used"));
    }
    setSkipped((prev) => ({ ...prev, [item.key]: choice === "skipped" }));
    setTouched((prev) => ({ ...prev, [item.key]: true }));
  };

  const all = state.status === "ready" ? planSuggestions(state.board) : [];
  // Gợi ý trùng (cùng cảnh, cùng hiệu ứng) với khối "Gợi ý hiệu ứng 3D" chỉ hiện ở khối đó (K3).
  // Mục đã Dùng (hoặc đã Bỏ qua ngay tại đây) luôn hiện để hoàn tác; mục chưa chọn gì thì chỉ ẩn khi khối 3D đã có.
  const items = all.filter((item) => item.used || skipped[item.key] || touched[item.key] || !isSame3dAsJ3(item, j3Items));
  const movedTo3d = all.length > 0 && items.length === 0;
  return (
    <section className={SECTION} aria-label={AI_TITLE}>
      <Heading title={AI_TITLE} helpLabel={AI_HELP_ARIA}>
        {AI_HELP}
      </Heading>
      {state.status === "loading" ? (
        <p role="status" className="mb-0 mt-2 text-xs text-ed-muted">
          {AI_LOADING}
        </p>
      ) : state.status === "error" ? (
        <p role="alert" className="mb-0 mt-2 text-xs text-ed-bad">
          {AI_LOAD_FAILED}
        </p>
      ) : state.board === null ? (
        <p className="mb-0 mt-2 text-xs text-ed-muted">{AI_NO_BOARD}</p>
      ) : items.length === 0 ? (
        <p className="mb-0 mt-2 text-xs text-ed-muted">{movedTo3d ? AI_MOVED_TO_3D : AI_EMPTY}</p>
      ) : (
        <ul aria-label={AI_LIST_ARIA} className="m-0 mt-2 flex list-none flex-col gap-2 p-0">
          {items.map((item) => (
            <Suggestion key={item.key} item={item} skipped={skipped[item.key] === true} locked={locked} onChoice={decide} />
          ))}
        </ul>
      )}
    </section>
  );
}

/**
 * Cột trái chế độ Đầy đủ của màn biên tập (task U-left, thiết kế v3): "Kế hoạch hình ảnh" (bộ chữ đổi được, kiểu chữ và màu nhấn AI đã
 * chọn, số chuyển cảnh mạnh), "Gợi ý từ AI" (3D miễn phí, cảnh Flow tốn lượt; Dùng / Bỏ qua; Flow luôn hỏi lại, chưa tạo ngay) và
 * "Gợi ý hiệu ứng 3D" (J3-web: hỏi AI chỗ hợp dùng 3D trên video đã có bản duyệt; ẩn khi máy chủ từ chối).
 * Bảng phân cảnh (kế hoạch hình ảnh và gợi ý) đọc theo mã ý tưởng của kịch bản.
 */
export default function PlanPanel({ detail, onDetail, onReloaded, locked = false, strong = null }: PlanPanelProps) {
  const conceptId = detail.concept_id;
  const [state, setState] = useState<BoardState>({ status: "loading" });
  // Gợi ý 3D đang có ở khối "Gợi ý hiệu ứng 3D": để ẩn mục trùng ở Gợi ý từ AI (K3).
  const [j3Items, setJ3Items] = useState<Suggestion3dOut[]>([]);

  useEffect(() => {
    let cancelled = false;
    setState({ status: "loading" });
    loadPlanBoard(conceptId).then(
      (board) => {
        if (!cancelled) setState({ status: "ready", board });
      },
      () => {
        if (!cancelled) setState({ status: "error" });
      }
    );
    return () => {
      cancelled = true;
    };
  }, [conceptId]);

  // Máy chủ ghi hiệu ứng 3D lên chính video này: lấy lại bản mới nhất.
  const reloadDetail = () => {
    void Promise.resolve(getTimelineDetail(detail.id)).then(
      (next) => {
        if (next) (onReloaded ?? onDetail)(next);
      },
      () => undefined
    );
  };

  const board = state.status === "ready" ? state.board : null;
  return (
    <>
      <VisualPlan detail={detail} onDetail={onDetail} locked={locked} strong={strong} board={board} />
      <AiSuggestions key={conceptId} state={state} conceptId={conceptId} locked={locked} j3Items={j3Items} onBoard={(next) => setState({ status: "ready", board: next })} />
      <Suggest3dBlock timelineId={detail.id} onChanged={reloadDetail} renderApproved={detail.render_status === "approved"} onItems={setJ3Items} />
    </>
  );
}
