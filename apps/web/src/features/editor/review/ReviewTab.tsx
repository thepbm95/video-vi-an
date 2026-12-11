"use client";

/**
 * Chế độ "Xem & góp ý" (task U7): video bản dựng thử + thanh tua + "Góp ý tại đây" + chấm AI kiểm.
 *
 * - Video không dùng nút điều khiển có sẵn: nút Phát/Tạm dừng, thanh tua và giờ do component này vẽ (theo thiết kế v3).
 * - "Góp ý tại đây": dừng video, mở ô ghi chú gắn với MỐC GIỜ hiện tại; lưu thì báo `onAddMark(atMs, text)`.
 *   Cảnh của mốc do editorModel tính từ giờ (`clipIndexAtMs`), không tính ở đây. Ghi chú chỉ là dữ liệu của
 *   editorModel; gửi đi (thành sự kiện góp ý) do bước gửi gom (U9) lo.
 * - Chấm AI kiểm: điểm có `at_ms` (aiCheckPoints) vẽ lên thanh tua; bấm thì tua tới đó.
 * - Danh sách ghi chú: sửa chữ, "Mở cảnh" (`onOpenScene`), "Xoá".
 * - Component không biết gì về mạng: nơi gọi truyền URL video, các cảnh, ghi chú, điểm AI (đã nối vào trang biên tập ở U13).
 */
import { useRef, useState, type CSSProperties } from "react";
import type { AiCheckPoint } from "@/features/create/aiCheck";
import { formatClock } from "@/lib/labels";
import type { TimedMark } from "../editorFixtures.types";
import type { ClipBase } from "../editorModel";
import { useBodyHeight } from "../bodyFit";
import { fitStageWidth } from "../stage/stageGeometry";
import { BODY_ASIDE, BODY_GRID_WIDE } from "../bodyLayout";
import { useMoreBelow } from "../useMoreBelow";
import { markCaption, nearEnd, previewEndMs, ratioOf, sceneNumberAt, timeText } from "./reviewModel";

export interface ReviewTabProps {
  /** Địa chỉ video bản dựng thử (`review_url`); null khi chưa có. */
  videoUrl: string | null;
  clips: readonly Pick<ClipBase, "timelineInMs" | "durationMs">[];
  marks: readonly TimedMark[];
  aiPoints?: readonly AiCheckPoint[];
  /** Ảnh nhỏ của từng cảnh, theo chỉ số cảnh (từ dữ liệu cảnh có sẵn); thiếu thì thẻ ghi chú không có ảnh. */
  sceneImages?: readonly (string | null | undefined)[];
  /** Video đã được duyệt: chỉ xem. */
  locked?: boolean;
  onAddMark: (atMs: number, text: string) => void;
  onSetMarkText: (position: number, text: string) => void;
  onRemoveMark: (position: number) => void;
  /** Mở cảnh (theo chỉ số cảnh) ở chế độ chỉnh. */
  onOpenScene: (clipIndex: number) => void;
  /** Báo một lần khi đã xem gần hết hoặc hết video. */
  onWatched?: () => void;
  /** Mốc giờ đang xem (ms), để chỗ khác (thêm chữ mới) lấy làm điểm xuất phát. */
  onTimeChange?: (ms: number) => void;
  /** Mở video và dừng ở mốc này (ms): từ "AI báo" bấm "Xem đoạn này" (U13). Không truyền thì xem từ đầu. */
  startAtMs?: number | null;
}

const TITLE = "Xem & góp ý";
const HINT_BEFORE = "Bấm ";
const HINT_BOLD = "Góp ý tại đây";
const HINT_AFTER = " khi thấy chỗ chưa ưng. Video dừng lại và ghi đúng cảnh đó.";
const HELP_LABEL = "Giải thích xem và góp ý";
export const REVIEW_HELP_TEXT =
  "Xem video bản thử, thấy chỗ chưa ưng thì bấm Góp ý tại đây để ghi đúng lúc đó. Mọi ghi chú được gửi chung ở góc dưới.";
