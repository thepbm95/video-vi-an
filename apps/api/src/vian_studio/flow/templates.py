"""The twelve Google Flow prompt situations and the general rules block (phase B, W1).

The wording is Codex's draft from `dieu-phoi/codex-viec/mau-flow.md` (English, because Flow
reads English), proof-read by Opus, with these changes: `[DISH_ANY]` in "Không gian quán ấm" so
the sentence reads well with or without a dish name; a default for `[DETAIL]` per situation (a
phrase that points at what the photographs show, never a food name); `[PLACE]` for the name of
the place (from `config.DEFAULT_FLOW_PLACE` / `Settings.flow_place`, never a literal brand name,
so another project can reuse the templates); and no forced lighting or surfaces: the light, colours
and background come from the two photographs.
The Vietnamese labels, "when to use" and "risk" lines are shown to staff.
"""

from dataclasses import dataclass

__all__ = ["GENERAL_RULES", "SITUATIONS", "Situation"]


@dataclass(frozen=True)
class Situation:
    key: str
    label: str  # Vietnamese, shown to staff
    prompt: str  # English, with [DISH], [DISH_ANY] and [DETAIL] to fill
    seconds: int  # the length the prompt asks for
    default_detail: str
    use_when: str  # Vietnamese
    risk: str  # Vietnamese


GENERAL_RULES = (
    "Use the attached real photograph as the exact start frame and the second attached real "
    "photograph as the exact end frame. Preserve the identity, ingredients, shape, texture, "
    "arrangement, and color of [DISH] exactly as shown in the corresponding frames. Do not "
    "replace, recolor, redesign, or invent any food. Do not add text, logos, labels, people, "
    "hands, utensils, tableware, or background objects that are not already visible. Any "
    "existing hand, chopsticks, ladle, or utensil must remain anatomically correct and must "
    "not deform, pierce, merge with, or reshape the food. Create one smooth vertical 9:16 "
    "video. Keep the lighting, colors, surfaces and background consistent with the two "
    "photographs; only the camera and the described action move. No scene flicker, object "
    "morphing, sudden jump cut, or camera shake."
)

