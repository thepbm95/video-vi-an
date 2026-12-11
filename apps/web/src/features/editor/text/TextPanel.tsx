"use client";

/**
 * Panel chữ (task U5): nội dung, cỡ, góc xoay, kiểu chữ, màu nhấn, kiểu hiện, về chỗ cũ, xoá.
 * Không giữ trạng thái chữ: mọi đổi đi ra qua `onAction` (hành động của textModel). Danh sách kiểu chữ,
 * màu nhấn, kiểu hiện do nơi gọi đưa vào (`options`); danh sách rỗng thì ẩn phần đó.
 */
import { useId } from "react";
import Link from "next/link";
import { MENU_SETTINGS_HREF, type FriendlyMessage } from "@/lib/labels";
import { PLACEMENT_LIMITS, type EditorTextOverlay, type TextOption, type TextOptions } from "../editorFixtures.types";
import { formatAngle } from "../stage/stageGeometry";
import {
  MAX_OVERLAY_CHARS,
  NO_REVEAL_ID,
  hookMovedNote,
  isHookOverlay,
  phraseAfterClick,
  phraseSpan,
  phraseWords,
  placementOf,
  type TextAction,
} from "./textModel";

const LABEL_CONTENT = "Nội dung";
const LABEL_SIZE = "Cỡ chữ";
const LABEL_ANGLE = "Góc xoay";
const LABEL_LOOK = "Kiểu chữ";
const LABEL_ACCENT = "Màu nhấn";
const LABEL_REVEAL = "Chữ hiện ra";
const LABEL_PHRASE = "Cụm chữ cần tô nổi";
const PHRASE_HINT = "Bấm từng từ liền nhau để tô nổi cả cụm; bấm lại để chọn một từ.";
const NO_LOOK_LABEL = "Kiểu mặc định";
const OTHER_OPTION_LABEL = "Kiểu khác";
const SAVE_HOOK_LABEL = "Lưu chữ mở đầu";

const field = "w-full px-3 py-2 rounded-xl bg-[#2A221E] border border-[rgba(221,197,165,0.2)] text-[#F5EFE8] text-sm disabled:opacity-[0.48]";
const ghost = "px-3 min-h-9 rounded-xl border border-[rgba(221,197,165,0.2)] bg-[#2A221E] text-[#F5EFE8] text-xs font-semibold disabled:opacity-[0.48]";
const caption = "text-xs text-[#BFB3A6]";
const removeLink = "min-h-9 px-1 text-xs font-semibold text-[#BFB3A6] underline underline-offset-2 hover:text-[#F5EFE8] disabled:opacity-[0.48]";

export interface TextPanelProps {
  overlay: EditorTextOverlay;
  index: number;
  options: TextOptions;
  onAction: (action: TextAction) => void;
  locked?: boolean;
  /** Chữ mở đầu đã gõ khác bản máy chủ giữ: hiện nút lưu (qua đường sửa chữ có sẵn). */
  hookNeedsSave?: boolean;
  saving?: boolean;
  error?: FriendlyMessage | null;
  message?: string | null;
  onSaveHook?: () => void;
}

/** Mã đang dùng mà danh sách không có: thêm một mục "Kiểu khác" để không làm mất giá trị. */
function withCurrent(options: TextOption[], current: string | null | undefined, extraLabel: string): TextOption[] {
  if (!current || options.some((option) => option.id === current)) return options;
  return [...options, { id: current, label: extraLabel }];
}