const NO_VIDEO = "Chưa có bản dựng thử để xem.";
const NO_MARKS = "Chưa có ghi chú nào trong lượt xem này.";
const NOTE_PLACEHOLDER = "Bạn muốn sửa gì ở đây?";
/** Thanh phát dưới video, nằm trong hộp (viền 1 + đệm 6): khoảng cách 12px + hộp 52px (nút 38px), thêm 1px an toàn vì video 9:16 thật làm tròn khác sân khấu 380x676. */
const PLAYER_EXTRA_PX = 65;
const VIDEO_MAX_WIDTH = 380;

// Bảng màu phòng dựng (token ed-* của thiết kế v3): nền #161210, cột #201A17, thẻ #2A221E, nhấn #DDC5A5, nút chính #9C5540.
const focusRing = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#DDC5A5]";
const iconButton = `inline-flex h-[38px] w-[38px] flex-none items-center justify-center rounded-full bg-[#F5EFE8] text-[#161210] disabled:opacity-[0.48] ${focusRing}`;
const primaryButton = `min-h-9 whitespace-nowrap rounded-[10px] border border-[#9C5540] bg-[#9C5540] px-[14px] text-[13px] font-semibold text-white disabled:opacity-[0.48] disabled:text-ed-text ${focusRing}`;
const quietButton = `min-h-9 whitespace-nowrap rounded-[10px] border border-[rgba(221,197,165,0.22)] bg-[#2A221E] px-3 text-[13px] font-medium text-[#F5EFE8] disabled:opacity-[0.48] ${focusRing}`;
const outlineButton = `min-h-9 rounded-lg border border-[rgba(221,197,165,0.22)] bg-transparent px-2.5 text-xs text-[#F5EFE8] disabled:opacity-[0.48] ${focusRing}`;
const linkButton = `min-h-9 rounded-lg px-2.5 text-xs text-[#BFB3A6] underline ${focusRing}`;
const field = `min-h-9 w-full rounded-lg border border-[rgba(221,197,165,0.2)] bg-[#201A17] px-2 text-[13px] text-[#F5EFE8] placeholder:text-[#A89C90] ${focusRing}`;
const noteCard = "flex gap-2.5 rounded-[10px] border bg-[#2A221E] p-2.5";
const timeLabel = "text-xs font-semibold text-[#DDC5A5]";

/** Ảnh nhỏ 36x64 của cảnh trong thẻ ghi chú. */
function SceneThumb({ src }: { src: string | null | undefined }) {
  if (!src) return null;
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img src={src} alt="" data-testid="review-mark-thumb" className="h-16 w-9 flex-none rounded-md bg-[#3A2823] object-cover" />
  );
}

function MarkRow({
  mark,
  position,
  image,
  onSetText,
  onOpen,
  onRemove,
}: {
  mark: TimedMark;
  position: number;
  image?: string | null;
  onSetText: (position: number, text: string) => void;
  onOpen: (clipIndex: number) => void;
  onRemove: (position: number) => void;
}) {
  // Ô gõ giữ bản nháp riêng để xoá hết chữ rồi gõ lại; chỉ bản không rỗng mới đi vào dữ liệu.
  const [draft, setDraft] = useState(mark.text);
  return (
    <li className={`${noteCard} border-[rgba(221,197,165,0.12)]`}>
      <SceneThumb src={image} />
      <div className="min-w-0 flex-1 space-y-1">
      <div className={timeLabel}>{markCaption(mark)}</div>
      <input
        type="text"
        aria-label="Ghi chú"
        value={draft}
        placeholder={NOTE_PLACEHOLDER}
        onChange={(event) => {
          setDraft(event.target.value);
          if (event.target.value.trim() !== "") onSetText(position, event.target.value);
        }}
        onBlur={() => {
          if (draft.trim() === "") setDraft(mark.text);
        }}
        className={field}
      />
      <div className="flex gap-1.5">
        <button type="button" onClick={() => onOpen(mark.clip_index)} className={outlineButton}>
          Mở cảnh
        </button>
        <button type="button" onClick={() => onRemove(position)} className={linkButton}>
          Xoá
        </button>
      </div>
      </div>
    </li>
  );
}