SITUATIONS: tuple[Situation, ...] = (
    Situation(
        key="dao_chao",
        label="Đảo chảo",
        prompt=(
            "Create a 6-second cinematic transition from the start frame to the end frame. Begin "
            "with the exact start-frame view of [DISH] in the wok. Use a smooth low-angle "
            "dolly-in while the wok makes one controlled tossing motion. The food rises only "
            "slightly, follows realistic gravity, and lands with every ingredient retaining its "
            "original shape, quantity, texture, and color. Existing steam may move naturally, but "
            "do not create excessive flames or oil explosions. Continue into a gentle 15-degree "
            "orbit and settle precisely on the exact end frame. Keep the wok, stove, and all "
            "visible utensils consistent with both real photographs."
        ),
        seconds=6,
        default_detail="the food in the wok",
        use_when=(
            "Khung đầu và khung cuối đều có món đang được đảo trong chảo, với góc máy tương đối "
            "gần nhau."
        ),
        risk=(
            "AI hay làm nguyên liệu bay mất, đổi màu hoặc dính vào vá; chỉ yêu cầu một lần đảo "
            "thấp và khóa hình dạng, số lượng nguyên liệu."
        ),
    ),
    Situation(
        key="xao_lua_lon",
        label="Xào lửa lớn",
        prompt=(
            "Create a 5-second high-energy but realistic cooking shot from the start frame to the "
            "end frame. Start on the exact start frame of [DISH]. Perform a fast, smooth push-in "
            "toward the wok as the existing burner flame briefly grows around the outside bottom "
            "edge of the wok, never through the food. Add restrained heat shimmer and a small "
            "amount of natural steam. Arc the camera sideways in a controlled 20-degree orbit, "
            "then ease out and match the exact end frame. Preserve the dish, sauce color, wok, "
            "stove, and every visible ingredient; no new garnish, sparks, hands, or utensils."
        ),
        seconds=5,
        default_detail="the food in the wok",
        use_when=(
            "Cần nhấn mạnh cảm giác xào lửa lớn nhưng hai ảnh thật vẫn phải là điểm đầu và điểm "
            "cuối chính xác."
        ),
        risk=(
            "AI dễ sinh lửa xuyên qua món, cháy đen nguyên liệu hoặc tạo tia lửa giả; giới hạn "
            "lửa ở đáy ngoài chảo và dùng hiệu ứng nhiệt vừa phải."
        ),
    ),
    Situation(
        key="ruoi_nuoc_sot",
        label="Rưới nước sốt",
        prompt=(
            "Create a 6-second appetizing close-up from the start frame to the end frame. Begin "
            "with the exact start-frame composition of [DISH]. Use a slow macro dolly-in as the "
            "sauce already present in the scene pours in one thin, continuous stream onto "
            "[DETAIL]. The sauce must keep the same color and consistency shown in the end frame, "
            "coating only the intended surface without changing the food's shape or volume. If an "
            "existing hand or utensil is visible, keep it stable, anatomically correct, and away "
            "from deforming contact with the food. Finish with a subtle rack focus and a gentle "
            "push-in that lands exactly on the end frame."
        ),
        seconds=6,
        default_detail="the food surface that carries the sauce in the end frame",
        use_when="Ảnh thể hiện nước sốt đang được rưới hoặc khung cuối có lớp sốt phủ rõ trên món.",
        risk=(
            "Dòng sốt dễ biến thành vật thể đặc, đổi màu hoặc làm món chảy méo; khóa màu, độ sánh "
            "và vùng sốt được phép phủ."
        ),
    ),
    Situation(
        key="chan_canh",
        label="Chan canh",
        prompt=(
            "Create a 6-second natural serving moment from the start frame to the end frame. "
            "Start with the exact start frame of [DISH]. Use a smooth over-the-bowl push-in while "
            "the existing ladle pours a controlled stream of broth onto [DETAIL]. Keep the broth "
            "transparent or colored exactly as shown in the photographs, with only small "
            "realistic ripples and no splashing toward the lens. Preserve every solid ingredient, "
            "bowl rim, garnish, and serving utensil. Any visible hand and ladle must remain "
            "stable and correctly shaped without touching or deforming the food. Gently tilt the "
            "camera down and settle on the exact end frame."
        ),
        seconds=6,
        default_detail="the bowl contents shown in the end frame",
        use_when=(
            "Cần nối cảnh muôi canh chuẩn bị chan sang bát canh đã đầy hoặc món đã được chan nước "
            "dùng."
        ),
        risk=(
            "AI hay làm méo muôi, sinh ngón tay thừa hoặc khiến nước tràn khỏi bát; giữ chuyển "
            "động nhỏ, dòng nước duy nhất và không cho tay tiếp xúc món."
        ),
    ),
    Situation(
        key="hoi_nong_boc",
        label="Hơi nóng bốc",
        prompt=(
            "Create a 5-second quiet, sensory food shot from the start frame to the end frame. "
            "Begin on the exact start frame of [DISH]. Use a very slow macro push-in while two or "
            "three thin, translucent trails of steam rise naturally from [DETAIL]. The steam must "
            "drift upward and dissolve without hiding the dish, changing its color, or turning "
            "into smoke or flames. Add only subtle heat shimmer directly above the hot surface. "
            "Maintain the exact plating and background, then ease the focus onto [DETAIL] and "
            "arrive precisely at the end frame."
        ),
        seconds=5,
        default_detail="the hot dish shown in the frames",
        use_when="Hai khung gần giống nhau và mục tiêu chính là làm món nóng, thơm, vừa nấu xong.",
        risk=(
            "Hơi nước dễ thành khói dày hoặc che mất món; giới hạn hai đến ba làn hơi mỏng, trong "
            "và tan nhanh."
        ),
    ),
    Situation(
        key="bay_mam",
        label="Bày mâm",
        prompt=(
            "Create a 7-second elegant table-reveal transition from the start frame to the end "
            "frame. Start with the exact start-frame arrangement of [DISH]. Perform a smooth "
            "crane-up combined with a gentle dolly-back to reveal the complete Vietnamese meal "
            "tray shown in the end frame. Existing bowls and plates may slide only along short, "
            "direct paths into their exact end-frame positions; do not create hands, new dishes, "
            "duplicate plates, or floating objects. Keep every dish separate and preserve its "
            "exact contents and color. Slow the camera above the table and lock onto the exact "
            "end-frame composition."
        ),
        seconds=7,
        default_detail="the dishes shown in the end frame",
        use_when=(
            "Khung đầu chỉ thấy một phần mâm hoặc một món, còn khung cuối là toàn bộ mâm cơm đã "
            "bày."
        ),
        risk=(
            "AI dễ nhân đôi bát đĩa hoặc tự sinh món mới; quy định chỉ dùng đồ vật đã có trong "
            "hai ảnh và đưa chúng theo đường trượt ngắn."
        ),
    ),
    Situation(
        key="gap_mieng",
        label="Gắp miếng",
        prompt=(
            "Create a 5-second precise food close-up from the start frame to the end frame. Begin "
            "with the exact start frame of [DISH]. Use a slow side dolly and shallow depth of "
            "field as the existing chopsticks lift exactly one piece of [DETAIL] along a short "
            "vertical path. Keep the chopsticks straight, parallel, and correctly positioned; "
            "keep the visible hand unchanged if present. The lifted piece must remain rigid and "
            "retain its exact shape, texture, filling, and color, with no stretching, melting, "
            "tearing, or duplication. End with a small push-in and match the exact end frame."
        ),
        seconds=5,
        default_detail="the food piece that is lifted in the end frame",
        use_when=(
            "Hai ảnh thật có cùng món và khung cuối cho thấy một miếng phần nổi bật được gắp lên "
            "rõ ràng."
        ),
        risk=(
            "AI hay làm cong đũa, sinh tay thừa hoặc kéo giãn miếng ăn; chỉ gắp một miếng theo "
            "đường ngắn và khóa đũa song song."
        ),
    ),
    Situation(
        key="mo_vung_noi",
        label="Mở vung nồi",
        prompt=(
            "Create a 6-second cinematic reveal from the start frame to the end frame. Start on "
            "the exact start frame showing the covered pot of [DISH]. Use a smooth 20-degree "
            "orbit and slight dolly-in as the existing lid lifts slowly upward and moves only far "
            "enough to reveal the dish shown in the end frame. Release one restrained puff of "
            "translucent steam that clears quickly. Keep the lid circular and rigid, keep the pot "
            "rim stable, and do not invent a hand if none is visible. Do not let the lid, hand, "
            "or utensil intersect or deform the food. Settle into the exact end-frame angle and "
            "composition."
        ),
        seconds=6,
        default_detail="the food inside the pot shown in the end frame",
        use_when="Khung đầu là nồi có vung và khung cuối là món thật bên trong sau khi mở.",
        risk=(
            "Vung dễ méo, xuyên qua nồi hoặc AI tự sinh bàn tay; cho vung đi theo một đường nâng "
            "đơn giản và không thêm tay nếu ảnh không có."
        ),
    ),
    Situation(
        key="can_mon_kho_sanh",
        label="Cận món kho sánh",
        prompt=(
            "Create a 6-second rich macro beauty shot from the start frame to the end frame. "
            "Begin with the exact start-frame view of [DISH]. Make a slow diagonal dolly-in with "
            "a subtle 10-degree orbit around the bowl or pot. Show the existing sauce on [DETAIL] "
            "moving only as a gentle, thick surface ripple with small natural highlights; it must "
            "remain glossy and viscous without boiling violently. Preserve the exact brown, "
            "amber, or caramel color shown in the photographs. Keep every piece of food fixed in "
            "shape and position, then perform a soft rack focus and land exactly on the end "
            "frame."
        ),
        seconds=6,
        default_detail="the braised food and sauce shown in the frames",
        use_when="Cần nhấn độ sánh, bóng và màu kho của cá, thịt, trứng hoặc rau củ trong món.",
        risk=(
            "AI dễ biến sốt thành dầu loãng, làm món sôi mạnh hoặc đổi màu; chỉ cho gợn nhẹ trên "
            "bề mặt và khóa màu theo ảnh thật."
        ),
    ),
    Situation(
        key="bien_hieu_mon",
        label="Biển hiệu → món",
        prompt=(
            "Create a 7-second fast cinematic transition from the exact start frame of the real "
            "restaurant sign to the exact end frame of [DISH]. Begin with a slow push-in on the "
            "existing sign; preserve every visible letter exactly and do not generate, rewrite, "
            "animate, or add any text or logo. Let the existing light brighten into a "
            "brief soft light leak, then perform one smooth whip-pan downward toward the "
            "table. Use controlled motion blur to bridge the two real frames, reveal only the "
            "dish and tableware present in the end frame, and decelerate into a gentle dolly-in "
            "that lands exactly on the end frame. Do not use fire or opaque smoke as the "
            "transition."
        ),
        seconds=7,
        default_detail="the dish shown in the end frame",
        use_when="Mở đầu bằng biển hiệu thật của quán và kết thúc ở món hoặc mâm món thật.",
        risk=(
            "AI hay sửa chữ biển hiệu, tạo chữ phụ hoặc chuyển cảnh đột ngột; khóa toàn bộ chữ và "
            "dùng light leak cùng whip-pan thay cho lửa, khói dày."
        ),
    ),
    Situation(
        key="nguyen_lieu_mon_chin",
        label="Nguyên liệu → món chín",
        prompt=(
            "Create a 7-second controlled transformation from the exact start frame of the real "
            "ingredients for [DISH] to the exact end frame of the finished cooked dish. Begin "
            "with a smooth top-down crane move over the ingredients shown in the start frame. "
            "Slowly descend and add a restrained circular orbit as the same visible ingredients "
            "transition through realistic cooking changes into their cooked appearance and exact "
            "arrangement in the end frame. Do not add, remove, duplicate, or substitute any "
            "ingredient; do not invent garnish, seasoning, cookware, hands, or utensils. Avoid "
            "liquid morphing or melting shapes. Use a brief veil of natural steam to conceal the "
            "midpoint, then clear it and settle precisely on the end frame."
        ),
        seconds=7,
        default_detail="the cooked dish shown in the end frame",
        use_when=(
            "Khung đầu chứa đúng nguyên liệu thật của món và khung cuối là chính món đó sau khi "
            "nấu."
        ),
        risk=(
            "AI dễ biến hình kiểu tan chảy, thêm nguyên liệu hoặc đổi thành món khác; dùng hơi "
            "nước che điểm giữa và yêu cầu ánh xạ đúng từng nguyên liệu."
        ),
    ),
    Situation(
        key="khong_gian_quan",
        label="Không gian quán ấm",
        prompt=(
            "Create an 8-second calm establishing shot from the exact start frame to the exact "
            "end frame of [PLACE] interior. Use a slow stabilized dolly forward "
            "through the existing space, followed by a gentle crane-up or 15-degree orbit toward "
            "[DETAIL]. Preserve the exact furniture, lamps, walls, "
            "decorations, table settings, and any visible [DISH_ANY]. Keep all existing text and "
            "logos unchanged, and do not create new text, people, faces, staff, customers, "
            "dishes, chairs, or decorations. Keep the lighting of the photographs without "
            "changing the food colors. Decelerate smoothly and match the exact end-frame "
            "perspective and composition."
        ),
        seconds=8,
        default_detail="the focal area of the end frame",
        use_when=(
            "Giới thiệu không gian quán, dẫn mắt từ lối vào hoặc bàn ăn tới phần nổi bật trong "
            "khung cuối."
        ),
        risk=(
            "AI dễ sinh khách, nhân viên, bàn ghế hoặc biển chữ mới; khóa số lượng vật thể và yêu "
            "cầu không gian vắng nếu ảnh gốc không có người."
        ),
    ),
)
