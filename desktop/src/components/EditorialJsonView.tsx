import { Fragment, useMemo } from "react";

interface EditorialJsonViewProps {
  data: unknown;
  className?: string;
}

const JSON_TOKEN_REGEX =
  /("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(?:true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)/g;

function highlightJsonLine(line: string) {
  const parts: Array<{ text: string; cls?: string }> = [];
  let lastIndex = 0;

  for (const match of line.matchAll(JSON_TOKEN_REGEX)) {
    const idx = match.index ?? 0;
    if (idx > lastIndex) {
      parts.push({ text: line.slice(lastIndex, idx) });
    }
    const token = match[0];
    if (token.startsWith('"')) {
      if (match[2]) {
        // Object key (including trailing colon)
        const colonIdx = token.lastIndexOf(":");
        parts.push({
          text: token.slice(0, colonIdx),
          cls: "text-ink-secondary",
        });
        parts.push({
          text: token.slice(colonIdx),
          cls: "text-ink-muted",
        });
      } else {
        // String value
        parts.push({ text: token, cls: "text-status-ok" });
      }
    } else if (token === "true" || token === "false" || token === "null") {
      parts.push({ text: token, cls: "text-status-info" });
    } else {
      // Number
      parts.push({ text: token, cls: "text-accent" });
    }
    lastIndex = idx + token.length;
  }

  if (lastIndex < line.length) {
    parts.push({ text: line.slice(lastIndex) });
  }

  return parts;
}

/**
 * Lightweight JSON viewer with warm Dark Editorial syntax highlighting:
 * keys in warm stone (#9E9A91), strings in sage (#5E9E76),
 * numbers in terracotta (#D4824A), booleans/null in slate (#6B8CAE).
 */
export function EditorialJsonView({
  data,
  className = "",
}: EditorialJsonViewProps) {
  const formatted = useMemo(() => {
    if (typeof data === "string") return data;
    try {
      return JSON.stringify(data, null, 2);
    } catch {
      return String(data);
    }
  }, [data]);

  const lines = useMemo(() => formatted.split("\n"), [formatted]);

  return (
    <pre
      className={`overflow-x-auto rounded-[var(--radius-control)] border border-hairline bg-canvas p-3 font-mono text-[11px] leading-[1.6] text-ink-primary ${className}`}
    >
      {lines.map((line, i) => (
        <Fragment key={i}>
          {highlightJsonLine(line).map((part, j) =>
            part.cls ? (
              <span key={j} className={part.cls}>
                {part.text}
              </span>
            ) : (
              <Fragment key={j}>{part.text}</Fragment>
            ),
          )}
          {i < lines.length - 1 ? "\n" : null}
        </Fragment>
      ))}
    </pre>
  );
}
