"use client";

import React, { useEffect, useState, useCallback } from "react";
import {
  getJobs,
  getJobLogs,
  retryJob,
  type JobOut,
  type JobLogs,
} from "@/lib/api";
import {
  Activity,
  RefreshCw,
  CheckCircle2,
  Clock,
  AlertCircle,
  RotateCcw,
  Terminal,
  Cpu,
  type LucideIcon,
} from "lucide-react";
import { useRouteId } from "@/lib/useRouteId";
import { isAiWaiting } from "@/lib/jobs";
import { aiFailureNotice, aiWaitingBadge, aiWaitNotice, useAiProvider } from "@/lib/aiProvider";
import { Spinner } from "@/components/Spinner";
import { LOG_ERROR_LABEL } from "@/lib/labels";

const JOB_KIND_LABELS: Record<string, string> = {
  source_analyze: "Phân tích video nguồn",
  tts_generate: "Tạo giọng đọc thuyết minh",
  render_review: "Dựng bản duyệt",
  render_preview: "Dựng video",
  source_sync: "Đồng bộ nguồn video",
  source_import: "Nhập tệp video vào kho",
  brand_sync: "Đồng bộ thương hiệu & Menu",
  concept_generate: "Sinh ý tưởng video AI",
  editorial_qc: "AI xem lại nội dung video",
  music_import: "Nhập nhạc nền bản quyền",
  source_index: "Chuẩn bị để tìm cảnh",
  source_download: "Tải video nguồn",
  voice_sample: "Nghe thử giọng đọc",
  cleanup: "Dọn tệp tạm",
  export: "Xuất video để đăng",
};
// A kind with no staff word never shows its code.
const getJobKindLabel = (kind: string) => JOB_KIND_LABELS[kind] ?? "Việc nền khác";

const STATUS_BADGES: Record<string, { Icon: LucideIcon; label: string; tone: string; spin?: boolean }> = {
  running: { Icon: RefreshCw, label: "Đang chạy", tone: "bg-blue-500/10 text-blue-400 border border-blue-500/20", spin: true },
  succeeded: { Icon: CheckCircle2, label: "Thành công", tone: "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20" },
  failed: { Icon: AlertCircle, label: "Thất bại", tone: "bg-red-500/10 text-red-400 border border-red-500/20" },
  queued: { Icon: Clock, label: "Trong hàng chờ", tone: "bg-amber-500/10 text-amber-400 border border-amber-500/20" },
};

