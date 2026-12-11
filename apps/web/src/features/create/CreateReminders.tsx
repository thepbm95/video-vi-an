"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { getJobCountsByKind, getReviews, getTimelines, type JobKind } from "@/lib/api";
import { videoTab } from "@/features/videos/videoTabs";

const SOURCE_KINDS: JobKind[] = ["source_import", "source_analyze", "source_index"];

export default function CreateReminders() {
  const [awaiting, setAwaiting] = useState(0);
  const [processing, setProcessing] = useState(0);
  const [unrendered, setUnrendered] = useState(0);

  useEffect(() => {
    let cancelled = false;
    getReviews({ status: "awaiting_human_review", limit: 1 })
      .then((page) => {
        if (!cancelled) setAwaiting(page.total ?? 0);
      })
      .catch(() => undefined);
    // Scripts with no video yet (the list has no status filter; same 200 newest as Video của tôi).
    getTimelines({ limit: 200 })
      .then((page) => {
        if (!cancelled) setUnrendered((page.items ?? []).filter((t) => videoTab(t.render_status) === "kich-ban").length);
      })
      .catch(() => undefined);
    getJobCountsByKind(SOURCE_KINDS)
      .then((byKind) => {
        if (!cancelled) setProcessing(Object.values(byKind).reduce((sum, c) => sum + c.queued + c.running, 0));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  if (!awaiting && !processing && !unrendered) return null;
  return (
    <div className="flex flex-wrap gap-2 text-sm">
      {awaiting > 0 && (
        <Link href="/videos?tab=cho-duyet" className="px-3 py-1.5 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-200">
          {`Có ${awaiting} video chờ duyệt`}
        </Link>
      )}
      {unrendered > 0 && (
        <Link href="/videos?tab=kich-ban" className="px-3 py-1.5 rounded-full bg-orange-500/10 border border-orange-500/30 text-orange-200">
          {`Bạn có ${unrendered} kịch bản chưa dựng — xem ở Video của tôi`}
        </Link>
      )}
      {processing > 0 && (
        <Link href="/sources" className="px-3 py-1.5 rounded-full bg-slate-800 border border-slate-700 text-slate-200">
          {`${processing} clip đang xử lý`}
        </Link>
      )}
    </div>
  );
}
