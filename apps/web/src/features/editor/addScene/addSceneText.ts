/** Chữ của panel "Thêm cảnh" (thiết kế v3: Main.dc.html dòng 582 và 725-736). Mọi chữ hiển thị là tiếng Việt, qua lọc từ cấm. */

export const ADD_PANEL_CLOSE_LABEL = "Đóng";
export const ADD_PANEL_CLOSE_ARIA = "Đóng chỗ thêm cảnh";
export const ADD_PANEL_HELP_ARIA = "Giải thích thêm cảnh";
export const ADD_PANEL_HELP_TEXT =
  "Chọn một cảnh có sẵn trong Kho, một mẫu hoạt hoạ, hoặc nhờ AI tạo cảnh mới. Cảnh vào đúng chỗ bạn bấm dấu + trên dải cảnh.";

export type AddTab = "kho" | "hoat" | "ai";
export const ADD_TABS_ARIA = "Nguồn của cảnh mới";
export const ADD_TAB_OPTIONS: readonly { value: AddTab; label: string }[] = [
  { value: "kho", label: "Kho" },
  { value: "hoat", label: "Hoạt hoạ" },
  { value: "ai", label: "Cảnh AI Flow" },
];

/** Nhãn cảnh do AI tạo (khớp nhãn máy chủ: sources/origin.py). */
export const AI_SCENE_LABEL = "Cảnh do AI tạo";
export const AI_SCENE_NOTE = "Không dùng để chứng minh quán có món đó.";

/* ---------- Kho ---------- */
export const KHO_SEARCH_LABEL = "Tìm cảnh trong Kho";
export const KHO_SEARCH_PLACEHOLDER = "Mô tả cảnh bạn cần, ví dụ: hơi nóng bốc lên";
export const KHO_SEARCH_BUTTON = "Tìm cảnh";
export const KHO_SEARCHING = "Đang tìm cảnh…";
export const KHO_HINT = "Gõ mô tả rồi bấm Tìm cảnh. Kho chỉ có cảnh thật của quán.";
export const KHO_EMPTY = "Không thấy cảnh nào khớp. Thử mô tả khác.";
export const KHO_FAILED = "Chưa tìm được cảnh lúc này. Thử lại sau.";
export const KHO_RESULTS_ARIA = "Kết quả tìm trong Kho";
export const KHO_USED_LABEL = "Đã có trong video";
export const KHO_ADD_BUTTON = "Thêm cảnh này";
export const KHO_PICK_HINT = "Bấm một cảnh để chọn.";
export const KHO_ADDING = "Đang thêm…";
export const KHO_ADD_FAILED = "Chưa thêm được cảnh này. Thử lại hoặc chọn cảnh khác.";
export const KHO_DISH_LABEL = "Món trong cảnh này";
export const KHO_DISH_NONE = "Không ghi tên món";
export const KHO_DISH_HINT = "Chữ trên clip xác nhận món này. Chọn món để video ghi nhận, hoặc không ghi tên món.";
export const khoTileAria = (position: number, seconds: string, used: boolean) =>
  `Cảnh ${position} trong kết quả, ${seconds} giây${used ? ", đã có trong video" : ""}`;

