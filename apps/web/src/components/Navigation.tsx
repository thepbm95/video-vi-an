"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Clapperboard, Film, FolderOpen, Settings, Sparkles, LogOut, User } from "lucide-react";
import { useAuth } from "@/features/auth/AuthContext";

const NAV_ITEMS = [
  { href: "/", label: "Tạo video", icon: Clapperboard },
  { href: "/videos", label: "Video của tôi", icon: Film },
  { href: "/sources", label: "Kho clip", icon: FolderOpen },
  { href: "/settings", label: "Cài đặt", icon: Settings },
];

export default function Navigation() {
  const pathname = usePathname();
  const { session, logout } = useAuth();
  const isAuthenticated = Boolean(session?.authenticated);
  const activeHref = NAV_ITEMS.map((item) => item.href)
    .filter((href) => (href === "/" ? pathname === "/" : pathname === href || Boolean(pathname?.startsWith(`${href}/`))))
    .sort((a, b) => b.length - a.length)[0];

  return (
    <header className="sticky top-0 z-50 bg-slate-900/90 backdrop-blur-md border-b border-slate-800">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-y-2 min-h-16 py-2">
          <div className="flex items-center gap-3">
            <Link href="/" className="flex items-center gap-2.5 group">
              <div className="w-10 h-10 rounded-xl bg-gradient-to-tr from-amber-600 to-orange-500 flex items-center justify-center text-white shadow-lg shadow-orange-500/20 group-hover:scale-105 transition-transform">
                <Sparkles className="w-5 h-5" />
              </div>
              <div>
                <span className="text-lg font-bold tracking-tight text-white flex items-center gap-1.5">
                  Vị An <span className="text-xs px-2 py-0.5 rounded-full bg-orange-500/10 text-orange-400 font-medium border border-orange-500/20">Studio</span>
                </span>
                <span className="block text-xs text-slate-400 font-normal">Dựng video dọc AI từ clip nhà hàng</span>
              </div>
            </Link>
          </div>

          {isAuthenticated ? (
            <nav aria-label="Menu chính" className="order-last w-full sm:order-none sm:w-auto flex items-center space-x-1 overflow-x-auto py-2">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const isActive = item.href === activeHref;

                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={isActive ? "page" : undefined}
                    className={`flex items-center gap-2 px-3.5 py-2 rounded-lg text-sm font-medium transition-colors ${
                      isActive
                        ? "bg-orange-500/15 text-orange-400 border border-orange-500/30"
                        : "text-slate-300 hover:text-white hover:bg-slate-800/60"
                    }`}
                  >
                    <Icon className="w-4 h-4" />
                    <span>{item.label}</span>
                  </Link>
                );
              })}
            </nav>
          ) : (
            <div className="hidden sm:block text-xs text-slate-500 italic">
              Vui lòng đăng nhập để bắt đầu phiên làm việc
            </div>
          )}

          <div className="flex items-center gap-3">
            {isAuthenticated ? (
              <>
                <div className="hidden sm:flex items-center gap-2 px-2.5 py-1 rounded-lg bg-slate-800/60 border border-slate-700/60 text-xs text-slate-200">
                  <User className="w-3.5 h-3.5 text-orange-400" />
                  <span className="font-medium max-w-[150px] truncate">
                    {session?.display_name || "Nhân viên"}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => logout()}
                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg text-xs font-medium text-slate-300 hover:text-red-300 hover:bg-red-500/10 border border-slate-700 hover:border-red-500/30 transition-colors"
                >
                  <LogOut className="w-3.5 h-3.5" />
                  <span>Đăng xuất</span>
                </button>
              </>
            ) : (
              <span className="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium bg-slate-800 text-slate-400 border border-slate-700">
                <span className="w-1.5 h-1.5 rounded-full bg-amber-400 mr-1.5 animate-pulse"></span>
                Chưa đăng nhập
              </span>
            )}
          </div>
        </div>
      </div>
    </header>
  );
}