export default function TextPanel({
  overlay,
  index,
  options,
  onAction,
  locked = false,
  hookNeedsSave = false,
  saving = false,
  error = null,
  message = null,
  onSaveHook,
}: TextPanelProps) {
  const uid = useId();
  const placement = placementOf(overlay);
  const isHook = isHookOverlay(overlay);
  const moved = hookMovedNote(overlay);
  const blank = overlay.text.trim() === "";
  const [scaleLow, scaleHigh] = PLACEMENT_LIMITS.scale;
  const [angleLow, angleHigh] = PLACEMENT_LIMITS.rotation;
  const looks = withCurrent(options.looks, overlay.look, OTHER_OPTION_LABEL);
  const revealValue = overlay.animation ?? NO_REVEAL_ID;
  const reveals = revealValue === NO_REVEAL_ID ? options.reveals : withCurrent(options.reveals, revealValue, OTHER_OPTION_LABEL);
  const patch = (change: Partial<typeof placement>) => onAction({ type: "patchPlacement", index, patch: change });

  return (
    <div className="space-y-3 p-4 rounded-2xl bg-[#201A17] border border-[rgba(221,197,165,0.12)]">
      <div className="space-y-1">
        <label htmlFor={`${uid}-text`} className="block text-xs font-semibold text-[#BFB3A6]">
          {LABEL_CONTENT}
        </label>
        <input
          id={`${uid}-text`}
          type="text"
          maxLength={MAX_OVERLAY_CHARS}
          disabled={locked}
          value={overlay.text}
          onChange={(event) => onAction({ type: "setText", index, text: event.target.value })}
          className={field}
        />
        {blank && <p className="text-xs text-[#D9774A]">Không để trống chữ.</p>}
        {isHook && hookNeedsSave && (
          <button
            type="button"
            onClick={onSaveHook}
            disabled={locked || saving || blank}
            className="px-4 py-2 rounded-xl bg-[#9C5540] hover:brightness-110 disabled:opacity-[0.48] disabled:text-ed-text text-white text-xs font-bold"
          >
            {SAVE_HOOK_LABEL}
          </button>
        )}
        {error && (
          <div role="alert" className="p-3 rounded-xl bg-[#D9774A]/10 border border-[#D9774A]/30 text-[#F5EFE8] text-sm space-y-1">
            <p>{error.text}</p>
            {error.menuLink && (
              <Link href={MENU_SETTINGS_HREF} className="inline-block font-semibold text-[#DDC5A5] underline">
                {"Mở Cài đặt · Menu món"}
              </Link>
            )}
          </div>
        )}
        {message && <p className="text-xs text-[#4FB3A6]">{message}</p>}
      </div>

      <div className="space-y-1">
        <div className="flex justify-between">
          <label htmlFor={`${uid}-size`} className={caption}>
            {LABEL_SIZE}
          </label>
          <span className="text-xs text-[#DDC5A5]">{Math.round(placement.scale * 100)}%</span>
        </div>
        <input
          id={`${uid}-size`}
          type="range"
          min={Math.round(scaleLow * 100)}
          max={Math.round(scaleHigh * 100)}
          step={5}
          disabled={locked}
          value={Math.round(placement.scale * 100)}
          onChange={(event) => patch({ scale: Number(event.target.value) / 100 })}
          className="w-full accent-[#DDC5A5]"
        />
      </div>

      <div className="space-y-1">
        <div className="flex justify-between">
          <label htmlFor={`${uid}-angle`} className={caption}>
            {LABEL_ANGLE}
          </label>
          <span className="text-xs text-[#DDC5A5]">{formatAngle(placement.rotation)}</span>
        </div>
        <div className="flex items-center gap-2">
          <input
            id={`${uid}-angle`}
            type="range"
            min={angleLow}
            max={angleHigh}
            step={1}
            disabled={locked}
            value={Math.round(placement.rotation)}
            onChange={(event) => patch({ rotation: Number(event.target.value) })}
            className="flex-1 accent-[#DDC5A5]"
          />
          <button type="button" disabled={locked} onClick={() => patch({ rotation: 0 })} className={ghost}>
            Về 0°
          </button>
        </div>
      </div>

      {overlay.placement && (
        <button type="button" disabled={locked} onClick={() => onAction({ type: "clearPlacement", index })} className={ghost}>
          Về chỗ cũ
        </button>
      )}
      {moved && <p className="text-xs text-[#E0A84F]">{moved}</p>}

      {options.looks.length > 0 && (
        <div className="space-y-1">
          <label htmlFor={`${uid}-look`} className={caption}>
            {LABEL_LOOK}
          </label>
          <select
            id={`${uid}-look`}
            disabled={locked}
            value={overlay.look ?? ""}
            onChange={(event) => onAction({ type: "setLook", index, look: event.target.value === "" ? null : event.target.value })}
            className={field}
          >
            <option value="">{NO_LOOK_LABEL}</option>
            {looks.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      )}

      {options.accents.length > 0 && (
        <div className="space-y-1">
          <div className={caption}>{LABEL_ACCENT}</div>
          <div role="group" aria-label={LABEL_ACCENT} className="flex flex-wrap gap-2">
            {options.accents.map((option) => {
              const on = overlay.accent === option.id;
              return (
                <button
                  key={option.id}
                  type="button"
                  aria-label={option.label}
                  aria-pressed={on}
                  disabled={locked}
                  onClick={() => onAction({ type: "setAccent", index, accent: on ? null : option.id })}
                  className={`h-8 min-w-8 rounded-full px-2 text-xs disabled:opacity-[0.48] ${on ? "border-[3px] border-[#F5EFE8]" : "border-2 border-[rgba(221,197,165,0.25)]"}`}
                  style={option.color ? { backgroundColor: option.color } : undefined}
                >
                  {option.color ? null : option.label}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {options.reveals.length > 0 && (
        <div className="space-y-1">
          <label htmlFor={`${uid}-reveal`} className={caption}>
            {LABEL_REVEAL}
          </label>
          <select
            id={`${uid}-reveal`}
            disabled={locked}
            value={revealValue}
            onChange={(event) =>
              onAction({ type: "setAnimation", index, animation: event.target.value as NonNullable<EditorTextOverlay["animation"]> })
            }
            className={field}
          >
            {reveals.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
          {overlay.animation === "highlight" && (
            <div role="group" aria-label={LABEL_PHRASE} className="space-y-1 pt-1">
              <div className={caption}>{LABEL_PHRASE}</div>
              <div className="flex flex-wrap gap-1">
                {phraseWords(overlay.text).map((item, at) => {
                  const span = phraseSpan(overlay.text, overlay.highlight_text);
                  const on = span !== null && at >= span[0] && at <= span[1];
                  return (
                    <button
                      key={at}
                      type="button"
                      aria-pressed={on}
                      disabled={locked}
                      onClick={() => onAction({ type: "setHighlight", index, phrase: phraseAfterClick(overlay.text, overlay.highlight_text, at) })}
                      className={`min-h-8 rounded-lg border px-2 text-xs disabled:opacity-[0.48] ${on ? "border-[#DDC5A5] bg-[rgba(221,197,165,0.2)] text-[#F5EFE8]" : "border-[rgba(221,197,165,0.2)] bg-[#2A221E] text-[#BFB3A6]"}`}
                    >
                      {item.word}
                    </button>
                  );
                })}
              </div>
              <p className="text-xs text-[#BFB3A6]">{PHRASE_HINT}</p>
            </div>
          )}
        </div>
      )}

      {isHook ? (
        <p className="text-xs text-[#A89C90]">Chữ mở đầu không xoá được, chỉ sửa chữ.</p>
      ) : (
        <button type="button" disabled={locked} onClick={() => onAction({ type: "remove", index })} className={removeLink}>
          Xoá chữ này
        </button>
      )}
    </div>
  );
}
