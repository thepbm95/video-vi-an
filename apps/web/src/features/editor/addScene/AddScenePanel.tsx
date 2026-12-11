"use client";

import { useState } from "react";
import HelpButton from "../HelpButton";
import Segmented from "../Segmented";
import AnimTab from "./AnimTab";
import FlowTab from "./FlowTab";
import KhoTab from "./KhoTab";
import type { TimelineDetail } from "@/lib/api";
import type { TimelineEditOut } from "./addSceneApi";
import type { LineageClip } from "./addSceneModel";
import {
  ADD_PANEL_CLOSE_ARIA,
  ADD_PANEL_CLOSE_LABEL,
  ADD_PANEL_HELP_ARIA,
  ADD_PANEL_HELP_TEXT,
  ADD_TABS_ARIA,
  ADD_TAB_OPTIONS,
  type AddTab,
} from "./addSceneText";
import { BTN } from "./addSceneStyles";

interface AddScenePanelProps {
  /** Tiêu đề, ví dụ "Thêm cảnh vào giữa cảnh 2 và 3". */
  title: string;
  timelineId: string;
  /** Các cảnh hiện có (để biết cảnh nào đã dùng và lấy khung hình làm mốc). */
  clips: readonly LineageClip[];
  /** Vị trí cảnh mới trong video (0 = đầu). */
  index: number;
  onClose: () => void;
  /** Máy chủ đã chèn cảnh và trả bản chuẩn hoá. */
  onInserted: (out: TimelineEditOut, sceneId: string, index: number) => void;
  /** Cảnh AI của Flow đã được máy chủ chèn vào video: bản video mới và mã các cảnh mới. */
  onFlowInserted?: (timeline: TimelineDetail, sceneIds: string[]) => void;
}

/**
 * Panel "Thêm cảnh" ở cột phải (thiết kế v3, Main.dc.html 725-736): ba tab Kho / Hoạt hoạ / Cảnh AI Flow.
 * Mỗi tab chỉ dựng khi được mở lần đầu (tab Cảnh AI Flow đọc API khi mở), rồi giữ nguyên trạng thái khi đổi tab.
 */
export default function AddScenePanel({ title, timelineId, clips, index, onClose, onInserted, onFlowInserted }: AddScenePanelProps) {
  const [tab, setTab] = useState<AddTab>("kho");
  const [seen, setSeen] = useState<ReadonlySet<AddTab>>(() => new Set<AddTab>(["kho"]));

  const choose = (next: AddTab) => {
    setSeen((current) => new Set([...current, next]));
    setTab(next);
  };

  return (
    <section className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="m-0 flex-1 text-sm font-semibold">{title}</h2>
        <HelpButton label={ADD_PANEL_HELP_ARIA}>{ADD_PANEL_HELP_TEXT}</HelpButton>
        <button type="button" aria-label={ADD_PANEL_CLOSE_ARIA} onClick={onClose} className={BTN}>
          {ADD_PANEL_CLOSE_LABEL}
        </button>
      </div>
      <Segmented ariaLabel={ADD_TABS_ARIA} options={ADD_TAB_OPTIONS} value={tab} onChange={choose} fill />
      {seen.has("kho") ? (
        <div hidden={tab !== "kho"}>
          <KhoTab timelineId={timelineId} clips={clips} index={index} onInserted={onInserted} />
        </div>
      ) : null}
      {seen.has("hoat") ? (
        <div hidden={tab !== "hoat"}>
          <AnimTab timelineId={timelineId} clips={clips} index={index} onInserted={onInserted} />
        </div>
      ) : null}
      {seen.has("ai") ? (
        <div hidden={tab !== "ai"}>
          <FlowTab timelineId={timelineId} clips={clips} index={index} onInserted={onFlowInserted} />
        </div>
      ) : null}
    </section>
  );
}
