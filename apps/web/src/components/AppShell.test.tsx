import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AppShell from "./AppShell";

const pathname = vi.hoisted(() => ({ value: "/" }));
vi.mock("next/navigation", () => ({ usePathname: () => pathname.value }));
vi.mock("@/features/auth/AuthContext", () => ({
  useAuth: () => ({ session: { authenticated: true, display_name: "Bếp Trưởng Vị An" }, logout: vi.fn() }),
  AuthGate: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

describe("AppShell: khung chung của các màn", () => {
  beforeEach(() => {
    pathname.value = "/";
  });

  it.each(["/videos", "/sources/src-1", "/settings"])("màn cũ %s giữ nguyên menu, nội dung và chân trang", (path) => {
    pathname.value = path;
    render(<AppShell><p>Nội dung</p></AppShell>);
    expect(screen.getByRole("navigation", { name: "Menu chính" })).toBeInTheDocument();
    expect(screen.getByRole("main")).toHaveTextContent("Nội dung");
    expect(screen.getByRole("contentinfo")).toBeInTheDocument();
  });

  it("'/' khi cờ createV3 bật mặc định (từ U13) là màn Tạo video v3 full-màn; màn cũ ở '/' cần NEXT_PUBLIC_CREATE_V3=0 (AppShell.create.test)", () => {
    pathname.value = "/";
    const { container } = render(<AppShell><p>Nội dung</p></AppShell>);
    expect(screen.queryByRole("navigation", { name: "Menu chính" })).not.toBeInTheDocument();
    expect(container.firstElementChild).toHaveClass("h-screen", "overflow-hidden");
  });

  it.each(["/edit", "/edit/"])("màn biên tập %s: full-màn, không menu cũ, không chân trang", (path) => {
    pathname.value = path;
    const { container } = render(<AppShell><p>Nội dung</p></AppShell>);
    expect(screen.queryByRole("navigation", { name: "Menu chính" })).not.toBeInTheDocument();
    expect(screen.queryByRole("contentinfo")).not.toBeInTheDocument();
    expect(screen.queryByRole("main")).not.toBeInTheDocument();
    expect(container.firstElementChild).toHaveClass("h-screen", "overflow-hidden");
    expect(container).toHaveTextContent("Nội dung");
  });

  it("đường dẫn chỉ bắt đầu bằng chữ edit (vd /editor) vẫn là màn cũ", () => {
    pathname.value = "/editor";
    render(<AppShell><p>Nội dung</p></AppShell>);
    expect(screen.getByRole("contentinfo")).toBeInTheDocument();
  });
});
