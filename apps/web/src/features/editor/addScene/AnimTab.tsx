"use client";

import { useMemo } from "react";
import { insertScenes, type TimelineEditOut } from "./addSceneApi";
import AnimatedMaker from "./AnimatedMaker";
import { animSceneIdsToInsert, usedSceneIds, type LineageClip } from "./addSceneModel";
import { ANIM_INSERT_FAILED, ANIM_INSERTING, ANIM_NO_SCENE, ANIM_ADD_BUTTON } from "./addSceneText";

interface AnimTabProps {
  timelineId: string;
  clips: readonly LineageClip[];
  /** Vị trí chèn trong video (khe đang chọn trên dải cảnh, 0 = đầu). */
  index: number;
  onInserted: (out: TimelineEditOut, sceneId: string, index: number) => void;
}

/**
 * Tab Hoạt hoạ (J4): mẫu và lý do thiếu do máy chủ trả (`GET /api/animated/templates`); tạo -> job dựng -> clip nguồn nhãn
 * "Cảnh hoạt hoạ do máy dựng" -> khi clip đã có cảnh thì chèn vào khe đang chọn như cảnh Kho (`insert_scene`, không ghi tên món:
 * cảnh hoạt hoạ không là bằng chứng món). Khe và video lấy lúc bấm tạo, nên đổi khe giữa chừng không làm cảnh chèn nhầm chỗ.
 */
export default function AnimTab({ timelineId, clips, index, onInserted }: AnimTabProps) {
  const used = useMemo(() => usedSceneIds(clips), [clips]);
  return (
    <AnimatedMaker
      actionLabel={ANIM_ADD_BUTTON}
      finishingText={ANIM_INSERTING}
      finishFailedText={ANIM_INSERT_FAILED}
      onMade={async (source) => {
        const ids = animSceneIdsToInsert(source, used);
        if (ids.length === 0) throw new Error(ANIM_NO_SCENE);
        const out = await insertScenes(timelineId, ids, index);
        onInserted(out, ids[0], index);
      }}
    />
  );
}