/* ---------- Hoạt hoạ (J4) ---------- */
export const ANIM_TEMPLATES_ARIA = "Mẫu hoạt hoạ";
export const ANIM_LENGTH_ARIA = "Độ dài cảnh hoạt hoạ";
export const animSecondsLabel = (seconds: number) => `${seconds} giây`;
export const ANIM_ADD_BUTTON = "Thêm (miễn phí)";
export const ANIM_MAKE_BUTTON = "Tạo cảnh hoạt hoạ (miễn phí)";
/** Nhãn máy chủ gắn cho clip hoạt hoạ (sources/origin.py); máy chủ trả `label` thì dùng nhãn đó. */
export const ANIM_LABEL = "Cảnh hoạt hoạ do máy dựng";
export const ANIM_FOOTER = "Cảnh minh hoạ do studio tự dựng (miễn phí), không thay cho cảnh quay thật của món.";
export const ANIM_LENGTH_LABEL = "Độ dài";
/** Ô chọn cảnh thiếu mà clip hoạt hoạ được làm cho (bảng phân cảnh, khi kho thiếu từ 2 cảnh). */
export const ANIM_SHOT_LABEL = "Làm cho cảnh";
export const ANIM_DISABLED_TEXT = "Cảnh hoạt hoạ đang tắt trên máy này. Bạn vẫn có thể chọn cảnh từ Kho clip.";
/** Lý do khoá mẫu viết lại cho chủ quán (điều kiện thật nằm ở sources/animated.py: `_dish_reason`, `options_of`, `_global_reason`). */
export const ANIM_LOCK_CAROUSEL = "Cần ít nhất 2 cảnh thật đã xác nhận đúng món và không dính chữ";
export const ANIM_LOCK_PLACE = "Chưa nhập địa chỉ quán trong Cài đặt";
export const ANIM_LOADING = "Đang đọc các mẫu hoạt hoạ…";
export const ANIM_LOAD_FAILED = "Chưa đọc được các mẫu hoạt hoạ. Thử lại sau.";
export const ANIM_NONE_AVAILABLE = "Chưa mẫu nào dựng được: xem lý do ở từng mẫu.";
export const ANIM_DISH_LABEL = "Món của cảnh";
export const ANIM_DISH_PLACEHOLDER = "Chọn món";
export const ANIM_DISH_NOT_PICKED = "Chọn món để tiếp tục.";
export const ANIM_REASON_FALLBACK = "Chưa đủ thông tin để dựng mẫu này.";
export const ANIM_TEMPLATE_FALLBACK = "Mẫu hoạt hoạ";
export const ANIM_DRAWING = "Đang dựng cảnh…";
export const ANIM_IMPORTING = "Đang nhập cảnh vào Kho…";
export const ANIM_INSERTING = "Đang chèn cảnh…";
export const ANIM_RECHECKING = "Đã dựng xong cảnh hoạt hoạ và đã vào Kho. Đang kiểm kho lại…";
export const ANIM_FAILED = "Chưa dựng được cảnh hoạt hoạ. Thử lại sau.";
export const ANIM_SOURCE_FAILED = "Cảnh đã dựng nhưng Kho chưa nhập được. Thử lại sau.";
export const ANIM_WAIT_ENDED = "Cảnh vẫn đang được xử lý. Nếu dựng xong, cảnh sẽ nằm trong Kho.";
export const ANIM_INSERT_FAILED = "Cảnh đã vào Kho nhưng chưa chèn được vào video. Tìm ở tab Kho rồi thêm vào video.";
export const ANIM_NO_SCENE = "Clip hoạt hoạ chưa có cảnh dùng được để chèn.";
export const ANIM_UNAVAILABLE_TEXT = "Thiếu ở nguồn: mẫu này chưa dựng được.";
export const ANIM_CANDIDATES_NOTE = "Cảnh bị bỏ sẽ không được dùng khi dựng. Bấm Dùng lại nếu đổi ý.";
export const ANIM_CANDIDATES_PICK_DISH = "Chọn món để xem các cảnh ứng viên.";
export const ANIM_CANDIDATES_FOR = (label: string) => `Cảnh ứng viên của ${label}`;
export const animCandidatesListAria = (dish: string) => `Cảnh ứng viên của món ${dish}`;
export const animCandidateAlt = (position: number, dish: string) => `Cảnh ${position} của món ${dish}`;
export const ANIM_EXCLUDE_BUTTON = "Bỏ cảnh này";
export const ANIM_RESTORE_BUTTON = "Dùng lại";
export const ANIM_EXCLUDED_BADGE = "Đã bỏ";
export const ANIM_EXCLUDE_FAILED = "Chưa lưu được thay đổi này. Thử lại sau.";
export const ANIM_WARNING_FALLBACK = "Máy chưa kiểm được chữ trên các khung ảnh: hãy xem kỹ rồi bấm Bỏ cảnh này nếu có chữ lạ.";
export const ANIM_ERROR_TEXTS: Record<string, string> = {
  animated_disabled: ANIM_DISABLED_TEXT,
  animated_refused: "Chưa dựng được mẫu này với thông tin hiện có. Hãy đổi mẫu hoặc món rồi thử lại.",
  concept_not_open: "Ý tưởng không còn ở bước lập bảng phân cảnh nên chưa tạo cảnh hoạt hoạ được.",
};

/* ---------- Cảnh AI Flow ---------- */
export const FLOW_LOADING = "Đang đọc thông tin cảnh AI…";
export const FLOW_LOAD_FAILED = "Chưa đọc được thông tin cảnh AI. Thử lại sau.";
export const FLOW_RETRY = "Thử lại";
export const FLOW_SITUATION_LABEL = "Tình huống của cảnh";
export const FLOW_SITUATION_PLACEHOLDER = "Chọn tình huống";
export const FLOW_FRAMES_LABEL = "Khung hình thật làm mốc";
export const FLOW_FRAME_START = "Khung đầu";
export const FLOW_FRAME_END = "Khung cuối";
/** Chỗ chèn là khe đang chọn trên dải cảnh: `index` là vị trí cảnh mới (số cảnh phía trước = index). */
export const flowPlaceText = (index: number) => `Cảnh AI sẽ vào giữa cảnh ${index} và cảnh ${index + 1}.`;
export const FLOW_NEEDS_NEIGHBOURS =
  "Cảnh AI cần nằm giữa hai cảnh có sẵn để lấy khung đầu và khung cuối thật. Hãy bấm dấu + ở giữa hai cảnh trên dải cảnh.";
