import type { JobOut } from "@/lib/api";

const FINISHED: readonly JobOut["status"][] = ["succeeded", "failed", "cancelled"];

export function isJobFinished(job: Pick<JobOut, "status">): boolean {
  return FINISHED.includes(job.status);
}

/**
 * `JobOut.result` is an untyped object in the API ("Thiếu ở API": no typed result). The planning
 * worker writes the new script's `timeline_id` there; read it only through this guard.
 */
export function resultTimelineId(job: Pick<JobOut, "result">): string | null {
  const value = job.result?.["timeline_id"];
  return typeof value === "string" && value.trim() ? value : null;
}

/**
 * A queued job that waits for the AI (Claude, Codex or Antigravity: account being switched, usage
 * limit until its reset): the server sets `waiting_until` and puts the plain message for staff,
 * naming that AI, in `last_error`. It runs again by itself; `retryJob` runs it at once (after
 * staff switched account). The AI's name for badges comes from `useAiProvider`.
 */
export function isAiWaiting(job: Pick<JobOut, "status" | "waiting_until">): boolean {
  return job.status === "queued" && Boolean(job.waiting_until);
}

/** The old name of `isAiWaiting`, kept so other branches still compile. */
export const isClaudeWaiting = isAiWaiting;
