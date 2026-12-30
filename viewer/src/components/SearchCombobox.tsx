import { useEffect, useMemo, useRef, useState } from "react";
import { formatCategoryLabel, type MapFeatureInfo } from "../scene";

interface SearchComboboxProps {
  placeholder: string;
  valueId: string | null;
  catalog: Map<string, MapFeatureInfo>;
  isActive?: boolean;
  autoFocus?: boolean;
  accentClass?: string;
  onFocus?: () => void;
  onBlur?: () => void;
  onPick: (id: string) => void;
  onClear?: () => void;
}

export function SearchCombobox({
  placeholder,
  valueId,
  catalog,
  isActive = false,
  autoFocus = false,
  accentClass,
  onFocus,
  onBlur,
  onPick,
  onClear,
}: SearchComboboxProps) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (autoFocus) {
      inputRef.current?.focus();
    }
  }, [autoFocus]);

  const selected = valueId ? (catalog.get(valueId) ?? null) : null;
  const displayValue = open ? query : (selected?.name ?? "");

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    const all = Array.from(catalog.values());
    const filtered = q
      ? all.filter((item) => {
          if (item.name.toLowerCase().includes(q)) return true;
          if (item.category.toLowerCase().includes(q)) return true;
          return item.aliases.some((a) => a.toLowerCase().includes(q));
        })
      : all.filter((item) => item.hasDisplayName);

    filtered.sort((a, b) => {
      const aStarts = q && a.name.toLowerCase().startsWith(q) ? 0 : 1;
      const bStarts = q && b.name.toLowerCase().startsWith(q) ? 0 : 1;
      if (aStarts !== bStarts) return aStarts - bStarts;
      const tier = (f: MapFeatureInfo) =>
        f.kind === "entrance" ? 0 : f.category === "anchor" ? 1 : f.kind === "amenity" ? 2 : 3;
      const ta = tier(a);
      const tb = tier(b);
      if (ta !== tb) return ta - tb;
      return b.areaM2 - a.areaM2;
    });
    return filtered.slice(0, 7);
  }, [catalog, query]);

  const commitPick = (id: string) => {
    onPick(id);
    setOpen(false);
    setQuery("");
    inputRef.current?.blur();
  };

  return (
    <div className="relative">
      <div
        className={`flex items-center gap-1.5 rounded-lg border bg-white/95 px-2.5 py-1.5 transition ${
          isActive ? "border-blue-500 ring-2 ring-blue-200" : "border-slate-300/90"
        }`}
      >
        {accentClass ? (
          <span className={`h-2 w-2 shrink-0 rounded-full ${accentClass}`} />
        ) : (
          <span className="shrink-0 text-xs leading-none text-slate-400" aria-hidden="true">
            ⌕
          </span>
        )}
        <input
          ref={inputRef}
          type="text"
          value={displayValue}
          placeholder={placeholder}
          onFocus={() => {
            setQuery(selected?.name ?? "");
            setOpen(true);
            onFocus?.();
          }}
          onBlur={() => {
            // Delay close so dropdown button clicks register cleanly.
            window.setTimeout(() => {
              setOpen(false);
              setQuery("");
              onBlur?.();
            }, 140);
          }}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && open && matches.length > 0) {
              e.preventDefault();
              commitPick(matches[0].id);
            }
          }}
          className="w-full min-w-0 bg-transparent text-[11px] font-medium text-slate-900 placeholder:text-slate-400 focus:outline-none"
        />
        {valueId && onClear && (
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              setQuery("");
              onClear();
            }}
            aria-label={`Clear ${placeholder}`}
            className="shrink-0 text-xs text-slate-400 hover:text-slate-700"
          >
            ×
          </button>
        )}
      </div>

      {open && matches.length > 0 && (
        <ul className="absolute right-0 left-0 z-30 mt-1 max-h-52 overflow-y-auto rounded-xl border border-slate-200 bg-white py-1 shadow-lg">
          {matches.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => commitPick(item.id)}
                className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-[11px] hover:bg-slate-100"
              >
                <span className="truncate font-medium text-slate-800">{item.name}</span>
                <span className="flex shrink-0 items-center gap-1">
                  {item.kind === "unit" && !item.hasIndoorOpening && (
                    <span className="rounded bg-amber-100 px-1 py-0.5 text-[9px] font-medium text-amber-800">
                      Ext
                    </span>
                  )}
                  <span className="text-[9px] text-slate-500">
                    {formatCategoryLabel(item.category)}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
