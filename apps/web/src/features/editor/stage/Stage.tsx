"use client";

/**
 * Sân khấu 9:16 (task U4): kéo để dời, kéo 4 góc để đổi cỡ, kéo chấm tròn để xoay (±30°), bấm đúp để sửa lời,
 * phím mũi tên để dời nhẹ, vẽ vùng an toàn. Mọi phép tính nằm ở stageGeometry.ts; ở đây chỉ nối con trỏ với hàm thuần.
 *
 * Component chỉ giữ trạng thái kéo; vị trí do nơi gọi giữ (controlled): `onChange` bắn liên tục khi kéo,
 * `onCommit` bắn một lần khi thả (nơi gọi dùng nó để ghi nhận một thay đổi chờ gửi).
 */
import { useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
import type { EffectSlot, Placement } from "../editorFixtures.types";
import {
  STAGE_HEIGHT,
  STAGE_WIDTH,
  formatAngle,
  isCentreInSafeZone,
  movePlacement,
  nudgePlacement,
  rotateFromDrag,
  safeZoneInsets,
  scaleFromDrag,
  stageHeightFor,
  stageScaleFor,
  type Point,
} from "./stageGeometry";

export type StageItemKind = "text" | EffectSlot | "checklist";

export interface StageItem {
  id: string;
  kind: StageItemKind;
  /** Chữ hiện trên sân khấu (với hiệu ứng: tên hiệu ứng bằng tiếng Việt do nơi gọi truyền). */
  label: string;
  placement: Placement;
  /** Cỡ chữ gốc trên sân khấu 380 rộng (px), trước khi nhân `placement.scale`. */
  baseSizePx?: number;
}

export interface StageProps {
  items: StageItem[];
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  /** Bắn liên tục khi đang kéo (vật đã được kẹp vào giới hạn). */
  onChange: (id: string, placement: Placement) => void;
  /** Bắn một lần khi thả chuột/ngón tay, chỉ khi vị trí đã đổi. */
  onCommit?: (id: string, placement: Placement) => void;
  /** Bấm đúp (hoặc Enter) vào một dòng chữ. */
  onEditText?: (id: string) => void;
  imageUrl?: string | null;
  imageAlt?: string;
  /** Chiều rộng vẽ (px); chiều cao theo tỉ lệ 9:16. Mặc định 380 như thiết kế. */
  width?: number;
  /** false: chỉ xem, không chọn/kéo được. */
  editable?: boolean;
  /** Vùng an toàn có hiện ngay từ đầu không (mặc định có). */
  defaultSafeZone?: boolean;
  /** Hiện nút "Vùng an toàn" dưới sân khấu (mặc định có). */
  showSafeZoneToggle?: boolean;
}

type DragMode = "move" | "scale" | "rotate";

interface DragState {
  mode: DragMode;
  id: string;
  start: Point;
  rect: DOMRect;
  base: Placement;
  last: Placement | null;
}

const DOUBLE_TAP_MS = 380;
const DEFAULT_TEXT_PX = 22;
const HANDLE_PX = 12;

const CORNERS = [
  { key: "nw", left: "-6px", top: "-6px", cursor: "nwse-resize" },
  { key: "ne", left: "calc(100% + 6px)", top: "-6px", cursor: "nesw-resize" },
  { key: "sw", left: "-6px", top: "calc(100% + 6px)", cursor: "nesw-resize" },
  { key: "se", left: "calc(100% + 6px)", top: "calc(100% + 6px)", cursor: "nwse-resize" },
] as const;

const TIP_SELECTED = "Kéo để dời · kéo góc để đổi cỡ · kéo chấm tròn để xoay";
const TIP_EDIT = " · bấm đúp để sửa chữ";
const TIP_OUTSIDE = "Vị trí này nằm ngoài vùng an toàn: có thể bị nút bấm của TikTok che.";
const SAFE_ZONE_LABEL = "Vùng an toàn";

const samePlacement = (a: Placement, b: Placement) =>
  a.x === b.x && a.y === b.y && a.scale === b.scale && a.rotation === b.rotation;

/** Viền ấm mảnh (vòng 1px, không làm lệch toạ độ kéo) và bóng sâu cho sân khấu tối. */
const STAGE_SHADOW = "0 0 0 1px rgba(221,197,165,0.12), 0 12px 40px rgba(0,0,0,0.45)";

const TEXT_SHADOW = "2px 2px 0 #6E453B,-2px -2px 0 #6E453B,2px -2px 0 #6E453B,-2px 2px 0 #6E453B";

export default function Stage({
  items,
  selectedId,
  onSelect,
  onChange,
  onCommit,
  onEditText,
  imageUrl = null,
  imageAlt = "",
  width = STAGE_WIDTH,
  editable = true,
  defaultSafeZone = true,
  showSafeZoneToggle = true,
}: StageProps) {
  const drag = useRef<DragState | null>(null);
  const lastTap = useRef<{ id: string; at: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const [safe, setSafe] = useState(defaultSafeZone);
  const [failedImage, setFailedImage] = useState<string | null>(null);
  const imageBroken = imageUrl !== null && failedImage === imageUrl;

  const height = stageHeightFor(width);
  const insets = safeZoneInsets();
  const selected = items.find((entry) => entry.id === selectedId) ?? null;

  const finish = () => {
    const state = drag.current;
    drag.current = null;
    setDragging(false);
    if (state?.last && !samePlacement(state.last, state.base)) onCommit?.(state.id, state.last);
  };

  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!editable) return;
    const target = event.target as HTMLElement;
    const element = target.closest?.("[data-drag]") as HTMLElement | null;
    const spec = element?.getAttribute("data-drag") ?? "";
    const colon = spec.indexOf(":");
    const mode = spec.slice(0, colon) as DragMode;
    const id = spec.slice(colon + 1);
    const item = colon > 0 ? items.find((entry) => entry.id === id) : undefined;
    if (!item || (mode !== "move" && mode !== "scale" && mode !== "rotate")) {
      lastTap.current = null;
      onSelect(null);
      return;
    }
    if (mode === "move" && item.kind === "text" && onEditText) {
      const now = Date.now();
      const previous = lastTap.current;
      lastTap.current = { id, at: now };
      if (previous && previous.id === id && now - previous.at < DOUBLE_TAP_MS) {
        lastTap.current = null;
        onSelect(id);
        onEditText(id);
        return;
      }
    }
    drag.current = {
      mode,
      id,
      start: { x: event.clientX, y: event.clientY },
      rect: event.currentTarget.getBoundingClientRect(),
      base: item.placement,
      last: null,
    };
    // jsdom (và vài trình duyệt cũ) không có hoặc ném lỗi ở setPointerCapture: kéo vẫn chạy được.
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      /* bỏ qua */
    }
    event.preventDefault();
    onSelect(id);
    setDragging(true);
  };

  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const state = drag.current;
    if (!state) return;
    const current = { x: event.clientX, y: event.clientY };
    const { rect } = state;
    const centre = { x: rect.left + state.base.x * rect.width, y: rect.top + state.base.y * rect.height };
    const next =
      state.mode === "move"
        ? movePlacement(state.base, current.x - state.start.x, current.y - state.start.y, { width: rect.width, height: rect.height })
        : state.mode === "scale"
          ? scaleFromDrag(state.base, centre, state.start, current)
          : rotateFromDrag(state.base, centre, state.start, current);
    state.last = next;
    onChange(state.id, next);
  };

  const onItemKeyDown = (event: KeyboardEvent<HTMLDivElement>, item: StageItem) => {
    if (!editable) return;
    if (event.key === "Enter" && item.kind === "text" && onEditText) {
      event.preventDefault();
      onEditText(item.id);
      return;
    }
    const next = nudgePlacement(item.placement, event.key, event.shiftKey);
    if (!next) return;
    event.preventDefault();
    onSelect(item.id);
    onChange(item.id, next);
    if (!samePlacement(next, item.placement)) onCommit?.(item.id, next);
  };

  let tip = "";
  if (editable && items.length > 0 && !dragging) {
    // Chưa chọn chữ nào thì không hiện thanh gợi ý đè lên khung (danh sách chữ bên cạnh đã đủ hướng dẫn); chỉ nhắc khi đã chọn.
    if (!selected) tip = "";
    else if (!isCentreInSafeZone(selected.placement)) tip = TIP_OUTSIDE;
    else tip = TIP_SELECTED + (onEditText && selected.kind === "text" ? TIP_EDIT : "");
  }

  return (
    <div className="inline-flex flex-col items-center gap-2">
      <div
        data-testid="stage"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={finish}
        onPointerCancel={finish}
        className={`relative overflow-hidden rounded-xl select-none ${imageBroken ? "bg-[#2A221E]" : imageUrl ? "bg-black" : "bg-[#0F0C0A]"}`}
        style={{ width, height, touchAction: "none", boxShadow: STAGE_SHADOW }}
      >
        <div className="absolute left-0 top-0" style={{ width: STAGE_WIDTH, height: STAGE_HEIGHT, transform: `scale(${stageScaleFor(width)})`, transformOrigin: "0 0" }}>
          {imageUrl && !imageBroken ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={imageUrl} alt={imageAlt} draggable={false} onError={() => setFailedImage(imageUrl)} className="pointer-events-none absolute inset-0 h-full w-full object-cover" />
          ) : null}
          {imageBroken ? (
            // Ảnh cảnh không tải được: khung chờ như dải cảnh (U-polish vòng 3), không để biểu tượng ảnh rách của trình duyệt.
            <svg aria-hidden="true" data-testid="stage-placeholder" viewBox="0 0 24 24" className="pointer-events-none absolute left-1/2 top-1/2 h-24 w-24 -translate-x-1/2 -translate-y-1/2" fill="none" stroke="#BFB3A6" strokeWidth="0.6" strokeLinecap="round" strokeLinejoin="round">
              <rect x="4" y="3" width="16" height="18" rx="2.5" />
              <path d="M4 16l4.5-4.5 3.5 3.5 3-3 5 5" />
              <circle cx="9" cy="8.5" r="1.2" />
            </svg>
          ) : null}
          {safe ? (
            <div
              data-testid="safe-zone"
              className="pointer-events-none absolute rounded-md border border-dashed border-[#F5EFE8]/45"
              style={{ left: `${insets.left}%`, top: `${insets.top}%`, right: `${insets.right}%`, bottom: `${insets.bottom}%` }}
            />
          ) : null}
          {items.map((entry) => {
            const isSelected = editable && entry.id === selectedId;
            const { x, y, scale, rotation } = entry.placement;
            const outside = !isCentreInSafeZone(entry.placement);
            const isText = entry.kind === "text";
            return (
              <div
                key={entry.id}
                data-drag={`move:${entry.id}`}
                data-outside-safe={isSelected && outside ? "true" : undefined}
                role={editable ? "button" : undefined}
                tabIndex={editable ? 0 : undefined}
                aria-pressed={editable ? isSelected : undefined}
                onKeyDown={(event) => onItemKeyDown(event, entry)}
                className={isText ? "absolute text-center font-extrabold leading-tight text-white" : "absolute rounded-lg border border-dashed border-[#F5EFE8]/70 bg-black/30 px-2 py-1 text-center font-semibold text-white"}
                style={{
                  left: `${x * 100}%`,
                  top: `${y * 100}%`,
                  transform: `translate(-50%,-50%) rotate(${rotation}deg)`,
                  fontSize: `${(entry.baseSizePx ?? DEFAULT_TEXT_PX) * scale}px`,
                  width: "max-content",
                  maxWidth: 340,
                  cursor: editable ? "move" : "default",
                  textShadow: isText ? TEXT_SHADOW : undefined,
                  whiteSpace: "pre-wrap",
                }}
              >
                {entry.label}
                {isSelected ? (
                  <>
                    <span className="pointer-events-none absolute -inset-1.5 border border-dashed border-[#DDC5A5]" />
                    {CORNERS.map((corner) => (
                      <span
                        key={corner.key}
                        data-drag={`scale:${entry.id}`}
                        className="absolute rounded-sm border-2 border-[#161210] bg-[#DDC5A5]"
                        style={{ left: corner.left, top: corner.top, width: HANDLE_PX, height: HANDLE_PX, transform: "translate(-50%,-50%)", cursor: corner.cursor, textShadow: "none" }}
                      />
                    ))}
                    <span className="pointer-events-none absolute left-1/2 h-6 w-px bg-[#DDC5A5]" style={{ top: -30 }} />
                    <span
                      data-drag={`rotate:${entry.id}`}
                      aria-hidden="true"
                      className="absolute left-1/2 h-4 w-4 rounded-full border-2 border-[#161210] bg-[#DDC5A5]"
                      style={{ top: -44, marginLeft: -8, cursor: "grab" }}
                    />
                    <span
                      className="pointer-events-none absolute rounded-md bg-[#161210]/85 px-1.5 py-px text-xs font-semibold text-[#F5EFE8]"
                      style={{ left: "calc(50% + 14px)", top: -46, textShadow: "none" }}
                    >
                      {formatAngle(rotation)}
                    </span>
                  </>
                ) : null}
              </div>
            );
          })}
        </div>
        {tip ? (
          <span role="status" className="pointer-events-none absolute inset-x-2 bottom-2 rounded-lg bg-[#161210]/85 px-2 py-1 text-center text-xs text-[#F5EFE8]">
            {tip}
          </span>
        ) : null}
      </div>
      {showSafeZoneToggle ? (
        <button
          type="button"
          aria-pressed={safe}
          onClick={() => setSafe((value) => !value)}
          className={`min-h-9 rounded-xl border px-3 text-sm font-medium ${safe ? "border-[#DDC5A5] bg-[rgba(221,197,165,0.14)] text-[#F5EFE8]" : "border-[rgba(221,197,165,0.2)] bg-[#2A221E] text-[#F5EFE8]"}`}
        >
          {SAFE_ZONE_LABEL}
        </button>
      ) : null}
    </div>
  );
}
