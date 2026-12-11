import Link from "next/link";
import { AlertTriangle, Home } from "lucide-react";

export default function NotFound() {
  return (
    <div className="text-center py-24 px-4 max-w-md mx-auto space-y-6">
      <div className="w-16 h-16 rounded-2xl bg-amber-500/10 border border-amber-500/30 flex items-center justify-center mx-auto text-amber-400">
        <AlertTriangle className="w-8 h-8" />
      </div>
      <div className="space-y-2">
        <h1 className="text-2xl font-bold text-white">404 - Không tìm thấy trang</h1>
        <p className="text-slate-400 text-sm">
          Đường dẫn bạn yêu cầu không tồn tại hoặc đã được di chuyển trong hệ thống Vị An Studio.
        </p>
      </div>
      <Link
        href="/"
        className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-orange-600 hover:bg-orange-500 text-white font-semibold text-sm transition-colors shadow-lg shadow-orange-600/20"
      >
        <Home className="w-4 h-4" />
        <span>Về trang Tạo video</span>
      </Link>
    </div>
  );
}
