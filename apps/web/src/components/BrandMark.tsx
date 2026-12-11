/** Logo bát cơm của studio: ô nâu #6E453B với nét kem #DDC5A5 (cùng logo ở thanh trên màn biên tập). */
export default function BrandMark({ size = 30 }: { size?: number }) {
  return (
    <span
      className="inline-flex flex-none items-center justify-center rounded-[9px] bg-ed-brand"
      style={{ width: size, height: size }}
    >
      <svg aria-hidden="true" width={Math.round(size * 0.57)} height={Math.round(size * 0.57)} viewBox="0 0 24 24" fill="none" stroke="#DDC5A5" strokeWidth="2" strokeLinecap="round">
        <path d="M4 11h16a8 8 0 0 1-16 0z" />
        <path d="M9 7c0-1.5 1-2 1-3.5M14 7c0-1.5 1-2 1-3.5" />
      </svg>
    </span>
  );
}
