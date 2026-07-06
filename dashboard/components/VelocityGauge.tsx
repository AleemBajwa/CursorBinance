export function VelocityGauge({ value }: { value?: number | null }) {
  const v = value ?? 0;
  const max = 2.0;
  const pct = Math.min(1, Math.max(0, v / max));
  const angle = pct * 180;
  const r = 20;
  const cx = 24;
  const cy = 22;
  const rad = (a: number) => ((180 - a) * Math.PI) / 180;
  const x = cx + r * Math.cos(rad(angle));
  const y = cy - r * Math.sin(rad(angle));
  const large = angle > 90 ? 1 : 0;
  const color = v >= 0.8 ? "#00e676" : v >= 0.4 ? "#ffd54f" : "#ff5252";

  return (
    <div className="gauge-wrap">
      <svg className="gauge" viewBox="0 0 48 28">
        <path
          d={`M 4 ${cy} A ${r} ${r} 0 0 1 44 ${cy}`}
          fill="none"
          stroke="#2a3140"
          strokeWidth="4"
        />
        {pct > 0.01 && (
          <path
            d={`M 4 ${cy} A ${r} ${r} 0 ${large} 1 ${x} ${y}`}
            fill="none"
            stroke={color}
            strokeWidth="4"
            strokeLinecap="round"
          />
        )}
      </svg>
      <span className="gauge-val" style={{ color }}>
        {v.toFixed(1)}
      </span>
    </div>
  );
}
