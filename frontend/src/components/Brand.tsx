export function BrandMark({ size = 40 }: { size?: number }) {
  return (
    <span className="brand-mark" style={{ width: size, height: size }} aria-hidden="true">
      <svg viewBox="0 0 48 48" width={size} height={size}>
        <circle cx="24" cy="24" r="21" fill="#0b1118" />
        <circle cx="24" cy="24" r="19.5" fill="none" stroke="rgba(255,255,255,0.32)" strokeWidth="1.6" />
        <circle cx="24" cy="24" r="16.5" fill="none" stroke="#ff8a3d" strokeWidth="2" />
        <g transform="rotate(-8 24 24)">
          <rect x="15" y="15" width="18" height="18" rx="3.2" fill="#f8fafc" />
          <rect x="18.2" y="18.2" width="4.8" height="4.8" fill="#0b1118" />
          <rect x="25.8" y="18.2" width="4" height="4.8" fill="#0b1118" />
          <rect x="18.2" y="25.8" width="4.8" height="4" fill="#0b1118" />
          <rect x="25.8" y="25.8" width="4" height="4" fill="#0b1118" />
        </g>
        <circle cx="24" cy="4.8" r="2.6" fill="#2dd4bf" />
      </svg>
    </span>
  );
}

export function BrandLockup({ compact = false }: { compact?: boolean }) {
  return (
    <div className={`brand-lockup ${compact ? "compact" : ""}`}>
      <BrandMark size={compact ? 34 : 42} />
      <div className="brand-text">
        <strong>Barredora OS</strong>
        {!compact && <span>Control visual inteligente</span>}
      </div>
    </div>
  );
}
