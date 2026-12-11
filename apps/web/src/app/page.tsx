import { Suspense } from "react";
import CreateVideoView from "@/features/create/CreateVideoView";

// The view reads the query with useSearchParams, which a static export only allows under <Suspense>.
export default function HomePage() {
  return (
    <Suspense fallback={<p className="p-8 text-center text-sm text-slate-400">Đang mở…</p>}>
      <CreateVideoView />
    </Suspense>
  );
}
