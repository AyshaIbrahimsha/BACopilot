"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useTheme } from "./theme";

// The API emits dark-theme node colours (classDef ...). In light mode swap them for light equivalents,
// keeping the same meaning: orange = business requirement, outlined = functional, green = story/covered, red = gap.
const LIGHT_NODE_COLOURS: [string, string][] = [
  ["fill:#1f1f23,color:#f2f2f4", "fill:#fff4ec,color:#17171b"],
  ["fill:#12261b,color:#f2f2f4", "fill:#e7f7ef,color:#17171b"],
  ["fill:#3b1219,color:#f2f2f4", "fill:#fdecef,color:#17171b"],
];

function forTheme(chart: string, theme: "light" | "dark"): string {
  if (theme === "dark") return chart;
  return LIGHT_NODE_COLOURS.reduce((c, [dark, light]) => c.replaceAll(dark, light), chart);
}

export function Mermaid({ chart }: { chart: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId().replace(/:/g, "");
  const [error, setError] = useState<string | null>(null);
  const { resolved } = useTheme();

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const mermaid = (await import("mermaid")).default;
      const light = resolved === "light";
      // strict: labels come from requirement text; never allow HTML/script in rendered SVG.
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        theme: light ? "default" : "dark",
        themeVariables: light
          ? { primaryColor: "#ffffff", primaryBorderColor: "#f2650a", lineColor: "#55555f", fontFamily: "inherit" }
          : { primaryColor: "#1f1f23", primaryBorderColor: "#ff7a1f", lineColor: "#a6a6ae", fontFamily: "inherit" },
        flowchart: { htmlLabels: false },
      });
      try {
        // Unique id per render so switching theme never reuses a stale SVG.
        const { svg } = await mermaid.render(`m${id}${resolved}`, forTheme(chart, resolved));
        if (!cancelled && ref.current) ref.current.innerHTML = svg;
        setError(null);
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Diagram render failed");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [chart, id, resolved]);

  return (
    <div>
      {error && <p className="mb-2 text-sm text-rose-600">{error}</p>}
      <div ref={ref} className="overflow-auto [&_svg]:max-w-none" />
    </div>
  );
}
