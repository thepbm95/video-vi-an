"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RefreshCw, Search } from "lucide-react";
import {
  getConcepts,
  getJobDetail,
  getTimelines,
  retryJob,
  scriptConcept,
  setTimelineFeatured,
  type JobOut,
} from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import { useElapsedSeconds } from "@/lib/useElapsedSeconds";
import { isAiWaiting, isJobFinished } from "@/lib/jobs";
import { formatWait, friendlyError, type FriendlyMessage } from "@/lib/labels";
import { aiFailureMessage, useAiProvider } from "@/lib/aiProvider";
import {
  arrangeSections,
  countByFilter,
  numberIdeas,
  type IdeaFilter,
  type IdeaLike,
} from "./ideaCards";
import IdeaCard from "./IdeaCard";
import Notice from "./Notice";
import ClaudeWaitNotice from "@/features/jobs/ClaudeWaitNotice";

export const IDEAS_POLL_MS = 4000;

export interface StepIdeasProps {
  /** The job this step watches: a generate job, or (with conceptId) the job writing that idea's script. */
  jobId: string | null;
  conceptId: string | null;
  onScriptQueued: (conceptId: string, job: JobOut) => void;
  /** "replace" when the step opens ③ by itself, so Back does not land on a page that jumps to ③ again. */
  onOpenScript: (timelineId: string, mode?: "push" | "replace") => void;
  /** "Thử lại" made a new job (the server answers with it): the page should watch that one instead. */
  onRetried?: (job: JobOut) => void;
  /** "library": the Ý tưởng tab of Video của tôi (no step heading, no pointer back to step ①). Default "step". */
  variant?: "step" | "library";
}

// The scripts in the kho. If they cannot be read, the ideas show as before (no kho link); the list still loads.
async function loadKho() {
  try {
    return await getTimelines({ limit: 200, archived: true });
  } catch {
    return null;
  }
}

const FILTERS: [IdeaFilter, string][] = [
  ["all", "Tất cả"],
  ["scripted", "Đã có kịch bản"],
  ["unscripted", "Chưa có kịch bản"],
];

// 409 job_active: the server says the job is already running, which is what "Thử lại" asked for.
function isJobActive(err: unknown): boolean {
  const { status, code } = (err ?? {}) as { status?: unknown; code?: unknown };
  return status === 409 && code === "job_active";
}

