import type {
  GeoJSONMultiPolygon,
  GeoJSONPolygon,
  Position2D,
  VenueBundle,
} from "../types";
import type { RouteResult } from "./routeLookup";

export type TurnManeuver =
  | "start"
  | "straight"
  | "slight_left"
  | "slight_right"
  | "turn_left"
  | "turn_right"
  | "sharp_left"
  | "sharp_right"
  | "arrive";

export interface DirectionStep {
  index: number;
  maneuver: TurnManeuver;
  instruction: string;
  landmarkName: string | null;
  distanceM: number;
  cumulativeStartM: number;
  cumulativeEndM: number;
  segmentPointsM: Position2D[];
}

const DEFAULT_SIMPLIFY_TOLERANCE_M = 3.2;
const DEFAULT_LANDMARK_MAX_DIST_M = 22;
const KIOSK_DISTANCE_PENALTY_M = 3;
const END_STUB_MIN_M = 4;
const BETWEEN_TURNS_MIN_M = 5;

/**
 * Classifies the turn maneuver at `curr` coming from `prev` and heading to `next`.
 * Uses local-meter GeoJSON orientation (+X east, +Y north): cross > 0 is LEFT, < 0 is RIGHT.
 */
export function classifyTurn(
  prev: Position2D,
  curr: Position2D,
  next: Position2D,
): TurnManeuver {
  const v1x = curr[0] - prev[0];
  const v1y = curr[1] - prev[1];
  const v2x = next[0] - curr[0];
  const v2y = next[1] - curr[1];
  const l1 = Math.hypot(v1x, v1y);
  const l2 = Math.hypot(v2x, v2y);
  if (l1 < 1e-6 || l2 < 1e-6) {
    return "straight";
  }

  const dot = v1x * v2x + v1y * v2y;
  const cross = v1x * v2y - v1y * v2x;
  const angleDeg = (Math.abs(Math.atan2(cross, dot)) * 180) / Math.PI;

  if (angleDeg < 22) {
    return "straight";
  }
  const isLeft = cross > 0;
  if (angleDeg < 55) {
    return isLeft ? "slight_left" : "slight_right";
  }
  if (angleDeg < 130) {
    return isLeft ? "turn_left" : "turn_right";
  }
  return isLeft ? "sharp_left" : "sharp_right";
}

function pointToSegmentDistM(p: Position2D, a: Position2D, b: Position2D): number {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const lenSq = dx * dx + dy * dy;
  if (lenSq < 1e-9) {
    return Math.hypot(p[0] - a[0], p[1] - a[1]);
  }
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / lenSq));
  const projX = a[0] + t * dx;
  const projY = a[1] + t * dy;
  return Math.hypot(p[0] - projX, p[1] - projY);
}

/**
 * Index-preserving Douglas-Peucker simplification.
 * Always keeps index 0 and the last index so small kiosk sidesteps (2-3 m) are absorbed
 * when classifying turns without losing exact corridor coordinates for highlighting.
 */
export function simplifyRouteIndices(
  pointsM: Position2D[],
  toleranceM: number = DEFAULT_SIMPLIFY_TOLERANCE_M,
): number[] {
  const n = pointsM.length;
  if (n <= 2) {
    return n === 0 ? [] : n === 1 ? [0] : [0, 1];
  }

  const keep = new Uint8Array(n);
  keep[0] = 1;
  keep[n - 1] = 1;

  const stack: Array<[number, number]> = [[0, n - 1]];
  while (stack.length > 0) {
    const [startIdx, endIdx] = stack.pop()!;
    if (endIdx - startIdx <= 1) {
      continue;
    }
    const a = pointsM[startIdx];
    const b = pointsM[endIdx];
    let maxDist = -1;
    let splitIdx = -1;
    for (let i = startIdx + 1; i < endIdx; i += 1) {
      const d = pointToSegmentDistM(pointsM[i], a, b);
      if (d > maxDist) {
        maxDist = d;
        splitIdx = i;
      }
    }
    if (splitIdx !== -1 && maxDist > toleranceM) {
      keep[splitIdx] = 1;
      stack.push([startIdx, splitIdx]);
      stack.push([splitIdx, endIdx]);
    }
  }

  const indices: number[] = [];
  for (let i = 0; i < n; i += 1) {
    if (keep[i] === 1) {
      indices.push(i);
    }
  }
  return indices;
}

/**
 * Exact minimum Euclidean distance from a point to the exterior rings of a Polygon or MultiPolygon.
 */
export function pointToPolygonBoundaryDistM(
  pointM: Position2D,
  geom: GeoJSONPolygon | GeoJSONMultiPolygon,
): number {
  const polys: Position2D[][][] =
    geom.type === "Polygon" ? [geom.coordinates] : geom.coordinates;
  let best = Infinity;

  for (const rings of polys) {
    if (rings.length === 0) continue;
    const outer = rings[0];
    const len = outer.length;
    if (len === 0) continue;
    if (len === 1) {
      const d = Math.hypot(pointM[0] - outer[0][0], pointM[1] - outer[0][1]);
      if (d < best) best = d;
      continue;
    }
    for (let i = 0; i < len - 1; i += 1) {
      const d = pointToSegmentDistM(pointM, outer[i], outer[i + 1]);
      if (d < best) best = d;
    }
    // Close ring defensively if first != last.
    const first = outer[0];
    const last = outer[len - 1];
    if (first[0] !== last[0] || first[1] !== last[1]) {
      const d = pointToSegmentDistM(pointM, last, first);
      if (d < best) best = d;
    }
  }

  return best;
}

