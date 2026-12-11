import { Suspense } from "react";
import SourcesWorkspaceView from "@/features/sources/SourcesWorkspaceView";

// The view reads the query with useSearchParams, which a static export only allows under <Suspense>.
export default function SourcesPage() {
  return (
    <Suspense fallback={<p className="p-8 text-center text-sm text-slate-400">Đang mở…</p>}>
      <SourcesWorkspaceView />
    </Suspense>
  );
}
