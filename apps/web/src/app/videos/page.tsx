import { Suspense } from "react";
import VideosView from "@/features/videos/VideosView";

// The view reads the query with useSearchParams, which a static export only allows under <Suspense>.
export default function VideosPage() {
  return (
    <Suspense fallback={<p className="p-8 text-center text-sm text-slate-400">Đang mở…</p>}>
      <VideosView />
    </Suspense>
  );
}
