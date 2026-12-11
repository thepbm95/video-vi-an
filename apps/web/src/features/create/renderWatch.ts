import type { JobOut, TimelineDetail } from "@/lib/api";
import { IN_FLIGHT_STATUSES } from "@/lib/labels";

export interface RenderSnapshot {
  timeline: TimelineDetail;
  /** The render job asked for in this session (`?job=`), if known. */
  job: JobOut | null;
  /** Editorial QC jobs waiting for Claude (account switch, usage limit) while the video is at
   * that stage. Thiếu ở API: a job does not say which render it is for, so every waiting one
   * counts (they wait for the same Claude account anyway). */
  claudeWaits?: JobOut[];
}

export function renderJobFailed({ job }: RenderSnapshot): boolean {
  return Boolean(job && (job.status === "failed" || job.status === "cancelled"));
}

export function renderSettled(snapshot: RenderSnapshot): boolean {
  const { timeline, job } = snapshot;
  // Until the worker picks the job up, the timeline still shows the previous render.
  if (job && (job.status === "queued" || job.status === "running")) return false;
  if (renderJobFailed(snapshot)) return true;
  const status = timeline.render_status;
  if (!status) return true;
  return !IN_FLIGHT_STATUSES.includes(status);
}
