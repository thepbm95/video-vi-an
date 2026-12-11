"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { CheckCircle2, Loader2, AlertTriangle } from "lucide-react";
import { getJobCountsByKind, type JobKind, type JobStatusCounts } from "@/lib/api";

const REFRESH_MS = 5000;

interface Stage {
  kind: JobKind;
  title: string;
  hint: string;
}

// The pipeline a new clip goes through; every number below is read from the real job queue.
const STAGES: Stage[] = [
  { kind: "source_import", title: "1. Nhập clip", hint: "Lưu tệp vào hệ thống, bỏ tệp trùng" },
  {
    kind: "source_analyze",
    title: "2. Phân tích cảnh",
    hint: "Cắt cảnh, đọc chữ trên hình, phiên âm lời nói",
  },
  {
    kind: "source_index",
    title: "3. Chuẩn bị để tìm cảnh",
    hint: "Sau bước này tab Tìm cảnh mới tìm được",
  },
];

type Counts = Partial<Record<JobKind, JobStatusCounts>>;

export default function ProcessingProgress() {
  const [counts, setCounts] = useState<Counts | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);

  const load = useCallback(async () => {
    try {
      setCounts(await getJobCountsByKind(STAGES.map((s) => s.kind)));
      setError(null);
      setUpdatedAt(new Date());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không đọc được tiến độ xử lý");
    }
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(() => {
      if (typeof document === "undefined" || !document.hidden) load();
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  const all = counts ? STAGES.map((s) => counts[s.kind]).filter(Boolean) : [];
  const total = all.reduce((sum, c) => sum + (c?.total ?? 0), 0);
  const active = all.reduce((sum, c) => sum + (c?.queued ?? 0) + (c?.running ?? 0), 0);
  const failed = all.reduce((sum, c) => sum + (c?.failed ?? 0), 0);
  // Báo lỗi theo clip: clip đã retry thành công không còn tính. Máy chủ cũ không có số này thì dùng số tác vụ lỗi.
  const clipsFailed = counts?.source_import?.failedClips;
  const failedShown = clipsFailed ?? failed;

  return (
    <section
      aria-label="Tiến độ xử lý clip"
      className="p-5 rounded-2xl bg-slate-900/70 border border-slate-800 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-bold text-white flex items-center gap-2">
          {active > 0 ? (
            <Loader2 className="w-4 h-4 animate-spin text-orange-400" aria-hidden />
          ) : (
            <CheckCircle2 className="w-4 h-4 text-emerald-400" aria-hidden />
          )}
          Tiến độ xử lý clip
        </h2>
        <span className="text-xs text-slate-500">
          {updatedAt
            ? `Tự cập nhật mỗi 5 giây · lúc ${updatedAt.toLocaleTimeString("vi-VN")}`
            : "Đang đọc..."}
        </span>
      </div>

      {error && (
        <p role="alert" className="text-xs text-red-300">
          {error}
        </p>
      )}

      {counts && total === 0 && !error && (
        <p className="text-sm text-slate-400">
          Chưa có clip nào được xử lý. Vào mục Nguồn clip, bấm &ldquo;Nhập clip từ máy&rdquo;.
        </p>
      )}

      {counts && total > 0 && (
        <div className="grid gap-4 md:grid-cols-3">
          {STAGES.map((stage) => {
            const c = counts[stage.kind] ?? { queued: 0, running: 0, succeeded: 0, failed: 0, total: 0 };
            const percent = c.total > 0 ? Math.round((c.succeeded / c.total) * 100) : 0;
            const done = c.total > 0 && c.queued + c.running === 0;
            // Thanh chỉ vàng khi còn clip lỗi thật: tác vụ lỗi cũ đã retry xong không tô vàng nữa.
            // Máy chủ cũ không có số clip lỗi thì dùng số tác vụ lỗi.
            const stageFailed = clipsFailed === undefined || clipsFailed > 0 ? c.failed : 0;
            return (
              <div key={stage.kind} data-stage={stage.kind} className="space-y-1.5">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="text-sm font-semibold text-slate-200">{stage.title}</span>
                  <span className="text-sm text-slate-300">
                    <span data-testid={`done-${stage.kind}`}>
                      {c.succeeded}/{c.total} xong
                    </span>
                    {done && stageFailed === 0 ? " ✓" : ""}
                  </span>
                </div>
                <div
                  role="progressbar"
                  aria-label={stage.title}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={percent}
                  className="h-2.5 rounded-full bg-slate-800 overflow-hidden"
                >
                  <div
                    className={`h-full rounded-full transition-all duration-500 ${
                      stageFailed > 0 ? "bg-amber-500" : done ? "bg-emerald-500" : "bg-orange-500"
                    }`}
                    style={{ width: `${percent}%` }}
                  />
                </div>
                <p className="text-xs text-slate-500">
                  {stage.hint}
                  {c.running > 0 ? ` · đang chạy ${c.running}` : ""}
                  {c.queued > 0 ? ` · đang chờ ${c.queued}` : ""}
                </p>
              </div>
            );
          })}
        </div>
      )}

      {failedShown > 0 && (
        <p
          role="alert"
          className="text-sm text-amber-300 flex items-center gap-2 p-3 rounded-lg bg-amber-950/30 border border-amber-800/50"
        >
          <AlertTriangle className="w-4 h-4 shrink-0" aria-hidden />
          <span>
            Có {failedShown} clip xử lý lỗi.{" "}
            <Link href="/jobs" className="underline text-amber-200 hover:text-white">
              Xem nhật ký xử lý
            </Link>
          </span>
        </p>
      )}
    </section>
  );
}
