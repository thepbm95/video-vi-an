"use client";

/**
 * Tab "Lời & chữ" (task U5): sân khấu 9:16 với mọi dòng chữ, danh sách chữ, panel chữ, và ô sửa chú thích / lời đọc.
 *
 * - Chữ trên khung: kéo, đổi cỡ, xoay (Stage); bấm đúp hoặc Enter để sửa tại chỗ; thêm / xoá chữ.
 * - Chữ cũ chưa có placement: điểm xuất phát lấy từ vị trí cũ; chỉ khi người dùng kéo / đổi cỡ / xoay mới ghi placement.
 * - Chữ mở đầu và chú thích đi qua `editTimelineText` (PATCH có sẵn). Chữ khác chưa có đường lưu riêng:
 *   thay đổi báo ra ngoài qua `onOverlaysChange` (`TextView` nối với `PATCH /timelines/{id}/overlays`).
 * - Danh sách kiểu chữ, màu nhấn, kiểu hiện do nơi gọi đưa vào (`options`), không ghi cứng ở đây.
 */
import { useEffect, useReducer, useRef, useState, type ReactNode } from "react";
import ScriptTextEditor, { type ScriptSaveState } from "@/features/create/ScriptTextEditor";
import { readTimelinePlan } from "@/features/create/timelinePlan";
import { editTimelineText, type TimelineDetail } from "@/lib/api";
import { friendlyError, type FriendlyMessage } from "@/lib/labels";
import type { EditorTextOverlay, TextOptions } from "../editorFixtures.types";
import HelpButton from "../HelpButton";
import Stage from "../stage/Stage";
import { useBodyHeight } from "../bodyFit";
import { STAGE_WIDTH, fitStageWidth, stageHeightFor } from "../stage/stageGeometry";
import { BODY_ASIDE, BODY_GRID } from "../bodyLayout";
import { useMoreBelow } from "../useMoreBelow";
import TextPanel from "./TextPanel";
import { TEXT_HELP_ARIA, TEXT_HELP_TEXT } from "./textText";
import {
  MAX_OVERLAY_CHARS,
  blankIndexes,
  createTextState,
  hookIndex,
  hookNeedsSave,
  newOverlayRange,
  visibleOverlayIndexes,
  placementOf,
  readEditorOverlays,
  stageIdOf,
  stageItemIndex,
  stageItems,
  textReducer,
  toOverlaysPayload,
} from "./textModel";

export interface TextTabProps {
  timelineId: string;
  /** Kịch bản đang biên tập (`EditorTimelineDetail` gán được vào đây). */
  detail: Pick<TimelineDetail, "data" | "hook" | "caption">;
  options: TextOptions;
  /** Video đã được duyệt: chỉ xem. */
  locked?: boolean;
  /**
   * Mốc đang xem của video (ms): chữ thêm mới bắt đầu từ đây, và sân khấu chỉ hiện chữ đang hiện ở mốc này.
   * Không truyền thì sân khấu hiện mọi chữ (như trước).
   */
  currentMs?: number;
  /** Đang phát: sân khấu theo mốc xem; không phát và có `sceneRange` thì theo khoảng của cảnh đang chọn. */
  playing?: boolean;
  /** Khoảng của cảnh đang chọn (ms). */
  sceneRange?: { startMs: number; endMs: number } | null;
  /** Bấm một chữ chưa hiện ở giờ này trong danh sách: nhảy tới giờ bắt đầu của chữ đó (ms). */
  onSeek?: (ms: number) => void;
  imageUrl?: string | null;
  /** Công tắc thẻ kết của video (TextView đưa vào): đứng ngay dưới danh sách chữ, trong vùng cuộn của cột phải. */
  endCard?: ReactNode;
  /** Thanh lưu ghim ở cuối cột phải (TextView đưa vào: một nút "Lưu chữ đã sửa" cho cả chữ trên khung, chú thích và lời đọc). */
  footer?: ReactNode;
  /** Có thì ô chú thích / lời đọc không tự vẽ nút lưu riêng: trạng thái lưu của nó báo ra đây để nơi gọi lưu chung. */
  onScriptSave?: (state: ScriptSaveState) => void;
  /** Chú thích, lời đọc hoặc chữ mở đầu đã lưu xong qua `editTimelineText`. */
  onSaved?: (detail: TimelineDetail, changed: { voiceover: boolean }) => void;
  /** Bản chữ đang sửa (đã nén khoá mới rỗng) mỗi khi đổi. */
  onOverlaysChange?: (overlays: EditorTextOverlay[]) => void;
}