/**
 * Finds the nearest labeled non-excluded unit polygon boundary within `maxDistM`.
 * Applies a small 3 m preference for inline/anchor stores over free-standing kiosks.
 */
export function findNearestLandmark(
  pointM: Position2D,
  bundle: VenueBundle,
  excludeIds: Set<string>,
  maxDistM: number = DEFAULT_LANDMARK_MAX_DIST_M,
): string | null {
  let bestName: string | null = null;
  let bestScore = Infinity;

  for (const feat of bundle.unit.features) {
    const p = feat.properties;
    if (excludeIds.has(p.id)) continue;
    const trimmed = (p.name ?? "").replace(/\s+/g, " ").trim();
    if (!trimmed) continue;

    const dist = pointToPolygonBoundaryDistM(pointM, feat.geometry);
    if (dist > maxDistM) continue;

    const score = dist + (p.category === "kiosk" ? KIOSK_DISTANCE_PENALTY_M : 0);
    if (score < bestScore) {
      bestScore = score;
      bestName = trimmed;
    }
  }

  return bestName;
}

function formatTurnInstruction(maneuver: TurnManeuver, landmarkName: string | null): string {
  const base: Record<Exclude<TurnManeuver, "start" | "arrive">, string> = {
    straight: "Continue straight",
    slight_left: "Bear left",
    slight_right: "Bear right",
    turn_left: "Turn left",
    turn_right: "Turn right",
    sharp_left: "Sharp left",
    sharp_right: "Sharp right",
  };
  if (maneuver === "start") {
    return "Head out";
  }
  if (maneuver === "arrive") {
    return "Arrive";
  }
  const phrase = base[maneuver];
  return landmarkName ? `${phrase} near ${landmarkName}` : phrase;
}

/**
 * Generates deterministic, geometric landmark-aware turn-by-turn steps from an A* route.
 */
export function generateTurnByTurnSteps(
  bundle: VenueBundle,
  route: Extract<RouteResult, { status: "ok" }>,
  startName: string,
  endName: string,
): DirectionStep[] {
  const pts = route.pointsM;
  if (pts.length === 0) {
    return [];
  }
  if (pts.length === 1) {
    return [
      {
        index: 0,
        maneuver: "arrive",
        instruction: `Arrive at ${endName}`,
        landmarkName: endName,
        distanceM: 0,
        cumulativeStartM: 0,
        cumulativeEndM: 0,
        segmentPointsM: [pts[0]],
      },
    ];
  }

  const cumDist: number[] = [0];
  for (let i = 1; i < pts.length; i += 1) {
    cumDist.push(
      cumDist[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]),
    );
  }
  const totalDist = cumDist[pts.length - 1];
  const lastIdx = pts.length - 1;

  const kept = simplifyRouteIndices(pts, DEFAULT_SIMPLIFY_TOLERANCE_M);
  const turns: Array<{ pointIdx: number; maneuver: TurnManeuver }> = [];
  let lastAcceptedDist = 0;

  for (let k = 1; k < kept.length - 1; k += 1) {
    const prevIdx = kept[k - 1];
    const currIdx = kept[k];
    const nextIdx = kept[k + 1];
    const maneuver = classifyTurn(pts[prevIdx], pts[currIdx], pts[nextIdx]);
    if (maneuver === "straight") {
      continue;
    }

    const distFromStart = cumDist[currIdx];
    const distToEnd = totalDist - distFromStart;
    if (distFromStart < END_STUB_MIN_M || distToEnd < END_STUB_MIN_M) {
      continue;
    }
    if (turns.length > 0 && distFromStart - lastAcceptedDist < BETWEEN_TURNS_MIN_M) {
      continue;
    }

    turns.push({ pointIdx: currIdx, maneuver });
    lastAcceptedDist = distFromStart;
  }

  const excludeIds = new Set<string>([route.startFeatureId, route.endFeatureId]);
  const steps: DirectionStep[] = [];

  const firstEndIdx = turns.length > 0 ? turns[0].pointIdx : lastIdx;
  steps.push({
    index: 0,
    maneuver: "start",
    instruction:
      turns.length === 0
        ? `Head from ${startName} toward ${endName}`
        : `Head out from ${startName}`,
    landmarkName: null,
    distanceM: cumDist[firstEndIdx],
    cumulativeStartM: 0,
    cumulativeEndM: cumDist[firstEndIdx],
    segmentPointsM: pts.slice(0, firstEndIdx + 1),
  });

  for (let t = 0; t < turns.length; t += 1) {
    const segStartIdx = turns[t].pointIdx;
    const segEndIdx = t + 1 < turns.length ? turns[t + 1].pointIdx : lastIdx;
    const maneuver = turns[t].maneuver;
    const landmarkName = findNearestLandmark(pts[segStartIdx], bundle, excludeIds);

    steps.push({
      index: steps.length,
      maneuver,
      instruction: formatTurnInstruction(maneuver, landmarkName),
      landmarkName,
      distanceM: cumDist[segEndIdx] - cumDist[segStartIdx],
      cumulativeStartM: cumDist[segStartIdx],
      cumulativeEndM: cumDist[segEndIdx],
      segmentPointsM: pts.slice(segStartIdx, segEndIdx + 1),
    });
  }

  steps.push({
    index: steps.length,
    maneuver: "arrive",
    instruction: `Arrive at ${endName}`,
    landmarkName: endName,
    distanceM: 0,
    cumulativeStartM: totalDist,
    cumulativeEndM: totalDist,
    segmentPointsM: [pts[lastIdx]],
  });

  return steps;
}
