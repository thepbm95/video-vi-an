"""The one owner-facing message for "there is no approved menu yet" (all paths use it)."""

MENU_MISSING_MESSAGE = (
    "Chưa có thực đơn đã duyệt nên hệ thống không kiểm tra được tên món. "
    "Hãy nhập thực đơn của chủ nhà hàng (lệnh này nhập và duyệt luôn): "
    'uv run python -m vian_studio.brand.import_menu --file "<đường dẫn>/vian-menu.json" '
    '--reviewer "<tên người duyệt>"; hoặc gửi file đó bằng POST /api/brand/menu. '
    "Sau đó thử lại."
)
