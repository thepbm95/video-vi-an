"use client";

import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import Navigation from "@/components/Navigation";
import { AuthGate } from "@/features/auth/AuthContext";
import { featureFlags } from "@/lib/featureFlags";

/** Màn Biên tập (/edit) tự lo thanh trên và chiếm trọn màn hình: không menu cũ, không chân trang. */
export function isEditorPath(pathname: string | null): boolean {
  return pathname === "/edit" || Boolean(pathname?.startsWith("/edit/"));
}

/** Màn Tạo video v3 (/tao, hoặc "/" khi bật cờ createV3) cũng tự lo thanh trên và chiếm trọn màn hình. */
export function isCreatePath(pathname: string | null): boolean {
  return pathname === "/tao" || Boolean(pathname?.startsWith("/tao/")) || (featureFlags.createV3 && pathname === "/");
}

export default function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();

  if (isEditorPath(pathname) || isCreatePath(pathname)) {
    return (
      <div className="h-screen overflow-hidden bg-ed-bg">
        <AuthGate>{children}</AuthGate>
      </div>
    );
  }

  return (
    <>
      <Navigation />
      <main className="flex-1 max-w-[1100px] w-full mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <AuthGate>{children}</AuthGate>
      </main>
      <footer className="border-t border-ed-line bg-slate-950/80 py-6 text-center text-xs text-slate-500">
        <p>Vị An AI Video Studio &bull; Máy chủ xử lý video cục bộ an toàn dữ liệu &bull; Phiên bản nội bộ</p>
      </footer>
    </>
  );
}
