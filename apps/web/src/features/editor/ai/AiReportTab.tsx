"use client";

/**
 * Màn "AI báo" (task U13): những chỗ AI lưu ý trong bản dựng (kết quả AI kiểm của bản dựng gần nhất) và cảnh có sẵn chữ trong
 * clip gốc. Là nơi "Cần sửa" của Video của tôi mở tới: người xem thấy AI chê gì và bấm sang đúng cảnh để sửa.
 * Component không biết gì về mạng: nơi gọi đưa danh sách đã dịch ra tiếng Việt (`aiCheck.ts`).
 */
import type { AiCheckItem, AiCheckPoint } from "@/features/create/aiCheck";
import { formatClock } from "@/lib/labels";
import HelpButton from "../HelpButton";
import type { ClipBase } from "../editorModel";
import { AI_NOTICE_SOURCE_TEXT } from "../scene/sceneText";
import { sceneNumberAt } from "../review/reviewModel";

export interface AiReportProps {
  /** Đã có bản dựng để AI kiểm. */
  hasRender: boolean;
  /** Vì sao bản dựng hỏng (câu tiếng Việt), hoặc null. */
  failure: string | null;
  summary: string | null;
  items: readonly AiCheckItem[];
  /** Điểm có mốc giờ (thanh tua của "Xem & góp ý"). */
  points: readonly AiCheckPoint[];
  /** Cảnh (chỉ số từ 0) mà clip gốc có sẵn chữ. */
  sourceTextScenes: readonly number[];
  clips: readonly Pick<ClipBase, "timelineInMs" | "durationMs">[];
  onOpenScene: (clipIndex: number) => void;
  onSeek: (ms: number) => void;
}

export const AI_REPORT_TITLE = "AI báo";
export const AI_REPORT_HINT = "AI xem lại bản dựng và ghi những chỗ nên xem.";
export const AI_REPORT_HELP_ARIA = "Giải thích màn AI báo";
export const AI_REPORT_HELP_TEXT =
  "Bấm Xem đoạn này để xem đúng lúc đó, hoặc Mở cảnh để sửa ngay. Cảnh có chữ sẵn trong clip gốc dễ bị chữ mới đè lên.";
export const AI_REPORT_NO_RENDER = "Chưa có bản dựng để AI kiểm. Dựng video ở màn Dựng & duyệt, AI sẽ ghi chú ở đây.";
export const AI_REPORT_CLEAN = "AI không ghi nhận vấn đề nào.";
export const AI_REPORT_NOTES = "Chỗ cần xem lại";
export const AI_REPORT_TIMED = "Theo từng đoạn của video";
export const AI_REPORT_SOURCE = "Cảnh có chữ sẵn trong clip gốc";
export const AI_REPORT_FAILED = "Bản dựng gần nhất bị lỗi";
export const AI_REPORT_OPEN_SCENE = "Mở cảnh";
export const AI_REPORT_SEEK = "Xem đoạn này";
export const aiReportSceneName = (number: number) => `Cảnh ${number}`;

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";
const BUTTON = `min-h-9 rounded-lg border border-ed-line2 bg-ed-sub px-2.5 text-xs font-medium text-ed-text hover:brightness-125 ${FOCUS}`;
const CARD = "rounded-[10px] border border-ed-line bg-ed-sub px-3 py-2.5";

