import { Suspense } from "react";
import CreateVideoView from "@/features/create/CreateVideoView";
import CreateV3View from "@/features/create/v3/CreateV3View";
import { featureFlags } from "@/lib/featureFlags";

// The view reads the query with useSearchParams, which a static export only allows under <Suspense>.
// Màn cũ (4 bước) là mặc định; cờ NEXT_PUBLIC_CREATE_V3=1 đổi "/" sang màn Tạo video v3 (luôn có sẵn ở /tao).
export default function HomePage() {
  return (
    <Suspense fallback={<p className="p-8 text-center text-sm text-slate-400">Đang mở…</p>}>
      {featureFlags.createV3 ? <CreateV3View /> : <CreateVideoView />}
    </Suspense>
  );
}
