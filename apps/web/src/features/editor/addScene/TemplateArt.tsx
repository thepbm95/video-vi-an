/** Hình minh hoạ nhỏ cho từng mẫu hoạt hoạ (SVG đơn giản, nét mảnh, không ảnh ngoài). Mẫu lạ dùng khung hình chung. */
const SHAPES: Record<string, React.ReactNode> = {
  // Thẻ tên món: chữ "Aa" trên hai dòng
  dish_title: (
    <>
      <path d="M6 18l4-10 4 10M7.5 14.5h5" />
      <path d="M18 10h6M18 14h6M18 18h4" />
    </>
  ),
  // Logo 3D: khối hộp
  logo3d: (
    <>
      <path d="M16 5l9 4.5v9L16 23l-9-4.5v-9z" />
      <path d="M7 9.5l9 4.5 9-4.5M16 14v9" />
    </>
  ),
  // Ảnh món bay: ba tấm ảnh nghiêng chồng nhau
  dish_carousel: (
    <>
      <rect x="5" y="9" width="10" height="13" rx="1.5" transform="rotate(-10 10 15)" />
      <rect x="11" y="7" width="10" height="13" rx="1.5" />
      <rect x="17" y="9" width="10" height="13" rx="1.5" transform="rotate(10 22 15)" />
    </>
  ),
  // Thẻ giá: nhãn giá
  price_card: (
    <>
      <path d="M5 8h13l7 8-7 8H5z" transform="translate(0 -3)" />
      <circle cx="10" cy="10" r="1.3" />
    </>
  ),
  // Thẻ địa chỉ: ghim bản đồ
  place_card: (
    <>
      <path d="M16 25s7-6.5 7-12a7 7 0 0 0-14 0c0 5.5 7 12 7 12z" transform="translate(0 -2)" />
      <circle cx="16" cy="11" r="2.4" />
    </>
  ),
  // Thẻ mở đầu: bát cơm có khói
  intro_card: (
    <>
      <path d="M7 14h18a9 9 0 0 1-18 0z" />
      <path d="M12 10c0-1.6 1-2.2 1-3.8M19 10c0-1.6 1-2.2 1-3.8" />
    </>
  ),
};

const FALLBACK = (
  <>
    <rect x="6" y="6" width="20" height="20" rx="3" />
    <path d="M6 20l5-5 4 4 3-3 8 7" />
  </>
);

export default function TemplateArt({ id, locked = false }: { id: string; locked?: boolean }) {
  return (
    <i aria-hidden="true" data-testid="template-art" data-art={id} className={`mb-1.5 flex h-10 w-full items-center justify-center rounded-md bg-ed-bg ${locked ? "text-ed-faint" : "text-ed-accent"}`}>
      <svg viewBox="0 0 32 32" className="h-8 w-8" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
        {SHAPES[id] ?? FALLBACK}
      </svg>
    </i>
  );
}
