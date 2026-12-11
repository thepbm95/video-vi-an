"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  archiveTimeline,
  deleteTimeline,
  getConcepts,
  getTimelines,
  unarchiveTimeline,
  type JobOut,
  type TimelinePage,
  type TimelineSummary,
} from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import { useUrlQuery } from "@/lib/useUrlQuery";
import { formatLabel, friendlyError, friendlyText, videoStatus, videoStatusLabel } from "@/lib/labels";
import { formatStamp } from "@/features/create/ideaCards";
import { createHref, scriptJobHref } from "@/features/create/createUrl";
import { editorHref } from "@/features/editor/editorViews";
import { featureFlags } from "@/lib/featureFlags";
import Notice from "@/features/create/Notice";
import StepIdeas from "@/features/create/StepIdeas";
import { defaultVideoTab, parseVideoTab, videoOpenHref, VIDEO_TABS, videoTab, type VideoTab } from "./videoTabs";

const LIST_POLL_MS = 10000;
const nothingRendering = (page: TimelinePage) =>
  !(page.items ?? []).some((t) => videoStatus(t.render_status) === "rendering");

/** The library and the kho, loaded together so one poll (and one reload after an action) covers both. */
interface Library {
  active: TimelinePage;
  kho: TimelinePage;
}
const fetchLibrary = (): Promise<Library> =>
  Promise.all([getTimelines({ limit: 200 }), getTimelines({ limit: 200, archived: true })]).then(([active, kho]) => ({
    active,
    kho,
  }));

// Server messages are shown as they are (friendlyText), not through the code table: that table words
// script_rendering for deleting, and the same code means something else when archiving.
const messageOf = (err: unknown, fallback: string) => friendlyText(err instanceof Error ? err.message : null, fallback).text;

const ROW_BUTTON = "px-4 py-2 rounded-xl bg-slate-800 border border-slate-700 text-sm font-semibold disabled:text-slate-500";