export const FLOW_NO_PICTURE = "Cảnh làm mốc chưa có ảnh khung, nên chưa tạo gói được.";
export const FLOW_NOT_PICKED = "Chọn tình huống để tiếp tục.";
export const FLOW_PLACE_WAITING = "Chỗ này đã có gói đang chờ bạn chạy Flow. Hãy bỏ qua gói đó nếu muốn làm lại.";
export const flowCreateButton = (cost: number) => `Tạo cảnh AI (${cost} lượt)`;
export const FLOW_CREATING = "Đang chuẩn bị gói…";
export const flowCostQuestion = (costLabel: string) => `Tạo cảnh bằng AI Flow tốn ${costLabel}. Bạn đồng ý chứ?`;
export const FLOW_CREATED_TEXT = "Gói đã sẵn sàng. Làm theo các bước ở thẻ gói bên dưới.";
export const FLOW_CREATE_FAILED = "Chưa chuẩn bị được gói cảnh AI. Thử lại sau.";
export const FLOW_JOBS_ARIA = "Gói cảnh AI";
export const FLOW_JOBS_TITLE = "Gói cảnh AI của video này";
export const FLOW_STATUS_LABELS: Record<string, string> = {
  waiting_owner: "Chờ bạn chạy Flow",
  imported: "Đã nhập vào Kho",
  cancelled: "Đã bỏ qua",
};
export const FLOW_STATUS_UNKNOWN = "Đang xử lý";
export const FLOW_STEPS_TITLE = "Việc bạn làm";
export const FLOW_FOLDER_LABEL = "Xem nơi lưu gói trong thư mục dữ liệu";
export const FLOW_IMPORT_BUTTON = "Nhập clip đã lưu";
export const FLOW_IMPORT_BAD_FILE = "Hãy chọn tệp video (mp4, mov, webm).";
export const FLOW_IMPORTING = "Đang gửi clip…";
export const FLOW_IMPORT_SENT = "Đã gửi clip, đang nhập vào Kho. Cảnh sẽ tự vào video khi nhập xong.";
export const FLOW_INSERTING = "Đang chèn cảnh…";
export const FLOW_INSERTED_HINT = "Cảnh đã vào video.";
export const FLOW_INSERT_WAIT_ENDED = "Chưa thấy cảnh vào video. Bấm Làm mới để đọc lại.";
export const FLOW_VIDEO_RELOAD_FAILED = "Cảnh đã được chèn nhưng chưa đọc lại được video. Hãy tải lại trang để thấy cảnh mới.";
/** Tên chỗ của gói: `insertAt` là vị trí cảnh mới trong video, nên chỗ nằm giữa cảnh insertAt và insertAt + 1. */
export const flowJobPlace = (insertAt: number) => `Chỗ giữa cảnh ${insertAt} và cảnh ${insertAt + 1}`;
export const flowImportAria = (place: string) => `Chọn clip Flow đã lưu cho ${place.toLowerCase()}`;
export const FLOW_IMPORT_FAILED = "Chưa nhập được clip này. Thử lại sau.";
export const FLOW_REFRESH = "Làm mới";
export const FLOW_CANCEL_BUTTON = "Bỏ qua gói này";
export const FLOW_CANCEL_FAILED = "Chưa bỏ qua được gói này. Thử lại sau.";
export const FLOW_IMPORTED_HINT = "Clip đã vào Kho nhưng chưa vào video: tìm ở tab Kho rồi thêm vào video.";

/** Lỗi biết trước của máy chủ khi tạo gói cho một chỗ trong video, thành câu dễ hiểu (mã lỗi lấy từ api/routes/flow.py). */
export const FLOW_ERROR_TEXTS: Record<string, string> = {
  flow_place_needs_neighbours: FLOW_NEEDS_NEIGHBOURS,
  flow_cost_unconfirmed: "Chưa đồng ý dùng lượt nên chưa tạo gói.",
  flow_job_exists: FLOW_PLACE_WAITING,
  flow_frame_missing: "Ảnh khung làm mốc không còn trong Kho nên chưa tạo gói được.",
  flow_spec_refused: "Chưa tạo được gói cho chỗ này. Hãy đổi tình huống rồi thử lại.",
  flow_job_not_waiting: "Gói này không còn chờ bạn nữa. Bấm Làm mới để đọc lại.",
  timeline_approved: "Video đã được duyệt đạt chuẩn nên không thêm cảnh được nữa.",
};
