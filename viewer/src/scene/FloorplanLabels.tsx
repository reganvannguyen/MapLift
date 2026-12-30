import { Html } from "@react-three/drei";
import { useFrame, useThree } from "@react-three/fiber";
import { useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { truncateLabel, type MapFeatureInfo } from "./features";

interface FloorplanLabelsProps {
  catalog: Map<string, MapFeatureInfo>;
  hoveredId: string | null;
  selectedId: string | null;
  startId: string | null;
  destinationId: string | null;
}

interface Rect {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

const MAX_VISIBLE_LABELS = 34;
const BOX_PAD_PX = 6;
const RECOMPUTE_INTERVAL_MS = 110;

function overlaps(a: Rect, b: Rect): boolean {
  return !(a.x1 < b.x0 || a.x0 > b.x1 || a.y1 < b.y0 || a.y0 > b.y1);
}

function sameIdList(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

function formatPillText(info: MapFeatureInfo, role: "start" | "destination" | "normal"): string {
  const base = truncateLabel(info.name, info.kind === "unit" && info.category === "anchor" ? 20 : 18);
  if (role === "start") return `START · ${base}`;
  if (role === "destination") return `END · ${base}`;
  return base;
}

export function FloorplanLabels({
  catalog,
  hoveredId,
  selectedId,
  startId,
  destinationId,
}: FloorplanLabelsProps) {
  const { camera, size } = useThree();
  const [visibleIds, setVisibleIds] = useState<string[]>([]);

  const sortedCandidates = useMemo(() => {
    const items = Array.from(catalog.values());
    items.sort((a, b) => {
      const tier = (item: MapFeatureInfo) => {
        if (item.kind === "unit" && item.category === "anchor") return 0;
        if (item.kind === "entrance" && item.hasDisplayName) return 1;
        if (item.kind === "amenity" && item.hasDisplayName) return 2;
        return 3;
      };
      const ta = tier(a);
      const tb = tier(b);
      if (ta !== tb) return ta - tb;
      return b.areaM2 - a.areaM2;
    });
    return items;
  }, [catalog]);

  const tmpVec = useMemo(() => new THREE.Vector3(), []);
  const lastCamPos = useRef(new THREE.Vector3(Infinity, Infinity, Infinity));
  const lastCamQuat = useRef(new THREE.Quaternion());
  const lastStateKey = useRef("");
  const lastComputeMs = useRef(0);
  const visibleRef = useRef<string[]>([]);

  useFrame(() => {
    const stateKey = `${hoveredId ?? ""}|${selectedId ?? ""}|${startId ?? ""}|${destinationId ?? ""}|${size.width}x${size.height}`;
    const stateChanged = stateKey !== lastStateKey.current;
    const now = performance.now();

    const posDelta = camera.position.distanceTo(lastCamPos.current);
    const quatDelta = 1 - Math.abs(camera.quaternion.dot(lastCamQuat.current));

    if (!stateChanged && posDelta < 3.5 && quatDelta < 0.002) {
      return;
    }
    if (!stateChanged && now - lastComputeMs.current < RECOMPUTE_INTERVAL_MS) {
      return;
    }

    lastCamPos.current.copy(camera.position);
    lastCamQuat.current.copy(camera.quaternion);
    lastStateKey.current = stateKey;
    lastComputeMs.current = now;

    const altitude = camera.position.y;
    const priorityIds: string[] = [];
    const pushUnique = (id: string | null) => {
      if (id && catalog.has(id) && !priorityIds.includes(id)) {
        priorityIds.push(id);
      }
    };
    pushUnique(startId);
    pushUnique(destinationId);
    pushUnique(selectedId);
    pushUnique(hoveredId);

    const prioritySet = new Set(priorityIds);
    const ordered: MapFeatureInfo[] = [];
    for (const pid of priorityIds) {
      const info = catalog.get(pid);
      if (info) ordered.push(info);
    }
    for (const item of sortedCandidates) {
      if (prioritySet.has(item.id) || !item.hasDisplayName) {
        continue;
      }
      ordered.push(item);
    }

    const placed: Rect[] = [];
    const nextVisible: string[] = [];

    for (const item of ordered) {
      if (nextVisible.length >= MAX_VISIBLE_LABELS && !prioritySet.has(item.id)) {
        break;
      }

      const isForced = prioritySet.has(item.id);
      if (!isForced) {
        if (altitude > 220) {
          const isBigAnchor = item.kind === "unit" && item.category === "anchor" && item.areaM2 >= 500;
          const isNamedEntrance = item.kind === "entrance" && item.hasDisplayName;
          if (!isBigAnchor && !isNamedEntrance) continue;
        } else if (altitude > 110) {
          const isMediumOrBig =
            item.kind === "unit" && (item.category === "anchor" || item.areaM2 >= 140);
          const isMarker = item.kind === "entrance" || item.kind === "amenity";
          if (!isMediumOrBig && !isMarker) continue;
        } else {
          const distToCam = Math.hypot(
            item.worldPos[0] - camera.position.x,
            item.worldPos[2] - camera.position.z,
          );
          if (distToCam > 240) continue;
        }
      }

      const anchorY = item.topHeightM + 2.4;
      tmpVec.set(item.worldPos[0], anchorY, item.worldPos[2]).project(camera);
      if (tmpVec.z < -1 || tmpVec.z > 1) {
        continue;
      }

      const sx = (tmpVec.x * 0.5 + 0.5) * size.width;
      const sy = (-tmpVec.y * 0.5 + 0.5) * size.height;
      if (!isForced && (sx < 38 || sx > size.width - 38 || sy < 44 || sy > size.height - 28)) {
        continue;
      }

      const role =
        item.id === startId ? "start" : item.id === destinationId ? "destination" : "normal";
      const label = formatPillText(item, role);
      const estW = Math.min(168, label.length * 6.5 + 20);
      const estH = 22;
      const rect: Rect = {
        x0: sx - estW * 0.5 - BOX_PAD_PX,
        y0: sy - estH * 0.5 - BOX_PAD_PX,
        x1: sx + estW * 0.5 + BOX_PAD_PX,
        y1: sy + estH * 0.5 + BOX_PAD_PX,
      };

      if (!isForced && placed.some((r) => overlaps(r, rect))) {
        continue;
      }

      placed.push(rect);
      nextVisible.push(item.id);
    }

    if (!sameIdList(visibleRef.current, nextVisible)) {
      visibleRef.current = nextVisible;
      setVisibleIds(nextVisible);
    }
  });

  return (
    <group name="maplift-labels">
      {visibleIds.map((id) => {
        const item = catalog.get(id);
        if (!item) return null;

        const isStart = id === startId;
        const isDest = id === destinationId;
        const isSelected = id === selectedId;
        const isHovered = id === hoveredId;

        const role = isStart ? "start" : isDest ? "destination" : "normal";
        const text = formatPillText(item, role);

        let pillClass =
          "whitespace-nowrap rounded-full border px-2 py-0.5 text-[10px] font-medium tracking-tight shadow-xs backdrop-blur-xs";
        if (isStart) {
          pillClass =
            "whitespace-nowrap rounded-full border border-emerald-700 bg-emerald-600 px-2.5 py-0.5 text-[10px] font-semibold tracking-tight text-white shadow-md";
        } else if (isDest) {
          pillClass =
            "whitespace-nowrap rounded-full border border-rose-700 bg-rose-600 px-2.5 py-0.5 text-[10px] font-semibold tracking-tight text-white shadow-md";
        } else if (isSelected) {
          pillClass =
            "whitespace-nowrap rounded-full border border-blue-700 bg-blue-600 px-2.5 py-0.5 text-[10px] font-semibold tracking-tight text-white shadow-md";
        } else if (isHovered) {
          pillClass =
            "whitespace-nowrap rounded-full border border-slate-700 bg-slate-900/95 px-2.5 py-0.5 text-[10px] font-semibold tracking-tight text-white shadow-md";
        } else if (item.kind === "unit" && item.category === "anchor") {
          pillClass =
            "whitespace-nowrap rounded-full border border-slate-300/90 bg-white/92 px-2.5 py-0.5 text-[11px] font-semibold tracking-tight text-slate-900 shadow-xs backdrop-blur-xs";
        } else if (item.kind === "entrance") {
          pillClass =
            "whitespace-nowrap rounded-full border border-sky-300 bg-sky-50/92 px-2 py-0.5 text-[10px] font-semibold tracking-tight text-sky-900 shadow-xs backdrop-blur-xs";
        } else if (item.kind === "amenity") {
          pillClass =
            "whitespace-nowrap rounded-full border border-amber-300/90 bg-amber-50/92 px-2 py-0.5 text-[10px] font-medium tracking-tight text-amber-950 shadow-xs backdrop-blur-xs";
        } else {
          pillClass =
            "whitespace-nowrap rounded-full border border-slate-300/80 bg-white/85 px-2 py-0.5 text-[10px] font-medium tracking-tight text-slate-700 shadow-xs backdrop-blur-xs";
        }

        const zIndex =
          isStart || isDest || isSelected
            ? [15, 10]
            : isHovered
              ? [12, 8]
              : item.category === "anchor"
                ? [8, 4]
                : [5, 0];

        return (
          <Html
            key={id}
            position={[item.worldPos[0], item.topHeightM + 2.4, item.worldPos[2]]}
            center
            style={{ pointerEvents: "none" }}
            zIndexRange={zIndex}
          >
            <span className={pillClass}>{text}</span>
          </Html>
        );
      })}
    </group>
  );
}
