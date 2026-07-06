export function Sparkline({
  data,
  width = 72,
  height = 28,
}: {
  data: number[];
  width?: number;
  height?: number;
}) {
  if (!data || data.length < 2) {
    return <svg className="spark" width={width} height={height} />;
  }
  const min = Math.min(...data);
  const max = Math.max(...data);
  const range = max - min || 1;
  const pts = data.map((v, i) => {
    const x = (i / (data.length - 1)) * width;
    const y = height - ((v - min) / range) * (height - 4) - 2;
    return `${x},${y}`;
  });
  const down = data[data.length - 1] < data[0];
  const color = down ? "#ff5252" : "#00e676";
  return (
    <svg className="spark" width={width} height={height}>
      <polyline
        fill="none"
        stroke={color}
        strokeWidth="1.5"
        points={pts.join(" ")}
      />
    </svg>
  );
}
