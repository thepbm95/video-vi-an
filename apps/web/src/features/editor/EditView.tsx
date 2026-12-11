"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { getReviewDetail, getTimelineDetail, type TimelineDetail } from "@/lib/api";
import { friendlyError, videoStatus, videoStatusLabel } from "@/lib/labels";
import { useUrlQuery } from "@/lib/useUrlQuery";
import EditWorkspace from "./EditWorkspace";
import type { StatusTone } from "./EditorFrame";
import { NO_REVIEW, reviewInfoOf, type ReviewInfo } from "./ai/aiModel";
import { parseEditorView } from "./editorViews";
import type { TransitionRules } from "./editorModel";
import { getFormatTransitions } from "./transition/transitionApi";
import { rulesFromFormat } from "./transition/transitionRules";
import {
  BACK_TO_CREATE_LABEL,
  LOADING_VIDEO_TEXT,
  LOAD_FAILED_TEXT,
  NO_VIDEO_HINT,
  NO_VIDEO_TEXT,
  UNTITLED_VIDEO,
} from "./editorText";

type Ready = { kind: "ready"; detail: TimelineDetail; rules: TransitionRules | null; review: ReviewInfo };
type LoadState = { kind: "loading" } | Ready | { kind: "error"; message: string };

/**
 * Mọi thứ màn Biên tập cần từ máy chủ: kịch bản, luật chuyển cảnh của kiểu video (`GET /formats/{id}/transitions`) và kết quả
 * AI kiểm của bản dựng gần nhất (`GET /reviews/{render_id}`). Hai phần sau là phụ: không đọc được thì để trống (không đếm
 * chuyển cảnh mạnh, chưa có điểm AI báo) chứ không chặn việc sửa.
 */
export async function loadEditorData(timelineId: string): Promise<Omit<Ready, "kind">> {
  const detail = await getTimelineDetail(timelineId);
  const [rules, review] = await Promise.allSettled([
    detail.format ? getFormatTransitions(detail.format) : Promise.resolve(null),
    detail.render_id ? getReviewDetail(detail.render_id) : Promise.resolve(null),
  ]);
  return {
    detail,
    rules: rules.status === "fulfilled" && rules.value ? rulesFromFormat(rules.value) : null,
    review: review.status === "fulfilled" ? reviewInfoOf(review.value) : NO_REVIEW,
  };
}

function Message({ children, tone = "neutral" }: { children: React.ReactNode; tone?: "neutral" | "error" }) {
  return (
    <div className="flex h-screen flex-col items-center justify-center gap-4 overflow-hidden bg-ed-bg px-6 text-center font-ed text-sm text-ed-text">
      <div role={tone === "error" ? "alert" : undefined} className="max-w-md space-y-1.5">
        {children}
      </div>
      <Link
        href="/"
        className="inline-flex min-h-9 items-center rounded-[10px] border border-ed-line2 bg-ed-sub px-3.5 text-[13px] font-medium text-ed-text no-underline hover:brightness-125 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent"
      >
        {BACK_TO_CREATE_LABEL}
      </Link>
    </div>
  );
}

/** Màn Biên tập (`/edit?timeline=<id>`, tuỳ chọn `&tab=` mở thẳng một màn con). Dữ liệu đều từ máy chủ thật. */
export default function EditView() {
  const { params } = useUrlQuery();
  const timelineId = params.get("timeline")?.trim() || null;
  const initialView = parseEditorView(params.get("tab")) ?? undefined;
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    if (!timelineId) return;
    let cancelled = false;
    setState({ kind: "loading" });
    loadEditorData(timelineId).then(
      (data) => {
        if (!cancelled) setState({ kind: "ready", ...data });
      },
      (err: unknown) => {
        if (!cancelled) setState({ kind: "error", message: friendlyError(err, LOAD_FAILED_TEXT).text });
      }
    );
    return () => {
      cancelled = true;
    };
  }, [timelineId]);

  if (!timelineId) {
    return (
      <Message>
        <p className="m-0 text-base font-semibold">{NO_VIDEO_TEXT}</p>
        <p className="m-0 text-xs text-ed-muted">{NO_VIDEO_HINT}</p>
      </Message>
    );
  }
  if (state.kind === "loading") return <Message>{LOADING_VIDEO_TEXT}</Message>;
  if (state.kind === "error") return <Message tone="error">{state.message}</Message>;

  const { detail, rules, review } = state;
  const status = videoStatus(detail.render_status);
  const tone: StatusTone = status === "approved" ? "done" : status ? "waiting" : "neutral";

  return (
    <EditWorkspace
      key={`${detail.id}:${initialView ?? ""}`}
      detail={detail}
      title={detail.title?.trim() || detail.hook?.trim() || UNTITLED_VIDEO}
      statusLabel={videoStatusLabel(detail.render_status)}
      statusTone={tone}
      rules={rules}
      review={review}
      initialView={initialView}
      locked={status === "approved"}
      currentVideoUrl={review.videoUrl}
    />
  );
}
