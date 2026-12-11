import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AppShell from "./AppShell";

const pathname = vi.hoisted(() => ({ value: "/" }));
const flags = vi.hoisted(() => ({ createV3: false, editorBatchRevise: false }));
vi.mock("next/navigation", () => ({ usePathname: () => pathname.value }));
vi.mock("@/lib/featureFlags", () => ({ featureFlags: flags }));
vi.mock("@/features/auth/AuthContext", () => ({
  useAuth: () => ({ session: { authenticated: true, display_name: "Bếp Trưởng Vị An" }, logout: vi.fn() }),
  AuthGate: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

describe("AppShell: màn Tạo video v3 (/tao)", () => {
  beforeEach(() => {
    pathname.value = "/";
    flags.createV3 = false;
  });

  it.each(["/tao", "/tao/"])("%s: full-màn, không menu cũ, không chân trang", (path) => {
    pathname.value = path;
    const { container } = render(<AppShell><p>Nội dung</p></AppShell>);
    expect(screen.queryByRole("navigation", { name: "Menu chính" })).not.toBeInTheDocument();
    expect(screen.queryByRole("contentinfo")).not.toBeInTheDocument();
    expect(container.firstElementChild).toHaveClass("h-screen", "overflow-hidden");
    expect(container).toHaveTextContent("Nội dung");
  });

  it("cờ tắt: '/' vẫn là màn cũ có menu và chân trang", () => {
    render(<AppShell><p>Nội dung</p></AppShell>);
    expect(screen.getByRole("navigation", { name: "Menu chính" })).toBeInTheDocument();
    expect(screen.getByRole("contentinfo")).toBeInTheDocument();
  });

  it("cờ bật: '/' là màn v3 full-màn; các màn khác (/videos) không đổi", () => {
    flags.createV3 = true;
    const { container, unmount } = render(<AppShell><p>Nội dung</p></AppShell>);
    expect(screen.queryByRole("contentinfo")).not.toBeInTheDocument();
    expect(container.firstElementChild).toHaveClass("h-screen");
    unmount();
    pathname.value = "/videos";
    render(<AppShell><p>Nội dung</p></AppShell>);
    expect(screen.getByRole("contentinfo")).toBeInTheDocument();
  });

  it("đường dẫn chỉ bắt đầu bằng chữ tao (vd /taoxyz) vẫn là màn cũ", () => {
    pathname.value = "/taoxyz";
    render(<AppShell><p>Nội dung</p></AppShell>);
    expect(screen.getByRole("contentinfo")).toBeInTheDocument();
  });
});
