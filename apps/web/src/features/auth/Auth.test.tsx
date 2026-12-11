import { render, screen, waitFor, fireEvent, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider, AuthGate, useAuth } from "./AuthContext";
import LoginForm from "./LoginForm";
import * as api from "@/lib/api";
import { ApiError } from "@/lib/api";
import Navigation from "@/components/Navigation";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    getSession: vi.fn(),
    login: vi.fn(),
    logout: vi.fn(),
  };
});

vi.mock("next/navigation", () => ({
  usePathname: vi.fn(() => "/"),
}));

describe("Xác thực & Phiên làm việc (Auth & Session)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("chưa đăng nhập (authenticated: false) -> thấy form đăng nhập, không thấy khung lỗi 401", async () => {
    vi.mocked(api.getSession).mockResolvedValue({
      authenticated: false,
      csrf_token: null,
      display_name: null,
      expires_at: null,
    });

    render(
      <AuthProvider>
        <AuthGate>
          <div data-testid="protected-content">Nội dung bảo vệ</div>
        </AuthGate>
      </AuthProvider>
    );

    // Ban đầu có spinner kiểm tra phiên
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /đăng nhập/i })).toBeInTheDocument();
    });

    // Thấy ô Tên hiển thị
    expect(screen.getByLabelText(/tên hiển thị/i)).toBeInTheDocument();
    // Không thấy nội dung bảo vệ
    expect(screen.queryByTestId("protected-content")).not.toBeInTheDocument();
    // Không có thông báo lỗi 401
    expect(screen.queryByText(/401/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/yêu cầu api thất bại/i)).not.toBeInTheDocument();
  });

  it("form đăng nhập chỉ hỏi tên hiển thị, không có ô mã PIN", () => {
    render(
      <LoginForm
        sessionInfo={{
          authenticated: false,
          csrf_token: null,
          display_name: null,
          expires_at: null,
        }}
      />
    );

    expect(screen.getByLabelText(/tên hiển thị/i)).toBeRequired();
    expect(screen.queryByLabelText(/mã pin/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/pin/i)).not.toBeInTheDocument();
  });

  it("đăng nhập thành công -> vào trang, hiển thị nội dung và tên người dùng", async () => {
    vi.mocked(api.getSession).mockResolvedValueOnce({
      authenticated: false,
      csrf_token: null,
      display_name: null,
      expires_at: null,
    });

    vi.mocked(api.login).mockResolvedValueOnce({
      authenticated: true,
      display_name: "Bếp Trưởng Vị An",
      user_id: "staff-001",
      csrf_token: "csrf-token-abc",
      expires_at: "2026-10-31T00:00:00Z",
    });

    render(
      <AuthProvider>
        <Navigation />
        <AuthGate>
          <div data-testid="protected-content">Nội dung bảo vệ</div>
        </AuthGate>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByLabelText(/tên hiển thị/i)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/tên hiển thị/i), {
      target: { value: "Bếp Trưởng Vị An" },
    });

    fireEvent.click(screen.getByRole("button", { name: /bắt đầu làm việc|đăng nhập/i }));

    await waitFor(() => {
      expect(screen.getByTestId("protected-content")).toBeInTheDocument();
    });

    expect(api.login).toHaveBeenCalledWith({ display_name: "Bếp Trưởng Vị An" });

    // Tên người dùng và nút đăng xuất xuất hiện trên Navigation
    expect(screen.getByText("Bếp Trưởng Vị An")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /đăng xuất/i })).toBeInTheDocument();
  });

  it("server từ chối đăng nhập -> hiển thị thông báo lỗi tiếng Việt của server", async () => {
    vi.mocked(api.getSession).mockResolvedValue({
      authenticated: false,
      csrf_token: null,
      display_name: null,
      expires_at: null,
    });

    vi.mocked(api.login).mockRejectedValueOnce(
      new ApiError(422, "Tên hiển thị cần từ 1 đến 80 ký tự.", "invalid_name", "invalid_name")
    );

    render(
      <AuthProvider>
        <AuthGate>
          <div data-testid="protected-content">Nội dung bảo vệ</div>
        </AuthGate>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByLabelText(/tên hiển thị/i)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/tên hiển thị/i), {
      target: { value: "Nhan vien C" },
    });

    fireEvent.click(screen.getByRole("button", { name: /bắt đầu làm việc|đăng nhập/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Tên hiển thị cần từ 1 đến 80 ký tự.");
    });

    // Form vẫn giữ nguyên, không vào nội dung bảo vệ
    expect(screen.queryByTestId("protected-content")).not.toBeInTheDocument();
  });

  it("gặp 401 giữa phiên -> tự động quay về màn hình đăng nhập", async () => {
    vi.mocked(api.getSession).mockResolvedValueOnce({
      authenticated: true,
      display_name: "Nhan vien A",
      user_id: "staff-002",
      csrf_token: "csrf-token-123",
      expires_at: "2026-10-31T00:00:00Z",
    });

    render(
      <AuthProvider>
        <AuthGate>
          <div data-testid="protected-content">Nội dung bảo vệ</div>
        </AuthGate>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("protected-content")).toBeInTheDocument();
    });

    // Phát tín hiệu 401 Unauthorized từ api
    act(() => {
      api.notifyUnauthorized();
    });

    // Hệ thống chuyển về màn hình đăng nhập
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /đăng nhập/i })).toBeInTheDocument();
    });
    expect(screen.queryByTestId("protected-content")).not.toBeInTheDocument();
  });

  it("bấm đăng xuất -> gọi API logout và chuyển về màn hình đăng nhập", async () => {
    vi.mocked(api.getSession).mockResolvedValueOnce({
      authenticated: true,
      display_name: "Nhan vien B",
      user_id: "staff-003",
      csrf_token: "csrf-token-456",
      expires_at: "2026-10-31T00:00:00Z",
    });

    vi.mocked(api.logout).mockResolvedValueOnce(undefined);

    render(
      <AuthProvider>
        <Navigation />
        <AuthGate>
          <div data-testid="protected-content">Nội dung bảo vệ</div>
        </AuthGate>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("Nhan vien B")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /đăng xuất/i }));

    await waitFor(() => {
      expect(api.logout).toHaveBeenCalledTimes(1);
      expect(screen.getByRole("heading", { name: /đăng nhập/i })).toBeInTheDocument();
    });

    expect(screen.queryByTestId("protected-content")).not.toBeInTheDocument();
  });
});
