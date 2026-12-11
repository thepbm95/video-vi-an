import { Suspense } from "react";
import EditView from "@/features/editor/EditView";

// Màn Biên tập nhận id video qua `?timeline=` (xuất tĩnh không có đường dẫn động).
// The view reads the query with useSearchParams, which a static export only allows under <Suspense>.
export default function EditPage() {
  return (
    <Suspense fallback={<p className="p-8 text-center text-sm text-slate-400">Đang mở…</p>}>
      <EditView />
    </Suspense>
  );
}
