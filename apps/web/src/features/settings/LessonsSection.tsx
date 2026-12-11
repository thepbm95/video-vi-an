"use client";

import React, { useCallback, useEffect, useState } from "react";
import { BookOpen } from "lucide-react";
import { getFeedback, getMediaUrl, retireFeedback, type FeedbackOut } from "@/lib/api";
import { FEEDBACK_KIND_LABELS, friendlyError, lessonSceneLine, type FriendlyMessage } from "@/lib/labels";
import { formatStamp } from "@/features/create/ideaCards";
import Notice from "@/features/create/Notice";

export const LESSONS_PAGE = 50;

// Only an answer from the server (it carries a status) may speak for itself; a dropped connection
// ("Failed to fetch", "network") must never reach staff as raw text.
function lessonError(err: unknown, fallback: string): FriendlyMessage {
  const fromServer = typeof err === "object" && err !== null && typeof (err as { status?: unknown }).status === "number";
  return fromServer ? friendlyError(err, fallback) : { text: fallback, menuLink: false };
}

export default function LessonsSection() {
  const [items, setItems] = useState<FeedbackOut[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<FriendlyMessage | null>(null);
  // Offset of the page that failed to load (null when the last load worked): drives "Thử lại".
  const [failedOffset, setFailedOffset] = useState<number | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async (offset: number) => {
    try {
      const page = await getFeedback(offset ? { limit: LESSONS_PAGE, offset } : { limit: LESSONS_PAGE });
      setItems((prev) => (offset ? [...prev, ...(page?.items ?? [])] : page?.items ?? []));
      setTotal(page?.total ?? 0);
      setError(null);
      setFailedOffset(null);
    } catch (err) {
      setError(lessonError(err, "Chưa tải được danh sách bài học."));
      setFailedOffset(offset);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(0);
  }, [load]);

  const retire = async (id: string) => {
    setBusyId(id);
    try {
      await retireFeedback(id);
      setItems((prev) => prev.filter((item) => item.id !== id));
      setTotal((n) => Math.max(0, n - 1));
      setConfirming(null);
      setError(null);
    } catch (err) {
      setError(lessonError(err, "Chưa bỏ được bài học. Thử lại."));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section id="lessons" aria-label="Bài học đã ghi" className="p-6 rounded-2xl border border-slate-800 space-y-4">
      <h2 className="text-base font-bold text-white flex items-center gap-2">
        <BookOpen className="w-5 h-5 text-orange-400" aria-hidden />
        <span>Bài học đã ghi</span>
      </h2>
      <p className="text-xs text-slate-400">
        Mỗi lần bấm “Báo sai” ở bước Xem kịch bản hoặc Dựng &amp; tải, hệ thống ghi một bài học để lần sau tìm cảnh và viết kịch bản đúng hơn. Bỏ một bài học thì hệ thống quên nó.
      </p>
      {error && <Notice message={error} />}
      {failedOffset !== null && (
        <button type="button" onClick={() => void load(failedOffset)} className="px-3.5 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold">
          Thử lại
        </button>
      )}
      {loading ? (
        <p className="text-sm text-slate-400">Đang tải…</p>
      ) : items.length === 0 && !error ? (
        <p className="text-sm text-slate-400">Chưa có bài học nào.</p>
      ) : (
        <ul className="space-y-3">
          {items.map((item) => {
            const lines = Array.from(new Set(item.scenes.map(lessonSceneLine).filter((line): line is string => Boolean(line))));
            const thumbs = item.scenes.map((s) => s.keyframe_url).filter((url): url is string => Boolean(url)).slice(0, 6);
            return (
              <li key={item.id} className="p-4 rounded-xl bg-slate-900 border border-slate-800 space-y-2">
                <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
                  <span>{formatStamp(item.created_at)}</span>
                  <span>·</span>
                  <span>{item.created_by}</span>
                  <span>·</span>
                  <span className="font-semibold text-orange-300">{FEEDBACK_KIND_LABELS[item.kind]}</span>
                </div>
                <p className="text-sm text-white">{item.reason}</p>
                <p className="text-xs text-slate-400">{item.script_title ? `Kịch bản: ${item.script_title}` : "Kịch bản đã xoá"}</p>
                {item.scenes.length > 0 && <p className="text-xs text-slate-400">{`Cảnh liên quan: ${new Set(item.scenes.map((s) => s.scene_id)).size}`}</p>}
                {lines.map((line) => (
                  <p key={line} className="text-xs text-slate-200">
                    {line}
                  </p>
                ))}
                {thumbs.length > 0 && (
                  <div className="flex gap-2">
                    {thumbs.map((url) => (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img key={url} src={getMediaUrl(url)} alt="" className="w-10 h-16 rounded object-cover" />
                    ))}
                  </div>
                )}
                {confirming === item.id ? (
                  <div className="space-y-2">
                    <p className="text-xs text-amber-300">Bỏ bài học này? Hệ thống sẽ quên nó: nhãn cảnh trở lại như trước.</p>
                    <div className="flex gap-2">
                      <button type="button" disabled={busyId === item.id} onClick={() => void retire(item.id)} className="px-3 py-1.5 rounded-xl bg-red-700 text-white text-xs font-semibold disabled:bg-slate-800">
                        Bỏ bài học
                      </button>
                      <button type="button" onClick={() => setConfirming(null)} className="px-3 py-1.5 rounded-xl bg-slate-800 text-white text-xs font-semibold">
                        Không
                      </button>
                    </div>
                  </div>
                ) : (
                  <button type="button" onClick={() => setConfirming(item.id)} className="text-xs font-semibold text-orange-300 underline">
                    Bỏ bài học này
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {items.length < total && failedOffset === null && (
        <button type="button" onClick={() => void load(items.length)} className="px-3.5 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold">
          Xem thêm
        </button>
      )}
    </section>
  );
}
