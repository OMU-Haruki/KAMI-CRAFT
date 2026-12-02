"use client";

import type { Preview } from "@/lib/api";

const DASH = { cut: undefined, mountain: "3 1 0.6 1", valley: "1.6 1", soft: undefined } as const;
const STROKE = { cut: "#000", mountain: "#444", valley: "#444", soft: "#a8a8a8" } as const;
const WIDTH = { cut: 0.3, mountain: 0.2, valley: 0.2, soft: 0.14 } as const;

/** Draws one template page as SVG (millimetres; the PDF's y axis points up, SVG's down). */
export default function PagePreview({
  preview,
  index,
  hoverIsland = null,
  onHover,
}: {
  preview: Preview;
  index: number;
  hoverIsland?: number | null;
  onHover?: (island: number | null) => void;
}) {
  const page = preview.pages[index];
  const { w, h } = page;
  const P = (p: number[]) => `${p[0]},${h - p[1]}`;
  return (
    <svg
      className="page-svg"
      viewBox={`0 0 ${w} ${h}`}
      role="img"
      aria-label={`page ${index + 1}`}
    >
      <rect x={0} y={0} width={w} height={h} fill="#fff" />
      {page.flaps.map((f, i) => (
        <polygon key={`fl${i}`} points={f.map(P).join(" ")} fill="#fff" />
      ))}
      {page.faces.map((f) => (
        <polygon
          key={f.f}
          points={f.p.map(P).join(" ")}
          fill={f.c}
          stroke={f.c}
          strokeWidth={0.25}
          onMouseEnter={() => onHover?.(f.i)}
          onMouseLeave={() => onHover?.(null)}
        />
      ))}
      {hoverIsland !== null &&
        page.faces
          .filter((f) => f.i === hoverIsland)
          .map((f) => (
            <polygon
              key={`h${f.f}`}
              points={f.p.map(P).join(" ")}
              fill="rgba(255,64,64,0.35)"
              pointerEvents="none"
            />
          ))}
      {page.lines.map((l, i) => (
        <line
          key={i}
          x1={l.a[0]}
          y1={h - l.a[1]}
          x2={l.b[0]}
          y2={h - l.b[1]}
          stroke={STROKE[l.k]}
          strokeWidth={WIDTH[l.k]}
          strokeDasharray={DASH[l.k]}
        />
      ))}
      {page.labels.map((t, i) => (
        <text
          key={`l${i}`}
          x={t.x}
          y={h - t.y}
          fontSize={2.6}
          textAnchor="middle"
          dominantBaseline="central"
          className="svg-label"
        >
          {t.t}
        </text>
      ))}
      {page.parts.map((t, i) => (
        <text
          key={`p${i}`}
          x={t.x}
          y={h - t.y}
          fontSize={4.6}
          textAnchor="middle"
          dominantBaseline="central"
          className="svg-part"
        >
          {t.t}
        </text>
      ))}
      <rect x={0.2} y={0.2} width={w - 0.4} height={h - 0.4} fill="none" stroke="#ddd" strokeWidth={0.4} />
    </svg>
  );
}
