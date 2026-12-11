import { Suspense } from "react";
import CreateV3View from "@/features/create/v3/CreateV3View";

// Màn Tạo video mới (v3). Xuất tĩnh nên trạng thái đi bằng query (`?job=`, `?concept=`), không có đường dẫn động.
// The view reads the query with useSearchParams, which a static export only allows under <Suspense>.
export default function TaoPage() {
  return (
    <Suspense fallback={<p className="p-8 text-center text-sm text-ed-muted">Đang mở…</p>}>
      <CreateV3View />
    </Suspense>
  );
}