const ROLE_LABELS: Record<EditorTextOverlay["style"], string> = {
  hook_primary: "Chữ mở đầu",
  body: "Chữ trên cảnh",
  cta: "Lời kêu gọi",
};

const seconds = (ms: number): string => (ms / 1000).toFixed(1).replace(".", ",");

/** Nhãn dòng chữ trong danh sách: "Chữ trên cảnh · hiện lúc 3,2–6,0 giây". */
const overlayCaption = (role: string, startMs: number, endMs: number): string => `${role} · hiện lúc ${seconds(startMs)}–${seconds(endMs)} giây`;

const SAVE_FAILED = "Không lưu được chữ. Thử lại.";
/** Phần dưới khung 9:16 trong Stage: khoảng cách 8px + nút "Vùng an toàn" 36px. */
const STAGE_EXTRA_PX = 44;

export default function TextTab({ timelineId, detail, options, locked = false, currentMs, playing = false, sceneRange = null, onSeek, imageUrl = null, endCard, footer, onScriptSave, onSaved, onOverlaysChange }: TextTabProps) {
  const [state, dispatch] = useReducer(textReducer, undefined, () => createTextState(readEditorOverlays(detail)));
  const [editing, setEditing] = useState<{ index: number; before: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<FriendlyMessage | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  // Báo ra ngoài khi bản chữ đổi (không báo bản dựng đầu; so theo bản gốc nên chế độ dev chạy hiệu ứng hai lần cũng không báo oan).
  const initialOverlays = useRef(state.overlays);
  useEffect(() => {
    if (state.overlays === initialOverlays.current) return;
    onOverlaysChange?.(toOverlaysPayload(state));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.overlays]);

  // Khung 9:16 co theo chiều cao thân (U14-fit); 44px dành cho nút "Vùng an toàn" dưới khung (khoảng cách 8 + nút 36).
  const bodyHeight = useBodyHeight();
  const [scrollRef, scrollMore] = useMoreBelow<HTMLDivElement>();
  const stageWidth = fitStageWidth(bodyHeight, STAGE_EXTRA_PX) ?? STAGE_WIDTH;
  const plan = readTimelinePlan(detail);
  const selected = state.selected !== null ? state.overlays[state.selected] : undefined;
  const visible = { currentMs, playing, sceneRange };
  const shown = visibleOverlayIndexes(state.overlays, visible);
  const items = stageItems(state, visible);
  const selectedOnStage = state.selected !== null && items.some((item) => item.id === stageIdOf(state.selected as number));
  const blank = blankIndexes(state);
  const needsSave = hookNeedsSave(state);

  const saveHook = async () => {
    const at = hookIndex(state.overlays);
    if (at < 0 || locked || saving) return;
    const text = state.overlays[at].text.trim();
    if (text === "") return;
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const next = await editTimelineText(timelineId, { hook: text });
      const server = readEditorOverlays(next);
      dispatch({ type: "hookSaved", text, server: server[hookIndex(server)] ?? null });
      setMessage("Đã lưu chữ mở đầu.");
      onSaved?.(next, { voiceover: false });
    } catch (err) {
      setError(friendlyError(err, SAVE_FAILED));
    } finally {
      setSaving(false);
    }
  };

  const total = typeof detail.data?.target_duration_ms === "number" ? (detail.data.target_duration_ms as number) : Math.max(0, ...state.overlays.map((o) => o.end_ms));

  const openEditor = (index: number) => {
    if (locked || index < 0 || index >= state.overlays.length) return;
    dispatch({ type: "select", index });
    setEditing({ index, before: state.overlays[index].text });
  };

  const closeEditor = (save: boolean) => {
    const open = editing;
    setEditing(null);
    if (!open) return;
    if (!save) {
      dispatch({ type: "setText", index: open.index, text: open.before });
      return;
    }
    if (open.index === hookIndex(state.overlays) && needsSave) void saveHook();
  };

  const stageEditable = !locked;
  const editingOverlay = editing ? state.overlays[editing.index] : undefined;
  const editingPlacement = editingOverlay ? placementOf(editingOverlay) : null;

  return (
    <div className={BODY_GRID}>
      <div className="relative inline-block self-start justify-self-center">
        <Stage
          items={items}
          selectedId={selectedOnStage && state.selected !== null ? stageIdOf(state.selected) : null}
          onSelect={(id) => dispatch({ type: "select", index: id === null ? null : stageItemIndex(id) })}
          onChange={(id, placement) => {
            const index = stageItemIndex(id);
            if (index !== null) dispatch({ type: "setPlacement", index, placement });
          }}
          onEditText={(id) => {
            const index = stageItemIndex(id);
            if (index !== null) openEditor(index);
          }}
          imageUrl={imageUrl}
          width={stageWidth}
          editable={stageEditable}
        />
        {editing && editingOverlay && editingPlacement && (
          <input
            type="text"
            autoFocus
            aria-label="Sửa chữ trên khung"
            maxLength={MAX_OVERLAY_CHARS}
            value={editingOverlay.text}
            onChange={(event) => dispatch({ type: "setText", index: editing.index, text: event.target.value })}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                closeEditor(true);
              } else if (event.key === "Escape") {
                event.preventDefault();
                closeEditor(false);
              }
            }}
            onBlur={() => setEditing(null)}
            className="absolute z-10 rounded-lg border border-[#DDC5A5] bg-[#201A17]/95 px-2 py-1 text-center text-sm text-[#F5EFE8]"
            style={{
              left: `${editingPlacement.x * 100}%`,
              top: `${Math.min(editingPlacement.y, 1) * stageHeightFor(stageWidth)}px`,
              width: "80%",
              transform: "translate(-50%,-50%)",
            }}
          />
        )}
      </div>

      <aside
        aria-label="Chữ và lời trên video"
        className={BODY_ASIDE}
        style={bodyHeight === null ? undefined : { maxHeight: bodyHeight }}
      >
        <div ref={scrollRef} className={`ed-scroll-bar min-h-0 flex-1 space-y-3 overflow-y-auto pr-1 ${scrollMore ? "ed-more-below" : ""}`}>
          <section className="space-y-2 rounded-2xl border border-[rgba(221,197,165,0.12)] bg-[#2A221E] p-4">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="flex-1 text-sm font-bold text-[#F5EFE8]">Chữ trên video</h3>
              <HelpButton label={TEXT_HELP_ARIA}>{TEXT_HELP_TEXT}</HelpButton>
              <button
                type="button"
                disabled={locked}
                onClick={() => {
                  const { startMs, endMs } = newOverlayRange(currentMs ?? 0, total);
                  dispatch({ type: "add", startMs, endMs });
                  setMessage(null);
                  setError(null);
                }}
                className="min-h-9 rounded-xl border border-[#DDC5A5] bg-[rgba(221,197,165,0.14)] px-3 text-xs font-semibold text-[#F5EFE8] disabled:opacity-[0.48]"
              >
                Thêm chữ
              </button>
            </div>
            {state.overlays.length === 0 ? (
              <p className="text-xs text-[#BFB3A6]">Chưa có chữ nào trên video.</p>
            ) : (
              <ul aria-label="Chữ trên video" className="space-y-1">
                {state.overlays.map((overlay, index) => {
                  const dimmed = shown !== null && !shown.includes(index);
                  return (
                    <li key={index}>
                      <button
                        type="button"
                        aria-pressed={state.selected === index}
                        data-dimmed={dimmed ? "true" : undefined}
                        onClick={() => {
                          dispatch({ type: "select", index });
                          if (dimmed) onSeek?.(overlay.start_ms);
                        }}
                        className={`w-full rounded-xl border px-3 py-2 text-left text-sm ${state.selected === index ? "border-[#DDC5A5] bg-[rgba(221,197,165,0.1)]" : "border-[rgba(221,197,165,0.2)] bg-[#201A17]"} ${dimmed ? "text-[#D8CEC3]" : "text-[#F5EFE8]"}`}
                      >
                        <span className="block text-xs text-[#BFB3A6]">{overlayCaption(ROLE_LABELS[overlay.style], overlay.start_ms, overlay.end_ms)}</span>
                        <span className="block truncate">{overlay.text.trim() === "" ? "Chữ trống" : overlay.text}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
            {blank.length > 0 && <p className="text-xs text-[#D9774A]">Có chữ để trống: hãy nhập chữ hoặc xoá dòng đó.</p>}
          </section>

          {endCard}

          {selected && state.selected !== null ? (
            <TextPanel
              overlay={selected}
              index={state.selected}
              options={options}
              onAction={dispatch}
              locked={locked}
              hookNeedsSave={needsSave}
              saving={saving}
              error={error}
              message={message}
              onSaveHook={() => void saveHook()}
            />
          ) : null}

          <ScriptTextEditor
            timelineId={timelineId}
            hook={detail.hook}
            caption={detail.caption}
            voiceover={plan.voiceover}
            locked={locked}
            hideHook
            theme="editor"
            hideSave={Boolean(onScriptSave)}
            registerSave={onScriptSave}
            onSaved={(next, changed) => onSaved?.(next, changed)}
          />
        </div>
        {footer}
      </aside>
    </div>
  );
}