export default function StepIdeas({ jobId, conceptId, onScriptQueued, onOpenScript, onRetried, variant = "step" }: StepIdeasProps) {
  const [items, setItems] = useState<IdeaLike[]>([]);
  const [retrying, setRetrying] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<FriendlyMessage | null>(null);
  const [actionError, setActionError] = useState<FriendlyMessage | null>(null);
  const [scriptingIds, setScriptingIds] = useState<string[]>([]);
  const [pollErrorJobId, setPollErrorJobId] = useState<string | null>(null);
  const [filter, setFilter] = useState<IdeaFilter>("all");
  const [query, setQuery] = useState("");
  const [featureBusyId, setFeatureBusyId] = useState<string | null>(null);
  const [featureError, setFeatureError] = useState<{ id: string; message: string } | null>(null);

  const load = useCallback(async (): Promise<IdeaLike[]> => {
    const [concepts, page, kho] = await Promise.all([getConcepts(), getTimelines({ limit: 200 }), loadKho()]);
    const timelines = page?.items ?? [];
    const khoItems = kho?.items ?? [];
    const next = (concepts ?? []).map((concept) => {
      const timeline = timelines.find((t) => t.concept_id === concept.id);
      // The kho is looked at only for an idea with no script in the library.
      const archivedTimeline = timeline ? undefined : khoItems.find((t) => t.concept_id === concept.id);
      return { concept, timeline, archivedTimeline };
    });
    setItems(next);
    return next;
  }, []);

  useEffect(() => {
    let cancelled = false;
    load()
      .then(() => {
        if (!cancelled) setLoadError(null);
      })
      .catch((err) => {
        if (!cancelled) setLoadError(friendlyError(err, "Không tải được danh sách ý tưởng."));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [load]);

  const fetchJob = useCallback(async () => {
    if (!jobId) throw new Error("Chưa có việc nào để theo dõi.");
    try {
      return await getJobDetail(jobId);
    } catch (err) {
      setPollErrorJobId(jobId); // remember which job the error belongs to
      throw err;
    }
  }, [jobId]);
  const poll = usePoll<JobOut>(jobId, fetchJob, isJobFinished, IDEAS_POLL_MS);
  // usePoll keeps the previous key's data for one render after the key changes: never act on another job's result.
  const job = poll.data && poll.data.id === jobId ? poll.data : null;
  const provider = useAiProvider(Boolean(job?.error_code));
  // Same gate as `job`: an error of a previous job is never shown for the current one.
  const pollFailed = Boolean(poll.error) && pollErrorJobId === jobId;
  const running = Boolean(jobId) && !pollFailed && (!job || !isJobFinished(job));
  const failed = Boolean(job && (job.status === "failed" || job.status === "cancelled"));
  // Queued until the AI is usable again (account switch, usage limit): polling goes on meanwhile.
  const aiWait = running && job && isAiWaiting(job) ? job : null;
  const elapsed = useElapsedSeconds(running && job ? job.created_at : null);

  // A script job that failed or was cancelled frees its idea card (the "Viết kịch bản" button comes back).
  useEffect(() => {
    if (!failed || !conceptId) return;
    setScriptingIds((prev) => (prev.includes(conceptId) ? prev.filter((id) => id !== conceptId) : prev));
  }, [failed, conceptId, job?.id]);

  // When the watched job succeeds: reload; a script job then opens step ③ of that idea, replacing the
  // waiting entry in the history (Back from ③ would otherwise see the finished job and jump to ③ again).
  const handledRef = useRef<string | null>(null);
  useEffect(() => {
    if (!job || job.status !== "succeeded" || handledRef.current === job.id) return;
    handledRef.current = job.id;
    load()
      .then((fresh) => {
        if (!conceptId) return;
        const scripted = fresh.find((item) => item.concept.id === conceptId)?.timeline;
        if (scripted) onOpenScript(scripted.id, "replace");
        else
          setActionError({
            text: "AI đã xong nhưng chưa thấy kịch bản của ý tưởng này. Thử bấm “Viết kịch bản” lại.",
            menuLink: false,
          });
      })
      .catch((err) => setLoadError(friendlyError(err, "Không tải được danh sách ý tưởng.")));
  }, [job, conceptId, load, onOpenScript]);

  // Thử lại on a failed job makes a new job and the server answers with it: the page follows that one,
  // not the failed id it was watching. A second tap while the answer is on its way sends nothing.
  const retryingRef = useRef(false);
  const retry = async () => {
    if (!jobId || retryingRef.current) return;
    retryingRef.current = true;
    setRetrying(true);
    setActionError(null);
    try {
      const next = await retryJob(jobId);
      if (next.id !== jobId && onRetried) onRetried(next);
      else poll.restart(); // the same job was run again (waiting for the AI): ask it again
    } catch (err) {
      // The worker already took this job: it is running, so ask again instead of showing an error.
      if (isJobActive(err)) poll.restart();
      else setActionError(friendlyError(err, "Chưa thử lại được. Thử lại sau ít phút."));
    } finally {
      retryingRef.current = false;
      setRetrying(false);
    }
  };

  // Ideas whose "Viết kịch bản" request is on its way: a second tap before the answer sends nothing.
  const sendingScriptRef = useRef(new Set<string>());
  const writeScript = async (id: string) => {
    if (sendingScriptRef.current.has(id)) return;
    sendingScriptRef.current.add(id);
    setActionError(null);
    try {
      const queued = await scriptConcept(id);
      setScriptingIds((prev) => (prev.includes(id) ? prev : [...prev, id]));
      onScriptQueued(id, queued);
    } catch (err) {
      setActionError(friendlyError(err, "Không gửi được yêu cầu viết kịch bản."));
    } finally {
      sendingScriptRef.current.delete(id);
    }
  };

  const toggleFeatured = async (timelineId: string, featured: boolean) => {
    setFeatureBusyId(timelineId);
    setFeatureError(null);
    try {
      const updated = await setTimelineFeatured(timelineId, featured);
      setItems((prev) =>
        prev.map((item) =>
          item.timeline?.id === timelineId ? { ...item, timeline: { ...item.timeline, ...updated } } : item
        )
      );
    } catch (err) {
      setFeatureError({
        id: timelineId,
        message: `Không đổi được trạng thái chọn: ${friendlyError(err, "lỗi không rõ").text}`,
      });
    } finally {
      setFeatureBusyId(null);
    }
  };

  // Ideas of the run that just finished (Thiếu ở API: a job does not list the ideas it created,
  // so "vừa lên" = created at or after the job was created).
  const freshIds = useMemo(() => {
    if (!job || conceptId || job.status !== "succeeded") return new Set<string>();
    const since = Date.parse(job.created_at);
    return new Set(
      items.filter((item) => Date.parse(item.concept.created_at) >= since).map((item) => item.concept.id)
    );
  }, [job, conceptId, items]);
  const freshItems = items.filter((item) => freshIds.has(item.concept.id));
  const otherItems = items.filter((item) => !freshIds.has(item.concept.id));
  const numbers = useMemo(() => numberIdeas(items.map((item) => item.concept)), [items]);
  const counts = countByFilter(otherItems);
  const sections = arrangeSections(otherItems, filter, query, new Date());

  const renderCard = (item: IdeaLike) => (
    <IdeaCard
      key={item.concept.id}
      item={item}
      number={numbers.get(item.concept.id)}
      scriptingNow={scriptingIds.includes(item.concept.id) || (running && conceptId === item.concept.id)}
      onWriteScript={writeScript}
      onOpenScript={onOpenScript}
      onToggleFeatured={toggleFeatured}
      featureBusy={featureBusyId === item.timeline?.id}
      featureError={featureError && featureError.id === item.timeline?.id ? featureError.message : null}
    />
  );

  return (
    <section className="space-y-5">
      {variant === "step" && <h2 className="text-lg font-bold text-white">Chọn ý tưởng</h2>}

      {aiWait && <ClaudeWaitNotice jobs={[aiWait]} onRetried={poll.restart} />}

      {running && !aiWait && (
        <div role="status" className="p-4 rounded-2xl bg-slate-900 border border-orange-500/30 space-y-2">
          <p className="text-sm font-semibold text-orange-300 flex items-center gap-2">
            <RefreshCw className="w-4 h-4 animate-spin" aria-hidden />
            {conceptId ? "AI đang viết kịch bản…" : "AI đang lên ý tưởng…"}
          </p>
          <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
            <div className="h-full w-1/3 bg-orange-500 animate-pulse" />
          </div>
          <p className="text-xs text-slate-400">
            Đã chờ {formatWait(elapsed)}. Trang tự cập nhật, bạn không cần bấm gì.
          </p>
        </div>
      )}

      {pollFailed && (
        <div className="space-y-2">
          <Notice message={{ text: "Mất kết nối khi hỏi tiến độ.", menuLink: false }} />
          <button type="button" onClick={poll.restart} className="px-3.5 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold">
            Hỏi lại
          </button>
        </div>
      )}

      {failed && job && (
        <div className="space-y-2">
          <Notice message={aiFailureMessage(provider, job, "AI chưa làm xong việc này. Bấm “Thử lại”.")} />
          <button
            type="button"
            onClick={retry}
            disabled={retrying}
            aria-busy={retrying}
            className="px-3.5 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 text-white text-xs font-bold disabled:opacity-[0.48]"
          >
            Thử lại
          </button>
        </div>
      )}

      {actionError && <Notice message={actionError} />}
      {loadError && <Notice message={loadError} />}
      {loading && <p className="text-sm text-slate-400">Đang tải ý tưởng…</p>}

      {freshItems.length > 0 && (
        <div data-testid="fresh-ideas" className="space-y-3">
          <h3 className="text-base font-black text-white">Ý tưởng vừa lên</h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 items-start">{freshItems.map(renderCard)}</div>
        </div>
      )}
      {job?.status === "succeeded" && !conceptId && freshItems.length === 0 && !loading && (
        <p className="text-sm text-slate-300">Lượt này chưa có ý tưởng mới.</p>
      )}

      {!loading && otherItems.length === 0 && freshItems.length === 0 && !running && (
        <p className="text-sm text-slate-300">
          {variant === "step"
            ? "Chưa có ý tưởng nào. Quay lại bước ① để lên ý tưởng."
            : "Chưa có ý tưởng nào. Vào Tạo video để lên ý tưởng."}
        </p>
      )}

      {otherItems.length > 0 && (
        <div className="space-y-4">
          <h3 className="text-base font-black text-white">
            {freshItems.length > 0 ? "Ý tưởng trước đây" : "Tất cả ý tưởng"}
          </h3>
          <div className="flex flex-col md:flex-row md:items-center gap-3">
            <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Lọc ý tưởng">
              {FILTERS.map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={filter === value}
                  onClick={() => setFilter(value)}
                  className={`px-3.5 py-1.5 rounded-full text-xs font-semibold border ${
                    filter === value ? "bg-orange-600 border-orange-500 text-white" : "bg-slate-800 border-slate-700 text-slate-300"
                  }`}
                >
                  {`${label} (${counts[value]})`}
                </button>
              ))}
            </div>
            <div className="relative md:ml-auto md:w-72">
              <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" aria-hidden />
              <input
                type="search"
                aria-label="Tìm ý tưởng theo tiêu đề hoặc chữ mở đầu"
                placeholder="Tìm theo tiêu đề hoặc chữ mở đầu..."
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                className="w-full pl-9 pr-3 py-2 rounded-xl bg-slate-900 border border-slate-700 text-white text-xs"
              />
            </div>
          </div>
          {sections.length === 0 && (
            <p className="text-slate-300 text-sm">Không có ý tưởng nào khớp bộ lọc hoặc từ khoá tìm.</p>
          )}
          {sections.map((section) => (
            <div key={section.key} data-testid="idea-section" className="space-y-4">
              <h3
                data-testid="section-heading"
                className="sticky top-16 z-10 px-3 py-2.5 rounded-lg bg-slate-900/95 border border-slate-700 text-base font-black text-white"
              >
                {section.title}
              </h3>
              {(section.dayGroups ?? [{ key: section.key, heading: null, items: section.items }]).map((group) => (
                <div key={group.key} className="space-y-3">
                  {group.heading && (
                    <h4 data-testid="day-heading" className="px-1 text-sm font-bold text-slate-300">
                      {group.heading}
                    </h4>
                  )}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4 items-start">{group.items.map(renderCard)}</div>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
