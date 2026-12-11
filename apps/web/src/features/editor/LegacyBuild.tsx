"use client";

/**
 * Màn "Dựng & duyệt" của màn Biên tập (task U13): bước ③ Xem kịch bản và ④ Dựng & tải của màn cũ, đặt trong màn Biên tập.
 * Dựng video (kiểm thực đơn, xác nhận món, giọng đọc), theo dõi tiến độ, duyệt / từ chối / yêu cầu sửa và tải về chưa có chỗ
 * nào khác, nên dùng lại nguyên hai màn cũ ở đây; xoá khi chủ bảo xoá màn cũ và các việc này đã chuyển sang màn Biên tập.
 */
import { useCallback, useState } from "react";
import { useRouter } from "next/navigation";
import { createHref, scriptJobHref } from "@/features/create/createUrl";
import StepRender from "@/features/create/StepRender";
import StepScript from "@/features/create/StepScript";
import type { JobOut } from "@/lib/api";
import { featureFlags } from "@/lib/featureFlags";
import { editorHref } from "./editorViews";

export interface LegacyBuildProps {
  timelineId: string;
  /** Video đã có bản dựng: mở thẳng bước Dựng & tải; chưa có thì mở bước Xem kịch bản (nơi bấm Dựng video). */
  hasRender: boolean;
}

type Stage = { kind: "script" } | { kind: "render"; jobId: string | null };

export default function LegacyBuild({ timelineId, hasRender }: LegacyBuildProps) {
  const router = useRouter();
  const [stage, setStage] = useState<Stage>(hasRender ? { kind: "render", jobId: null } : { kind: "script" });

  const redoQueued = useCallback(
    (conceptId: string, job: JobOut) => router.push(scriptJobHref(conceptId, job.id, featureFlags.createV3)),
    [router]
  );
  const deleted = useCallback(() => router.push(featureFlags.createV3 ? "/" : createHref({ step: "ideas" })), [router]);

  return (
    <div className="ed-legacy mx-auto w-full max-w-4xl space-y-5 pb-8 font-ed text-ed-text">
      {stage.kind === "script" ? (
        <StepScript
          key={timelineId}
          timelineId={timelineId}
          onRenderQueued={(job) => setStage({ kind: "render", jobId: job.id })}
          onOpenRender={() => setStage({ kind: "render", jobId: null })}
          onRedoQueued={redoQueued}
          onDeleted={deleted}
        />
      ) : (
        <StepRender
          key={timelineId}
          timelineId={timelineId}
          renderJobId={stage.jobId}
          onBackToScript={() => setStage({ kind: "script" })}
          onOpenTimeline={(id) => router.replace(editorHref(id))}
          onRedoQueued={redoQueued}
          onDeleted={deleted}
        />
      )}
    </div>
  );
}
