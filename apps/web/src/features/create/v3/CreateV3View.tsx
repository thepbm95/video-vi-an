"use client";

import React, { useCallback, useEffect } from "react";
import { useRouter } from "next/navigation";
import { editorHref } from "@/features/editor/editorViews";
import { useUrlQuery } from "@/lib/useUrlQuery";
import StoryboardView from "../storyboard/StoryboardView";
import CreateHeader from "./CreateHeader";
import CreatePanel from "./CreatePanel";
import IdeaList, { type LiveCoverage } from "./IdeaList";
import JobWatchPanel from "./JobWatchPanel";
import {
  EMPTY_DETAIL_TEXT,
  EMPTY_DETAIL_TITLE,
  IDEA_REVISED_BOARD_TEXT,
  IDEA_REVISED_MISSING_TEXT,
  IDEA_REVISED_TEXT,
  JOB_NO_IDEA_TEXT,
  WRITE_NO_SCRIPT_TEXT,
  WRITE_STOPPED_BY_COVERAGE_TEXT,
} from "./createText";
import type { JobOutcome, WatchMode } from "./jobResult";
import { useCreateForm, type CreateMode } from "./useCreateForm";
import { useIdeas } from "./useIdeas";
import type { JobOut } from "@/lib/api";

export interface CreateV3ViewProps {
  /** Mở màn Biên tập của một kịch bản. Mặc định đổi đường dẫn tới `/edit?timeline=` (thay mục lịch sử hiện tại). */
  openEditor?: (timelineId: string) => void;
}

/**
 * Màn Tạo video v3 (`/tao`): cột trái là ô tạo video và danh sách ý tưởng, cột phải là việc đang chờ
 * hoặc ý tưởng đã chọn. Trạng thái nằm trên đường dẫn: `?job=` việc đang theo dõi, `&mode=write|ideas`,
 * `&concept=` ý tưởng đang mở.
 */
