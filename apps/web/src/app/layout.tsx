import type { Metadata } from "next";
import Navigation from "@/components/Navigation";
import { AuthProvider, AuthGate } from "@/features/auth/AuthContext";
import "./globals.css";

export const metadata: Metadata = {
  title: "Vị An AI Video Studio - Dựng video nhà hàng",
  description: "Hệ thống AI tự động hóa dựng video dọc từ nguồn clip nhà hàng Vị An",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="vi" className="dark">
      <body className="bg-slate-950 text-slate-100 min-h-screen flex flex-col antialiased selection:bg-orange-500/30 selection:text-orange-200">
        <AuthProvider>
          <Navigation />
          <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-8">
            <AuthGate>{children}</AuthGate>
          </main>
          <footer className="border-t border-slate-900 bg-slate-950/80 py-6 text-center text-xs text-slate-500">
            <p>Vị An AI Video Studio &bull; Máy chủ xử lý video cục bộ an toàn dữ liệu &bull; Phiên bản nội bộ</p>
          </footer>
        </AuthProvider>
      </body>
    </html>
  );
}