const getStatusBadge = (status: string) => {
  const badge = STATUS_BADGES[status];
  if (!badge) {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-slate-800 text-slate-300">
        {status}
      </span>
    );
  }
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold ${badge.tone}`}>
      <badge.Icon className={`w-3.5 h-3.5${badge.spin ? " animate-spin" : ""}`} />
      <span>{badge.label}</span>
    </span>
  );
};

interface JobsTimelineViewProps {
  jobId?: string;
}

export default function JobsTimelineView({ jobId }: JobsTimelineViewProps = {}) {
  const effectiveJobId = useRouteId(jobId);
  const [jobs, setJobs] = useState<JobOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Selected job for logs modal/drawer
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [logs, setLogs] = useState<JobLogs | null>(null);
  const [logsLoading, setLogsLoading] = useState(false);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  // The AI's name is asked for only when a job really waits for it.
  const provider = useAiProvider(jobs.some((job) => isAiWaiting(job) || Boolean(job.error_code)));

  const fetchJobsList = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getJobs({ limit: 100 });
      setJobs(data.items || []);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Không thể tải danh sách tác vụ"
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchJobsList();
  }, [fetchJobsList]);

  const handleRetryJob = useCallback(async (targetJobId: string) => {
    setRetryingId(targetJobId);
    setError(null);
    try {
      await retryJob(targetJobId);
      await fetchJobsList();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể thử lại tác vụ");
    } finally {
      setRetryingId(null);
    }
  }, [fetchJobsList]);

  const handleViewLogs = useCallback(async (targetJobId: string) => {
    setSelectedJobId(targetJobId);
    setLogsLoading(true);
    try {
      const logData = await getJobLogs(targetJobId);
      setLogs(logData);
    } catch {
      setLogs({
        job_id: targetJobId,
        lines: [`${LOG_ERROR_LABEL}: Không thể lấy chi tiết nhật ký`],
        truncated: false,
      });
    } finally {
      setLogsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (
      effectiveJobId &&
      effectiveJobId !== "jobs" &&
      effectiveJobId !== "preview"
    ) {
      handleViewLogs(effectiveJobId);
    }
  }, [effectiveJobId, handleViewLogs]);

  const formatDateTime = (iso: string | null | undefined) => {
    if (!iso) return "--";
    try {
      const d = new Date(iso);
      return d.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    } catch {
      return iso;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-black text-white tracking-tight">
            Tiến độ tác vụ & Nhật ký xử lý
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            Theo dõi quá trình trích xuất cảnh, suy luận giọng đọc AI, dựng video và trạng thái thử lại
          </p>
        </div>

        <button
          onClick={fetchJobsList}
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm border border-slate-700 transition-colors"
        >
          <RefreshCw className="w-4 h-4" />
          <span>Làm mới tiến độ</span>
        </button>
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-red-950/40 border border-red-900/60 text-xs text-red-300 flex items-start gap-2">
          <AlertCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      {/* Loading state */}
      {loading && <Spinner label="Đang tải danh sách tác vụ..." />}

      {/* Empty state */}
      {!loading && !error && jobs.length === 0 && (
        <div className="p-16 text-center rounded-2xl border border-slate-800 space-y-3">
          <Activity className="w-12 h-12 text-slate-600 mx-auto" />
          <h2 className="text-base font-bold text-slate-300">
            Hàng đợi công việc hiện đang trống
          </h2>
          <p className="text-xs text-slate-500">
            Khi bạn bắt đầu nhập video nguồn hoặc dựng bản nháp, các tác vụ nền sẽ xuất hiện tại đây.
          </p>
        </div>
      )}

      {/* Jobs List */}
      {!loading && jobs.length > 0 && (
        <div className="space-y-4">
          {jobs.map((job) => {
            const isRetrying = job.status === "failed" && job.attempt < job.max_attempts;
            const waitingForAi = isAiWaiting(job);
            const waitNotice = waitingForAi ? aiWaitNotice(provider, job.wait_reason) : null;
            // A failed job whose failure came from the AI (error_code) reads the notice of its kind.
            const failNotice = !waitingForAi ? aiFailureNotice(provider, job.error_code) : null;

            return (
              <div
                key={job.id}
                className="p-5 rounded-2xl border border-slate-800 hover:border-slate-700 transition-all space-y-3 shadow-sm"
              >
                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                  <div className="flex items-center gap-3">
                    <div className="w-9 h-9 rounded-xl bg-orange-500/10 text-orange-400 flex items-center justify-center shrink-0">
                      <Cpu className="w-5 h-5" />
                    </div>
                    <div>
                      <h2 className="text-base font-bold text-white">
                        {getJobKindLabel(job.kind)}
                      </h2>
                      <span className="font-mono text-xs text-slate-500 block">
                        Mã tác vụ: {job.id}
                      </span>
                    </div>
                  </div>

                  <div className="flex items-center gap-3 self-start sm:self-auto">
                    {waitingForAi ? (
                      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold bg-amber-500/10 text-amber-400 border border-amber-500/20">
                        <Clock className="w-3.5 h-3.5" />
                        <span>{aiWaitingBadge(provider)}</span>
                      </span>
                    ) : (
                      getStatusBadge(job.status)
                    )}

                    {waitingForAi && (
                      <button
                        onClick={() => handleRetryJob(job.id)}
                        disabled={retryingId === job.id}
                        aria-label={`Thử lại ngay ${job.id}`}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-500/10 hover:bg-amber-500/20 text-amber-400 text-xs font-medium border border-amber-500/30 transition-colors disabled:opacity-[0.48]"
                      >
                        <RotateCcw className={`w-3.5 h-3.5 ${retryingId === job.id ? "animate-spin" : ""}`} />
                        <span>{retryingId === job.id ? "Đang gửi..." : "Thử lại ngay"}</span>
                      </button>
                    )}

                    {job.status === "failed" && (
                      <button
                        onClick={() => handleRetryJob(job.id)}
                        disabled={retryingId === job.id}
                        aria-label={`Thử lại ${job.id}`}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-500/10 hover:bg-amber-500/20 text-amber-400 text-xs font-medium border border-amber-500/30 transition-colors disabled:opacity-[0.48]"
                      >
                        <RotateCcw className={`w-3.5 h-3.5 ${retryingId === job.id ? "animate-spin" : ""}`} />
                        <span>{retryingId === job.id ? "Đang gửi..." : "Thử lại"}</span>
                      </button>
                    )}

                    <button
                      onClick={() => handleViewLogs(job.id)}
                      aria-label={`Xem nhật ký ${job.id}`}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 text-slate-300 text-xs font-medium border border-slate-700 transition-colors"
                    >
                      <Terminal className="w-3.5 h-3.5 text-orange-400" />
                      <span>Xem nhật ký</span>
                    </button>
                  </div>
                </div>

                {/* Attempt / Retry state */}
                <div className="flex flex-wrap items-center gap-4 text-xs text-slate-400 pt-1">
                  <span className="font-semibold text-slate-300">
                    {isRetrying
                      ? `Lần thử ${job.attempt}/${job.max_attempts} (sẽ tự động thử lại)`
                      : `Lần thử ${job.attempt}/${job.max_attempts}`}
                  </span>
                  <span>Khởi tạo: {formatDateTime(job.created_at)}</span>
                  {job.started_at && <span>Bắt đầu: {formatDateTime(job.started_at)}</span>}
                  {job.finished_at && <span>Kết thúc: {formatDateTime(job.finished_at)}</span>}
                </div>

                {/* A wait for the AI is not an error: the server's plain message, in amber */}
                {waitingForAi && job.last_error && (
                  <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-xs text-amber-200 flex items-start gap-2">
                    <Clock className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                    <span>
                      {waitNotice?.text ?? job.last_error}
                      {waitNotice && <span className="block mt-1 opacity-80">{job.last_error}</span>}
                    </span>
                  </div>
                )}

                {/* Error message if failed */}
                {!waitingForAi && (job.last_error || failNotice) && (
                  <div className="p-3 rounded-xl bg-red-950/40 border border-red-900/60 text-xs text-red-300 flex items-start gap-2">
                    <AlertCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
                    <span>{failNotice ? failNotice.text : job.last_error}</span>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Logs Modal / Drawer */}
      {selectedJobId && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="w-full max-w-3xl rounded-2xl bg-slate-900 border border-slate-700 shadow-2xl overflow-hidden flex flex-col max-h-[80vh]">
            <div className="p-4 border-b border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Terminal className="w-4 h-4 text-orange-400" />
                <h3 className="text-sm font-bold text-white">
                  Nhật ký chi tiết tác vụ: {selectedJobId}
                </h3>
              </div>
              <button
                onClick={() => setSelectedJobId(null)}
                className="text-slate-400 hover:text-white text-xs px-2 py-1 rounded bg-slate-800"
              >
                Đóng
              </button>
            </div>

            <div className="p-4 overflow-y-auto space-y-2 font-mono text-xs flex-1 bg-black/60">
              {logsLoading ? (
                <div className="text-center py-8 text-slate-400">
                  <RefreshCw className="w-5 h-5 animate-spin mx-auto mb-2 text-orange-400" />
                  <span>Đang tải nhật ký...</span>
                </div>
              ) : logs?.lines && logs.lines.length > 0 ? (
                logs.lines.map((line, idx) => (
                  <div key={idx} className="flex items-start gap-3 text-slate-300 leading-relaxed">
                    <span className="text-slate-500 shrink-0 select-none">#{idx + 1}</span>
                    <span className="flex-1 break-words">{line}</span>
                  </div>
                ))
              ) : (
                <p className="text-slate-500 text-center py-8">Chưa có dòng log nào được ghi lại.</p>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
