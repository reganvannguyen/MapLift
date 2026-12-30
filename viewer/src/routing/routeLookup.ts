import type { Position2D, VenueBundle } from "../types";
import { findShortestPath, type PathSearchOptions, type RoutingIndex } from "./astar";

export interface RouteWaypoint {
  index: number;
  pointM: Position2D;
  distanceFromStartM: number;
}

export type RouteResult =
  | {
      status: "ok";
      startFeatureId: string;
      endFeatureId: string;
      startNodeId: string;
      endNodeId: string;
      nodeIds: string[];
      pointsM: Position2D[];
      totalDistanceM: number;
      estimatedWalkSec: number;
      solveTimeMs: number;
      waypoints: RouteWaypoint[];
    }
  | {
      status: "same_location";
      featureId: string;
    }
  | {
      status: "exterior_only";
      exteriorFeatureId: string;
      otherFeatureId: string;
      whichEnd: "start" | "end";
      nearestEntranceId: string | null;
      message: string;
    }
  | {
      status: "unreachable";
      reason: string;
      solveTimeMs: number;
    };

function findFeaturePointM(bundle: VenueBundle, featureId: string): Position2D | null {
  const unit = bundle.unit.features.find((f) => f.properties.id === featureId);
  if (unit) return unit.properties.label_point;

  const opening = bundle.opening.features.find((f) => f.properties.id === featureId);
  if (opening) return opening.geometry.coordinates;

  const amenity = bundle.amenity.features.find((f) => f.properties.id === featureId);
  if (amenity) return amenity.geometry.coordinates;

  return null;
}

function findFeatureName(bundle: VenueBundle, featureId: string): string {
  const unit = bundle.unit.features.find((f) => f.properties.id === featureId);
  if (unit) return unit.properties.name ?? "this unit";

  const opening = bundle.opening.features.find((f) => f.properties.id === featureId);
  if (opening) return opening.properties.name ?? "this entrance";

  const amenity = bundle.amenity.features.find((f) => f.properties.id === featureId);
  if (amenity) return amenity.properties.name ?? amenity.properties.category;

  return featureId;
}

function findNearestEntranceId(
  pointM: Position2D | null,
  index: RoutingIndex,
): string | null {
  if (!pointM || index.entranceCoordsM.size === 0) {
    return index.entranceIds[0] ?? null;
  }
  let bestId: string | null = null;
  let bestDist = Infinity;
  for (const [entId, entPt] of index.entranceCoordsM.entries()) {
    const d = Math.hypot(entPt[0] - pointM[0], entPt[1] - pointM[1]);
    if (d < bestDist) {
      bestDist = d;
      bestId = entId;
    }
  }
  return bestId;
}

export function extractWaypoints(pointsM: Position2D[]): RouteWaypoint[] {
  if (pointsM.length === 0) return [];
  if (pointsM.length === 1) {
    return [{ index: 0, pointM: pointsM[0], distanceFromStartM: 0 }];
  }

  const cumDist: number[] = [0];
  for (let i = 1; i < pointsM.length; i += 1) {
    const prev = pointsM[i - 1];
    const cur = pointsM[i];
    cumDist.push(cumDist[i - 1] + Math.hypot(cur[0] - prev[0], cur[1] - prev[1]));
  }

  const waypoints: RouteWaypoint[] = [
    { index: 0, pointM: pointsM[0], distanceFromStartM: 0 },
  ];

  for (let i = 1; i < pointsM.length - 1; i += 1) {
    const a = pointsM[i - 1];
    const b = pointsM[i];
    const c = pointsM[i + 1];
    const v1x = b[0] - a[0];
    const v1y = b[1] - a[1];
    const v2x = c[0] - b[0];
    const v2y = c[1] - b[1];
    const l1 = Math.hypot(v1x, v1y);
    const l2 = Math.hypot(v2x, v2y);
    if (l1 < 0.5 || l2 < 0.5) continue;
    const cosTheta = Math.max(-1, Math.min(1, (v1x * v2x + v1y * v2y) / (l1 * l2)));
    const turnDeg = (Math.acos(cosTheta) * 180) / Math.PI;
    const lastDist = waypoints[waypoints.length - 1].distanceFromStartM;
    if (turnDeg >= 25 && cumDist[i] - lastDist >= 10) {
      waypoints.push({
        index: waypoints.length,
        pointM: b,
        distanceFromStartM: cumDist[i],
      });
    }
  }

  const lastIdx = pointsM.length - 1;
  waypoints.push({
    index: waypoints.length,
    pointM: pointsM[lastIdx],
    distanceFromStartM: cumDist[lastIdx],
  });
  return waypoints;
}

export function formatWalkDuration(seconds: number): string {
  if (seconds < 60) return "< 1 min";
  const mins = Math.round(seconds / 60);
  return `${mins} min`;
}

export function computeRoute(
  bundle: VenueBundle,
  index: RoutingIndex,
  startFeatureId: string,
  endFeatureId: string,
  options: PathSearchOptions = {},
): RouteResult {
  if (startFeatureId === endFeatureId) {
    return { status: "same_location", featureId: startFeatureId };
  }

  const startNodes = index.featureToNodeIds.get(startFeatureId) ?? [];
  const endNodes = index.featureToNodeIds.get(endFeatureId) ?? [];

  if (startNodes.length === 0) {
    const extPt = findFeaturePointM(bundle, startFeatureId);
    const extName = findFeatureName(bundle, startFeatureId);
    const nearestEntranceId = findNearestEntranceId(extPt, index);
    return {
      status: "exterior_only",
      exteriorFeatureId: startFeatureId,
      otherFeatureId: endFeatureId,
      whichEnd: "start",
      nearestEntranceId,
      message: `${extName} is accessed from outside the mall (no indoor hallway doorway).`,
    };
  }

  if (endNodes.length === 0) {
    const extPt = findFeaturePointM(bundle, endFeatureId);
    const extName = findFeatureName(bundle, endFeatureId);
    const nearestEntranceId = findNearestEntranceId(extPt, index);
    return {
      status: "exterior_only",
      exteriorFeatureId: endFeatureId,
      otherFeatureId: startFeatureId,
      whichEnd: "end",
      nearestEntranceId,
      message: `${extName} is accessed from outside the mall (no indoor hallway doorway).`,
    };
  }

  const raw = findShortestPath(index, startNodes, endNodes, options);
  if (!raw.found || !raw.startNodeId || !raw.endNodeId) {
    return {
      status: "unreachable",
      reason: "No connected indoor walking path was found between these locations.",
      solveTimeMs: raw.solveTimeMs,
    };
  }

  const pointsM: Position2D[] = raw.nodeIds.map((nid) => {
    const node = index.nodesById.get(nid)!;
    return [node.x, node.y];
  });
  const walkSpeed = Math.max(0.5, bundle.manifest.walking_speed_mps || 1.35);
  const estimatedWalkSec = Math.max(5, Math.round(raw.totalDistanceM / walkSpeed));

  return {
    status: "ok",
    startFeatureId,
    endFeatureId,
    startNodeId: raw.startNodeId,
    endNodeId: raw.endNodeId,
    nodeIds: raw.nodeIds,
    pointsM,
    totalDistanceM: raw.totalDistanceM,
    estimatedWalkSec,
    solveTimeMs: raw.solveTimeMs,
    waypoints: extractWaypoints(pointsM),
  };
}