export default function VideosView() {
  const { params, setQuery } = useUrlQuery();
  const router = useRouter();
  const urlTab = parseVideoTab(params.get("tab"));
  const poll = usePoll<Library>("videos", fetchLibrary, (library) => nothingRendering(library.active), LIST_POLL_MS);
  const items = poll.data?.active.items;
  const kho = poll.data?.kho;

  // Only the number of ideas is needed here; the list itself is loaded by the Ý tưởng tab. No number on error.
  const [ideaCount, setIdeaCount] = useState<number | null>(null);
  useEffect(() => {
    let cancelled = false;
    getConcepts()
      .then((list) => {
        if (!cancelled) setIdeaCount((list ?? []).length);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const countOf = (key: VideoTab): number | null => {
    if (key === "kho") return kho ? kho.total : null;
    return items ? items.filter((t) => videoTab(t.render_status) === key).length : null;
  };

  // Without ?tab the page opens on the first tab that has something to do; chosen once, so a refresh of
  // the list never moves the person to another tab.
  const defaultRef = useRef<VideoTab | null>(null);
  if (items && defaultRef.current === null) {
    defaultRef.current = defaultVideoTab({ "kich-ban": countOf("kich-ban") ?? 0, "cho-duyet": countOf("cho-duyet") ?? 0, "can-sua": countOf("can-sua") ?? 0 });
  }
  const tab: VideoTab | null = urlTab ?? defaultRef.current ?? (poll.error ? "y-tuong" : null);
  const current = VIDEO_TABS.find((t) => t.key === tab) ?? null;
  const shown: TimelineSummary[] =
    tab === "kho"
      ? (kho?.items ?? [])
      : tab && tab !== "y-tuong"
        ? (items ?? []).filter((t) => videoTab(t.render_status) === tab)
        : [];

  // Row actions: a row is locked while its action runs; a refusal is shown on that row.
  const [busyIds, setBusyIds] = useState<string[]>([]);
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({});
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [archiveAllOpen, setArchiveAllOpen] = useState(false);
  const [archivingAll, setArchivingAll] = useState(false);
  const keepButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (deleteId) keepButton.current?.focus();
  }, [deleteId]);

  const busy = (id: string) => busyIds.includes(id);
  const setBusy = (id: string, on: boolean) =>
    setBusyIds((prev) => (on ? [...prev, id] : prev.filter((x) => x !== id)));
  const setRowError = (id: string, message: string | null) =>
    setRowErrors((prev) => {
      const next = { ...prev };
      if (message) next[id] = message;
      else delete next[id];
      return next;
    });

  /** Returns true when the action went through. */
  const runOnRow = async (id: string, action: () => Promise<unknown>, errorText: (err: unknown) => string) => {
    setBusy(id, true);
    setRowError(id, null);
    try {
      await action();
      return true;
    } catch (err) {
      setRowError(id, errorText(err));
      return false;
    } finally {
      setBusy(id, false);
    }
  };

  const archiveRow = async (id: string) => {
    if (await runOnRow(id, () => archiveTimeline(id), (err) => messageOf(err, "Không cất vào kho được. Thử lại sau."))) {
      poll.restart();
    }
  };

  // One archive per shown script, in order; a refused one keeps its message and does not stop the rest.
  const archiveShown = async () => {
    setArchiveAllOpen(false);
    setArchivingAll(true);
    let anyDone = false;
    try {
      for (const t of shown) {
        const done = await runOnRow(t.id, () => archiveTimeline(t.id), (err) => messageOf(err, "Không cất vào kho được. Thử lại sau."));
        anyDone = anyDone || done;
      }
    } finally {
      setArchivingAll(false);
      if (anyDone) poll.restart();
    }
  };

  const restoreRow = async (id: string) => {
    if (await runOnRow(id, () => unarchiveTimeline(id), (err) => messageOf(err, "Không lấy lại được kịch bản."))) {
      poll.restart();
    }
  };

  const deleteRow = async (id: string) => {
    setDeleteId(null);
    if (await runOnRow(id, () => deleteTimeline(id), (err) => friendlyError(err, "Không xoá được kịch bản.").text)) {
      poll.restart();
    }
  };

  const openScript = useCallback(
    (timelineId: string) => router.push(featureFlags.editorV3 ? editorHref(timelineId) : createHref({ timeline: timelineId, step: "script" })),
    [router]
  );
  // After "Viết kịch bản" the person watches that job in Tạo video; the idea is saved either way.
  const scriptQueued = useCallback(
    (conceptId: string, job: JobOut) => router.push(scriptJobHref(conceptId, job.id, featureFlags.createV3)),
    [router]
  );

  const tabLabel = (key: VideoTab, label: string) => {
    const count = key === "y-tuong" ? ideaCount : countOf(key);
    return count === null ? label : `${label} (${count})`;
  };

  return (
    <div className="max-w-4xl mx-auto space-y-5">
      <h1 className="text-2xl font-black text-white tracking-tight">Video của tôi</h1>
      <div role="tablist" aria-label="Nhóm video" className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-7 gap-2">
        {VIDEO_TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={t.key === tab}
            onClick={() => {
              setQuery({ tab: t.key }, "replace");
              setDeleteId(null);
              setArchiveAllOpen(false);
            }}
            className={`px-3 py-2 rounded-xl text-sm font-semibold border ${
              t.key === tab ? "bg-orange-600 border-orange-500 text-white" : "bg-slate-800 border-slate-700 text-slate-200"
            }`}
          >
            {tabLabel(t.key, t.label)}
          </button>
        ))}
      </div>

      {Boolean(poll.error) && (
        <div className="space-y-2">
          <Notice message={friendlyError(poll.error, "Không tải được danh sách video.")} />
          <button type="button" onClick={poll.restart} className="px-3.5 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold">
            Thử lại
          </button>
        </div>
      )}
      {!poll.data && !poll.error && <p className="text-sm text-slate-400">Đang tải video…</p>}

      {tab === "y-tuong" && (
        <StepIdeas variant="library" jobId={null} conceptId={null} onScriptQueued={scriptQueued} onOpenScript={openScript} />
      )}

      {tab === "kich-ban" && shown.length > 0 && (
        <div className="space-y-2">
          {archiveAllOpen ? (
            <div className="space-y-2 p-3 rounded-xl bg-slate-900 border border-slate-700">
              <p className="text-sm text-slate-200">{`Cất ${shown.length} kịch bản chưa dựng vào kho? Lấy lại được ở tab Kho.`}</p>
              <div className="flex flex-wrap gap-2">
                <button type="button" onClick={() => void archiveShown()} className="px-4 py-2 rounded-xl bg-orange-600 text-white text-sm font-bold">
                  Cất hết
                </button>
                <button type="button" onClick={() => setArchiveAllOpen(false)} className="px-4 py-2 rounded-xl bg-slate-800 text-white text-sm font-semibold">
                  Không cất
                </button>
              </div>
            </div>
          ) : (
            <div className="flex justify-end">
              <button
                type="button"
                disabled={archivingAll}
                onClick={() => setArchiveAllOpen(true)}
                className="px-3.5 py-2 rounded-xl bg-slate-800 text-white text-sm font-semibold disabled:text-slate-500"
              >
                Cất hết vào kho
              </button>
            </div>
          )}
        </div>
      )}

      {poll.data && current && tab !== "y-tuong" && shown.length === 0 && <p className="text-sm text-slate-300">{current.empty}</p>}

      <ul className="space-y-3">
        {shown.map((t) => {
          const title = t.title || t.hook || "Kịch bản chưa đặt tên";
          const script = tab === "kich-ban" || tab === "kho";
          const locked = busy(t.id);
          const error = rowErrors[t.id];
          return (
            <li key={t.id} data-testid="video-item" className="p-4 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                <div className="flex-1 space-y-1">
                  <h2 className="text-base font-bold text-white">{title}</h2>
                  {t.hook && t.hook !== title && <p className="text-xs text-slate-400">{`Chữ mở đầu: ${t.hook}`}</p>}
                  {formatLabel(t.format) && <p className="text-xs text-slate-400">{`Kiểu: ${formatLabel(t.format)}`}</p>}
                  <p className="text-xs text-slate-500">{`${script ? "Viết lúc " : ""}${formatStamp(t.created_at)}`}</p>
                </div>
                <span className="self-start sm:self-auto px-2.5 py-0.5 rounded-full text-xs font-bold bg-slate-800 text-slate-200 border border-slate-700">
                  {videoStatusLabel(t.render_status)}
                </span>
                <Link
                  href={videoOpenHref(tab ?? "kich-ban", t.id, featureFlags.editorV3)}
                  aria-label={`${script ? "Mở kịch bản" : "Mở video"}: ${title}`}
                  className="w-full sm:w-auto text-center px-4 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 text-white text-sm font-bold"
                >
                  Mở
                </Link>
                {tab === "kich-ban" && (
                  <>
                    <button type="button" disabled={locked} onClick={() => void archiveRow(t.id)} aria-label={`Cất vào kho: ${title}`} className={`${ROW_BUTTON} text-white`}>
                      Cất vào kho
                    </button>
                    <button type="button" disabled={locked} onClick={() => setDeleteId(t.id)} aria-label={`Xoá: ${title}`} className={`${ROW_BUTTON} text-red-300`}>
                      Xoá
                    </button>
                  </>
                )}
                {tab === "kho" && (
                  <>
                    <button type="button" disabled={locked} onClick={() => void restoreRow(t.id)} aria-label={`Lấy lại: ${title}`} className={`${ROW_BUTTON} text-white`}>
                      Lấy lại
                    </button>
                    <button type="button" disabled={locked} onClick={() => setDeleteId(t.id)} aria-label={`Xoá: ${title}`} className={`${ROW_BUTTON} text-red-300`}>
                      Xoá
                    </button>
                  </>
                )}
              </div>
              {error && (
                <p role="alert" className="text-sm text-red-300">
                  {error}
                </p>
              )}
              {deleteId === t.id && (
                <div className="space-y-2 p-3 rounded-xl bg-red-500/10 border border-red-500/30">
                  <p className="text-sm text-red-200">Xoá hẳn kịch bản này? Không lấy lại được.</p>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => void deleteRow(t.id)}
                      disabled={locked}
                      className="px-4 py-2 rounded-xl bg-red-600 text-white text-sm font-bold disabled:bg-slate-800 disabled:text-slate-500"
                    >
                      Xoá kịch bản
                    </button>
                    <button
                      ref={keepButton}
                      type="button"
                      onClick={() => setDeleteId(null)}
                      className="px-4 py-2 rounded-xl bg-slate-800 text-white text-sm font-semibold"
                    >
                      Không xoá
                    </button>
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