export default function CreateV3View({ openEditor }: CreateV3ViewProps) {
  const router = useRouter();
  const { params, setQuery } = useUrlQuery();
  const jobId = params.get("job")?.trim() || null;
  const conceptId = params.get("concept")?.trim() || null;
  const rawMode = params.get("mode");
  const mode: WatchMode = rawMode === "write" || rawMode === "revise" || rawMode === "reviseIdea" || rawMode === "board" ? rawMode : "ideas";
  // Đường dẫn cũ `/?timeline=<id>` (Video của tôi, thư bấm sẵn) vào thẳng màn Biên tập (U13); `step=render` mở tab Dựng & duyệt.
  const timelineLink = params.get("timeline")?.trim() || null;
  const linkStep = params.get("step");
  const [notice, setNotice] = React.useState<string | null>(null);
  const ideas = useIdeas();
  // Kiểm kho đang hiện ở bảng phải: thẻ trái đọc cùng số; khi số đổi so với danh sách thì tải lại danh sách.
  const [liveCoverage, setLiveCoverage] = React.useState<Record<string, LiveCoverage | undefined>>({});
  const ideaItemsRef = React.useRef(ideas.items);
  ideaItemsRef.current = ideas.items;
  const reloadIdeasRef = React.useRef(ideas.reload);
  reloadIdeasRef.current = ideas.reload;
  const onCoverage = useCallback((id: string, ok: boolean, missing: number) => {
    setLiveCoverage((prev) => (prev[id]?.ok === ok && prev[id]?.missing === missing ? prev : { ...prev, [id]: { ok, missing } }));
    const stored = ideaItemsRef.current.find((item) => item.concept.id === id)?.concept;
    if (stored && (stored.coverage_ok !== ok || (!ok && (stored.coverage_missing ?? 0) !== missing))) void reloadIdeasRef.current();
  }, []);

  const go = useCallback(
    (next: { job?: string | null; mode?: WatchMode | null; concept?: string | null }, how?: "push" | "replace") =>
      setQuery({ job: next.job, mode: next.job ? next.mode : null, concept: next.concept }, how),
    [setQuery]
  );

  const form = useCreateForm(
    useCallback(
      (job: JobOut, m: CreateMode) => {
        setNotice(null);
        go({ job: job.id, mode: m, concept: null });
      },
      [go]
    )
  );

  const open = useCallback(
    (timelineId: string) => {
      if (openEditor) openEditor(timelineId);
      else router.replace(`/edit?timeline=${encodeURIComponent(timelineId)}`);
    },
    [openEditor, router]
  );

  useEffect(() => {
    if (timelineLink) router.replace(editorHref(timelineLink, linkStep === "render" ? "dung" : null));
  }, [timelineLink, linkStep, router]);

  // Called from an effect of the waiting panel: the address is changed after that effect, not inside it.
  const succeeded = useCallback(
    (job: JobOut, outcome: JobOutcome) => {
      void ideas.reload();
      if (outcome.timelineId) {
        open(outcome.timelineId);
        return;
      }
      // A revision or a late storyboard keeps the idea that was open.
      const target = outcome.conceptId ?? conceptId;
      const stopped = job.result?.["coverage_ok"] === false;
      const revisedIdea = mode === "reviseIdea" ? (stopped ? IDEA_REVISED_MISSING_TEXT : job.result?.["storyboard_created"] === true ? IDEA_REVISED_BOARD_TEXT : IDEA_REVISED_TEXT) : null;
      setNotice(target ? (revisedIdea ?? (stopped ? WRITE_STOPPED_BY_COVERAGE_TEXT : mode === "write" ? WRITE_NO_SCRIPT_TEXT : null)) : JOB_NO_IDEA_TEXT);
      queueMicrotask(() => go({ concept: target }, "replace"));
    },
    [ideas, open, mode, conceptId, go]
  );

  const selected = conceptId ? ideas.items.find((item) => item.concept.id === conceptId) : undefined;
  const guideStep = jobId && mode === "write" ? 3 : conceptId ? 2 : 1;

  if (timelineLink) {
    return <p className="p-8 text-center text-sm text-ed-muted">Đang mở video…</p>;
  }

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-ed-bg font-ed [color-scheme:dark] text-sm leading-normal text-ed-text">
      <CreateHeader guideStep={guideStep} />
      <main className="grid min-h-0 flex-1 grid-cols-[440px_minmax(0,1fr)] grid-rows-[100%] gap-3.5 px-4 py-3">
        <aside className="flex h-full min-h-0 flex-col gap-3 overflow-auto pr-1">
          <CreatePanel form={form} />
          <IdeaList
            items={ideas.items}
            loading={ideas.loading}
            selectedId={conceptId}
            onPick={(id) => {
              setNotice(null);
              go({ concept: id });
            }}
            onMore={() => void form.submit("ideas")}
            moreDisabled={!form.canSend}
            liveCoverage={liveCoverage}
            busyIds={jobId && (mode === "revise" || mode === "reviseIdea" || mode === "board") && conceptId ? [conceptId] : []}
            error={ideas.error ? ideas.error.text : null}
          />
        </aside>
        <section className="flex h-full min-h-0 flex-col overflow-hidden rounded-[14px] border border-ed-line bg-ed-panel">
          {notice ? (
            <p role="status" className="m-0 border-b border-ed-line bg-ed-accent/[0.08] px-4 py-2 text-xs text-ed-accent">
              {notice}
            </p>
          ) : null}
          {jobId ? (
            <JobWatchPanel
              key={jobId}
              jobId={jobId}
              mode={mode}
              onSucceeded={succeeded}
              onRetried={(job) => go({ job: job.id, mode, concept: conceptId })}
              onStop={() => go({ concept: conceptId }, "replace")}
            />
          ) : selected ? (
            <StoryboardView
              key={selected.concept.id}
              conceptId={selected.concept.id}
              concept={selected.concept}
              timelineId={selected.timeline?.id ?? null}
              onCoverage={onCoverage}
              onJob={(job, m) => {
                setNotice(null);
                go({ job: job.id, mode: m, concept: selected.concept.id });
              }}
            />
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
              <div className="text-lg font-semibold">{EMPTY_DETAIL_TITLE}</div>
              <p className="m-0 max-w-[420px] text-[13px] text-ed-muted">{EMPTY_DETAIL_TEXT}</p>
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
