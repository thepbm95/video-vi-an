"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { editorHref } from "@/features/editor/editorViews";
import { getTimelineDetail, type JobOut, type RenderStatus } from "@/lib/api";
import { featureFlags } from "@/lib/featureFlags";
import { useUrlQuery } from "@/lib/useUrlQuery";
import {
  createQueryParams,
  editorTimelineOf,
  parseCreateQuery,
  reachableSteps,
  resolveStep,
  type CreateQuery,
  type CreateStep,
} from "./createUrl";
import StepBar from "./StepBar";
import StepDescribe from "./StepDescribe";
import StepIdeas from "./StepIdeas";
import StepScript from "./StepScript";
import StepRender from "./StepRender";
import CreateReminders from "./CreateReminders";

export default function CreateVideoView() {
  const { params, setQuery } = useUrlQuery();
  const router = useRouter();
  const query = useMemo(() => parseCreateQuery(params), [params]);
  // U13: a video opened by a link without a step belongs to the editor (③ and ④ moved there); a link with a step stays here.
  const editorTimeline = editorTimelineOf(query, featureFlags.editorV3);
  useEffect(() => {
    if (editorTimeline) router.replace(editorHref(editorTimeline));
  }, [editorTimeline, router]);
  const [statusFor, setStatusFor] = useState<{ id: string; status: RenderStatus | null } | null>(null);

  // A script opened by link (`/?timeline=<id>`) goes to ③ or ④ depending on whether it has a video.
  useEffect(() => {
    const id = query.timeline;
    if (!id || editorTimeline) return;
    let cancelled = false;
    getTimelineDetail(id)
      .then((detail) => {
        if (!cancelled) setStatusFor({ id, status: detail.render_status ?? null });
      })
      .catch(() => {
        if (!cancelled) setStatusFor({ id, status: null });
      });
    return () => {
      cancelled = true;
    };
  }, [query.timeline, editorTimeline]);

  const go = useCallback(
    (next: Partial<CreateQuery>, mode?: "push" | "replace") => setQuery(createQueryParams(next), mode),
    [setQuery]
  );
  const timelineId = query.timeline;
  const renderStatus = statusFor && statusFor.id === timelineId ? statusFor.status : undefined;
  const step = resolveStep(query, renderStatus ?? null);
  // On ③ / ④ the link's job is the render just queued: it travels between ③ and ④ so ④ keeps watching
  // that render, and is dropped on the way to ① / ② (which watch idea jobs).
  const renderJob = step === "script" || step === "render" ? query.job : null;
  const openScript = useCallback(
    (id: string, mode?: "push" | "replace") => go({ timeline: id, step: "script" }, mode),
    [go]
  );
  const scriptQueued = useCallback(
    (conceptId: string, job: JobOut) => go({ step: "ideas", job: job.id, concept: conceptId }),
    [go]
  );
  // "Thử lại" on ② made a new job: watch that one, keeping the rest of the link (script, idea being written).
  const ideaRetried = useCallback(
    (job: JobOut) => go({ timeline: query.timeline, step: "ideas", job: job.id, concept: query.concept }),
    [go, query.timeline, query.concept]
  );
  const backToScript = useCallback(() => {
    if (timelineId) go({ timeline: timelineId, step: "script", job: renderJob });
  }, [go, timelineId, renderJob]);
  const openRender = useCallback(() => {
    if (timelineId) go({ timeline: timelineId, step: "render", job: renderJob });
  }, [go, timelineId, renderJob]);
  // Going back to ① / ② keeps the script in the link (with an explicit step), so ③ stays one click away.
  const select = useCallback(
    (target: CreateStep) => {
      if (target === "describe") go(timelineId ? { timeline: timelineId, step: target } : {});
      else if (target === "ideas") go({ timeline: timelineId, step: target });
      else if (timelineId) go({ timeline: timelineId, step: target, job: renderJob });
    },
    [go, timelineId, renderJob]
  );

  if (editorTimeline || (timelineId && !query.step && renderStatus === undefined)) {
    return <p className="p-8 text-center text-sm text-slate-400">Đang mở…</p>;
  }

  return (
    <div className="max-w-4xl mx-auto space-y-5">
      <h1 className="text-2xl font-black text-white tracking-tight">Tạo video</h1>
      <CreateReminders />
      <StepBar current={step} reachable={reachableSteps(query, renderStatus ?? null)} onSelect={select} />
      {step === "describe" && <StepDescribe onQueued={(job) => go({ step: "ideas", job: job.id })} />}
      {step === "ideas" && (
        <StepIdeas
          jobId={query.job}
          conceptId={query.concept}
          onScriptQueued={scriptQueued}
          onOpenScript={openScript}
          onRetried={ideaRetried}
        />
      )}
      {step === "script" && timelineId && (
        <StepScript
          key={timelineId}
          timelineId={timelineId}
          onRenderQueued={(job) => go({ timeline: timelineId, step: "render", job: job.id })}
          onOpenRender={openRender}
          onRedoQueued={scriptQueued}
          onDeleted={() => go({ step: "ideas" })}
        />
      )}
      {step === "render" && timelineId && (
        <StepRender
          key={timelineId}
          timelineId={timelineId}
          renderJobId={query.job}
          onBackToScript={backToScript}
          onOpenTimeline={openScript}
          onRedoQueued={scriptQueued}
          onDeleted={() => go({ step: "ideas" })}
        />
      )}
    </div>
  );
}