export default function ReviewTab({
  videoUrl,
  clips,
  marks,
  aiPoints = [],
  sceneImages = [],
  locked = false,
  onAddMark,
  onSetMarkText,
  onRemoveMark,
  onOpenScene,
  onWatched,
  onTimeChange,
  startAtMs = null,
}: ReviewTabProps) {
  const video = useRef<HTMLVideoElement>(null);
  const watched = useRef(false);
  const [playing, setPlaying] = useState(false);
  const [currentMs, setCurrentMs] = useState(0);
  const [videoMs, setVideoMs] = useState(0);
  const [draftAt, setDraftAt] = useState<number | null>(null);
  const [draftText, setDraftText] = useState("");
  const [helpOpen, setHelpOpen] = useState(false);

  const hasVideo = !!videoUrl;
  // Khung video co theo chiều cao thân (U14-fit); chừa 50px cho thanh phát bên dưới (khoảng cách 12 + nút 38).
  const bodyHeight = useBodyHeight();
  const [asideRef, asideMore] = useMoreBelow<HTMLElement>();
  const fitWidth = fitStageWidth(bodyHeight, PLAYER_EXTRA_PX, VIDEO_MAX_WIDTH);
  const frameStyle = fitWidth === null ? undefined : { width: fitWidth };
  const frameSize = fitWidth === null ? "max-h-[62vh] max-w-[380px]" : "max-w-full";
  const totalMs = videoMs > 0 ? videoMs : previewEndMs(clips);

  const reportWatched = () => {
    if (watched.current) return;
    watched.current = true;
    onWatched?.();
  };

  const moveTo = (ms: number) => {
    const element = video.current;
    if (!element) return;
    element.currentTime = ms / 1000;
    element.pause();
    setCurrentMs(ms);
    onTimeChange?.(ms);
  };

  const togglePlay = () => {
    const element = video.current;
    if (!element) return;
    if (playing) element.pause();
    else void element.play()?.catch(() => setPlaying(false));
  };

  const startNote = () => {
    const element = video.current;
    if (!element || locked) return;
    element.pause();
    const at = Math.max(0, Math.round(element.currentTime * 1000));
    setCurrentMs(at);
    setDraftAt(at);
    setDraftText("");
  };

  const saveNote = () => {
    if (draftAt === null || draftText.trim() === "") return;
    onAddMark(draftAt, draftText.trim());
    setDraftAt(null);
    setDraftText("");
  };

  const draftScene = draftAt === null ? null : sceneNumberAt(clips, draftAt);
  // Phần đã chạy của thanh tua: tính tới tâm đầu kéo (14px) để khớp rãnh.
  const playedStyle = { "--ed-p": `calc(7px + (100% - 14px) * ${ratioOf(currentMs, totalMs)})` } as CSSProperties;

  return (
    <div className={BODY_GRID_WIDE}>
      <div className="w-full max-w-[560px] justify-self-center space-y-3">
        {hasVideo ? (
          <video
            ref={video}
            data-testid="review-video"
            src={videoUrl ?? undefined}
            preload="metadata"
            playsInline
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onEnded={() => {
              setPlaying(false);
              reportWatched();
            }}
            onLoadedMetadata={(event) => {
              const seconds = event.currentTarget.duration;
              if (Number.isFinite(seconds) && seconds > 0) setVideoMs(Math.round(seconds * 1000));
              if (startAtMs !== null && startAtMs > 0) {
                event.currentTarget.currentTime = startAtMs / 1000;
                setCurrentMs(startAtMs);
                onTimeChange?.(startAtMs);
              }
            }}
            onTimeUpdate={(event) => {
              const ms = Math.round(event.currentTarget.currentTime * 1000);
              setCurrentMs(ms);
              onTimeChange?.(ms);
              if (playing && nearEnd(ms, totalMs)) reportWatched();
            }}
            style={frameStyle}
            className={`mx-auto aspect-[9/16] w-full ${frameSize} rounded-[14px] border border-ed-line2 bg-black shadow-[0_14px_40px_rgba(0,0,0,0.5)]`}
          />
        ) : (
          <p style={frameStyle} className={`mx-auto flex aspect-[9/16] w-full ${frameSize} items-center justify-center rounded-[14px] border border-[rgba(221,197,165,0.14)] bg-[#0F0C0A] p-4 text-center text-[13px] text-[#A89C90]`}>
            {NO_VIDEO}
          </p>
        )}

        <div className="mx-auto flex w-full max-w-[520px] items-center gap-2.5 rounded-xl border border-[rgba(221,197,165,0.12)] bg-[#201A17] px-3 py-1.5">
          <button type="button" aria-label={playing ? "Tạm dừng" : "Phát"} disabled={!hasVideo} onClick={togglePlay} className={iconButton}>
            <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
              {playing ? <path d="M6 4h4v16H6zM14 4h4v16h-4z" /> : <path d="M7 4l13 8-13 8z" />}
            </svg>
          </button>
          <span data-testid="review-time" className="whitespace-nowrap text-xs tabular-nums text-[#BFB3A6]">
            {timeText(currentMs, totalMs, clips)}
          </span>
          <div className="relative flex-1">
            <input
              type="range"
              aria-label="Vị trí trong video"
              min={0}
              max={Math.round(totalMs / 100)}
              value={Math.min(Math.round(currentMs / 100), Math.round(totalMs / 100))}
              disabled={!hasVideo}
              onChange={(event) => moveTo(Number(event.target.value) * 100)}
              style={playedStyle}
              className="ed-scrub"
            />
            {/* Dấu mốc nằm trong một khung thụt 7px hai bên (nửa đầu kéo) nên % của mốc khớp đúng vị trí trên rãnh. */}
            {hasVideo && (
              <div className="pointer-events-none absolute inset-y-0 left-[7px] right-[7px]">
                {marks.map((mark, position) => (
                  <span
                    key={`mark-${position}-${mark.at_ms}`}
                    aria-hidden="true"
                    data-testid="review-mark-tick"
                    className="absolute top-1/2 h-3 w-[3px] -translate-x-1/2 -translate-y-1/2 rounded-sm bg-[#4FB3A6]"
                    style={{ left: `${ratioOf(mark.at_ms, totalMs) * 100}%` }}
                  />
                ))}
                {aiPoints.map((point, position) => (
                  <button
                    key={`ai-${position}-${point.atMs}`}
                    type="button"
                    aria-label={`AI lưu ý lúc ${formatClock(point.atMs)}: ${point.text}`}
                    title={point.text}
                    onClick={() => moveTo(point.atMs)}
                    className={`pointer-events-auto absolute top-1/2 box-content h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-full border-[1.5px] border-[#161210] after:absolute after:-inset-2 after:content-[''] ${point.serious ? "bg-[#D9774A]" : "bg-[#E0A84F]"}`}
                    style={{ left: `${ratioOf(point.atMs, totalMs) * 100}%` }}
                  />
                ))}
              </div>
            )}
          </div>
          <button type="button" disabled={!hasVideo || locked} onClick={startNote} className={primaryButton}>
            Góp ý tại đây
          </button>
        </div>
      </div>

      <aside ref={asideRef} className={`${BODY_ASIDE} ed-scroll-bar overflow-y-auto ${asideMore ? "ed-more-below" : ""}`} style={bodyHeight === null ? undefined : { maxHeight: bodyHeight }}>
        <div className="flex items-center gap-2">
          <h3 className="flex-1 text-sm font-semibold">{TITLE}</h3>
          <button
            type="button"
            aria-label={HELP_LABEL}
            aria-expanded={helpOpen}
            onClick={() => setHelpOpen((open) => !open)}
            className={`h-8 w-8 flex-none rounded-full border border-[rgba(221,197,165,0.25)] bg-transparent text-[13px] font-semibold text-[#BFB3A6] ${focusRing}`}
          >
            ?
          </button>
        </div>
        <p className="text-[13px] text-[#BFB3A6]">
          {HINT_BEFORE}
          <b className="font-semibold text-[#F5EFE8]">{HINT_BOLD}</b>
          {HINT_AFTER}
        </p>
        {helpOpen && <p className="rounded-lg bg-[rgba(221,197,165,0.08)] px-2.5 py-1.5 text-xs text-[#DDC5A5]">{REVIEW_HELP_TEXT}</p>}

        {draftAt !== null && (
          <div role="group" aria-label="Ghi chú mới" className={`${noteCard} border-[#DDC5A5]`}>
            <SceneThumb src={draftScene === null ? null : sceneImages[draftScene - 1]} />
            <div className="min-w-0 flex-1 space-y-2">
            <div className={timeLabel}>
              {formatClock(draftAt)}
              {draftScene === null ? "" : ` · Cảnh ${draftScene}`}
            </div>
            <input
              type="text"
              autoFocus
              aria-label={NOTE_PLACEHOLDER}
              placeholder={NOTE_PLACEHOLDER}
              value={draftText}
              onChange={(event) => setDraftText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  saveNote();
                } else if (event.key === "Escape") {
                  setDraftAt(null);
                }
              }}
              className={field}
            />
            <div className="flex gap-2">
              <button type="button" disabled={draftText.trim() === ""} onClick={saveNote} className={primaryButton}>
                Lưu ghi chú
              </button>
              <button type="button" onClick={() => setDraftAt(null)} className={quietButton}>
                Huỷ
              </button>
            </div>
            </div>
          </div>
        )}

        {marks.length === 0 ? (
          <p className="rounded-[10px] border border-[rgba(221,197,165,0.12)] bg-[#2A221E] px-3 py-2.5 text-xs text-[#BFB3A6]">{NO_MARKS}</p>
        ) : (
          <ul aria-label="Ghi chú khi xem" className="space-y-2">
            {marks.map((mark, position) => (
              <MarkRow
                key={`${position}-${mark.at_ms}`}
                mark={mark}
                position={position}
                image={sceneImages[mark.clip_index]}
                onSetText={onSetMarkText}
                onOpen={onOpenScene}
                onRemove={onRemoveMark}
              />
            ))}
          </ul>
        )}

        {aiPoints.length > 0 && (
          <section className="space-y-1">
            <h4 className="text-xs font-semibold text-[#BFB3A6]">Chỗ AI lưu ý</h4>
            <ul aria-label="Chỗ AI lưu ý" className="space-y-1">
              {aiPoints.map((point, position) => (
                <li key={`${position}-${point.atMs}`}>
                  <button
                    type="button"
                    disabled={!hasVideo}
                    onClick={() => moveTo(point.atMs)}
                    className={`w-full rounded-[10px] border border-[rgba(221,197,165,0.12)] bg-[#2A221E] px-3 py-2 text-left text-xs text-[#F5EFE8] disabled:opacity-[0.48] ${focusRing}`}
                  >
                    <span className={`mr-2 font-semibold ${point.serious ? "text-[#D9774A]" : "text-[#E0A84F]"}`}>{formatClock(point.atMs)}</span>
                    {point.text}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}
      </aside>
    </div>
  );
}