export default function AiReportTab({ hasRender, failure, summary, items, points, sourceTextScenes, clips, onOpenScene, onSeek }: AiReportProps) {
  // Câu có kèm giờ ("... (lúc 00:04)") đã nằm ở danh sách theo đoạn.
  const plain = items.filter((item) => !/\(lúc \d/.test(item.text));
  const nothing = plain.length === 0 && points.length === 0 && sourceTextScenes.length === 0;

  return (
    <section aria-label={AI_REPORT_TITLE} className="mx-auto mt-4 flex w-full max-w-[760px] flex-col gap-4 rounded-[14px] border border-ed-line bg-ed-panel px-5 py-[18px]">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="m-0 flex-1 text-base font-semibold">{AI_REPORT_TITLE}</h2>
        <HelpButton label={AI_REPORT_HELP_ARIA}>{AI_REPORT_HELP_TEXT}</HelpButton>
        <p className="m-0 w-full basis-full text-[13px] text-ed-muted">{AI_REPORT_HINT}</p>
      </div>

      {failure ? (
        <div role="alert" className="rounded-[10px] border border-ed-bad/45 bg-ed-bad/10 px-3 py-2.5 text-[13px]">
          <p className="m-0 font-semibold text-ed-bad">{AI_REPORT_FAILED}</p>
          <p className="m-0 mt-1">{failure}</p>
        </div>
      ) : null}

      {!hasRender && !failure ? <p className={`m-0 text-[13px] text-ed-muted ${CARD}`}>{AI_REPORT_NO_RENDER}</p> : null}

      {summary ? <p className={`m-0 text-[13px] ${CARD}`}>{summary}</p> : null}

      {plain.length > 0 ? (
        <section className="space-y-1.5">
          <h3 className="m-0 text-xs font-semibold text-ed-muted">{AI_REPORT_NOTES}</h3>
          <ul aria-label={AI_REPORT_NOTES} className="m-0 list-none space-y-1.5 p-0">
            {plain.map((item) => (
              <li key={item.text} className={`${CARD} text-[13px] ${item.serious ? "text-ed-bad" : "text-ed-warn"}`}>
                {item.text}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {points.length > 0 ? (
        <section className="space-y-1.5">
          <h3 className="m-0 text-xs font-semibold text-ed-muted">{AI_REPORT_TIMED}</h3>
          <ul aria-label={AI_REPORT_TIMED} className="m-0 list-none space-y-1.5 p-0">
            {points.map((point, position) => {
              const scene = sceneNumberAt(clips, point.atMs);
              return (
                <li key={`${position}-${point.atMs}`} className={`${CARD} flex flex-wrap items-center gap-2`}>
                  <span className={`text-xs font-semibold ${point.serious ? "text-ed-bad" : "text-ed-warn"}`}>{formatClock(point.atMs)}</span>
                  {scene !== null ? <span className="text-xs text-ed-muted">{aiReportSceneName(scene)}</span> : null}
                  <span className="min-w-0 flex-1 text-[13px]">{point.text}</span>
                  <button type="button" onClick={() => onSeek(point.atMs)} className={BUTTON}>
                    {AI_REPORT_SEEK}
                  </button>
                  {scene !== null ? (
                    <button type="button" aria-label={`${AI_REPORT_OPEN_SCENE} ${scene}`} onClick={() => onOpenScene(scene - 1)} className={BUTTON}>
                      {AI_REPORT_OPEN_SCENE}
                    </button>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}

      {sourceTextScenes.length > 0 ? (
        <section className="space-y-1.5">
          <h3 className="m-0 text-xs font-semibold text-ed-muted">{AI_REPORT_SOURCE}</h3>
          <ul aria-label={AI_REPORT_SOURCE} className="m-0 list-none space-y-1.5 p-0">
            {sourceTextScenes.map((index) => (
              <li key={index} className={`${CARD} flex flex-wrap items-center gap-2`}>
                <span className="text-xs font-semibold text-ed-warn">{aiReportSceneName(index + 1)}</span>
                <span className="min-w-0 flex-1 text-[13px]">{AI_NOTICE_SOURCE_TEXT}</span>
                <button type="button" aria-label={`${AI_REPORT_OPEN_SCENE} ${index + 1}`} onClick={() => onOpenScene(index)} className={BUTTON}>
                  {AI_REPORT_OPEN_SCENE}
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {hasRender && !failure && nothing ? (
        <p className={`m-0 flex items-center gap-2 text-[13px] text-ed-muted ${CARD}`}>
          <span aria-hidden="true" className="font-semibold text-ed-ok">
            ✓
          </span>
          {AI_REPORT_CLEAN}
        </p>
      ) : null}
    </section>
  );
}
