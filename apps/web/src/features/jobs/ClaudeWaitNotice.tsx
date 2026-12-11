"use client";

import React, { useState } from "react";
import { Clock } from "lucide-react";
import { ApiError, retryJob, type JobOut } from "@/lib/api";
import { friendlyError, friendlyJobError } from "@/lib/labels";
import { aiWaitFallback, aiWaitNotice, useAiProvider } from "@/lib/aiProvider";

export interface ClaudeWaitNoticeProps {
  /** Queued jobs waiting for the AI (`isAiWaiting`); the first one's message is shown. */
  jobs: JobOut[];
  /** Called after the jobs were asked to run now (ask the server again). */
  onRetried: () => void;
}

/**
 * A job waiting for the AI (the one chosen in Cài đặt: Claude, Codex, Antigravity) is not an
 * error: it runs again by itself. Shows the server's plain message, which names that AI, and
 * "Thử lại ngay" for staff who just switched to another account. (The file keeps its old name.)
 */
export default function ClaudeWaitNotice({ jobs, onRetried }: ClaudeWaitNoticeProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const provider = useAiProvider(jobs.length > 0);
  if (jobs.length === 0) return null;
  // The notice of its kind (wait_reason) leads; the server's sentence, with the time it runs again, follows.
  const notice = aiWaitNotice(provider, jobs[0].wait_reason);
  const serverWords = friendlyJobError(jobs[0], "").text;

  const retryNow = async () => {
    setBusy(true);
    setError(null);
    try {
      for (const job of jobs) {
        try {
          await retryJob(job.id);
        } catch (err) {
          // The worker took this job between the page's last look and the click: it is
          // already running, which is what the button asked for. Go on with the others.
          if (!(err instanceof ApiError && err.status === 409 && err.code === "job_active")) throw err;
        }
      }
      onRetried();
    } catch (err) {
      setError(friendlyError(err, "Chưa thử lại được. Thử lại sau ít phút.").text);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      data-testid="claude-wait"
      data-provider={provider.name}
      role="status"
      className="p-4 rounded-2xl bg-amber-500/10 border border-amber-500/30 space-y-2"
    >
      <p className="text-sm text-amber-100 flex items-start gap-2">
        <Clock className="w-4 h-4 mt-0.5 shrink-0 text-amber-300" aria-hidden />
        <span>
          {notice ? notice.text : friendlyJobError(jobs[0], aiWaitFallback(provider)).text}
          {notice && serverWords && <span className="block mt-1 text-xs opacity-80">{serverWords}</span>}
        </span>
      </p>
      <button
        type="button"
        onClick={retryNow}
        disabled={busy}
        className="px-3.5 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 text-white text-xs font-bold disabled:opacity-[0.48]"
      >
        {busy ? "Đang gửi…" : "Thử lại ngay"}
      </button>
      {error && <p className="text-xs text-red-300">{error}</p>}
    </div>
  );
}
