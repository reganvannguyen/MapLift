import type {
  GeoJSONMultiPolygon,
  GeoJSONPolygon,
  Position2D,
  VenueBundle,
} from "../types";
import { geoPointToWorld, type VenueTransform } from "./geometry";

export const VISUAL_HEIGHT_SCALE = 2.8;
export const CORRIDOR_SLAB_HEIGHT = 0.14;
export const BUILDING_SLAB_DEPTH = 1.2;
export const ENTRANCE_MARKER_TOP_Y = 15.2;
export const AMENITY_MARKER_TOP_Y = 7.6;

export type SelectableKind = "unit" | "entrance" | "amenity";

export interface MapFeatureInfo {
  id: string;
  kind: SelectableKind;
  name: string;
  hasDisplayName: boolean;
  category: string;
  levelId: string;
  shortLevelName: string;
  ordinal: number;
  pointM: Position2D;
  worldPos: [number, number, number];
  areaM2: number;
  spanM: number;
  topHeightM: number;
  hasIndoorOpening: boolean;
}

function ringAreaAbs(ring: Position2D[]): number {
  if (ring.length < 3) {
    return 0;
  }
  let sum = 0;
  for (let i = 0; i < ring.length - 1; i += 1) {
    const [x1, y1] = ring[i];
    const [x2, y2] = ring[i + 1];
    sum += x1 * y2 - x2 * y1;
  }
  // Handle unclosed ring defensively.
  const [xl, yl] = ring[ring.length - 1];
  const [x0, y0] = ring[0];
  sum += xl * y0 - x0 * yl;
  return Math.abs(sum) * 0.5;
}

function polygonStats(geom: GeoJSONPolygon | GeoJSONMultiPolygon): {
  areaM2: number;
  spanM: number;
} {
  const polys: Position2D[][][] =
    geom.type === "Polygon" ? [geom.coordinates] : geom.coordinates;
  let totalArea = 0;
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const rings of polys) {
    if (rings.length === 0) {
      continue;
    }
    const outer = rings[0];
    let area = ringAreaAbs(outer);
    for (let h = 1; h < rings.length; h += 1) {
      area -= ringAreaAbs(rings[h]);
    }
    totalArea += Math.max(0, area);
    for (const [x, y] of outer) {
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
    }
  }

  const spanM =
    Number.isFinite(minX) && Number.isFinite(maxX)
      ? Math.max(1, maxX - minX, maxY - minY)
      : 10;
  return { areaM2: totalArea, spanM };
}

export function formatCategoryLabel(category: string): string {
  if (!category || category === "unknown") {
    return "Amenity";
  }
  return category
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1).toLowerCase())
    .join(" ");
}

export function truncateLabel(text: string, maxLen = 22): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) {
    return clean;
  }
  return `${clean.slice(0, maxLen - 1).trimEnd()}…`;
}

export function buildFeatureCatalog(
  bundle: VenueBundle,
  transform: VenueTransform,
): Map<string, MapFeatureInfo> {
  const catalog = new Map<string, MapFeatureInfo>();

  const elevationMap = new Map<string, number>();
  const shortNameMap = new Map<string, string>();
  for (const lv of bundle.manifest.levels) {
    elevationMap.set(lv.id, lv.elevation_m);
    shortNameMap.set(lv.id, lv.short_name);
  }

  const unitsWithOpenings = new Set<string>();
  for (const feat of bundle.opening.features) {
    if (feat.properties.unit_id) {
      unitsWithOpenings.add(feat.properties.unit_id);
    }
  }

  for (const feat of bundle.unit.features) {
    const p = feat.properties;
    const elev = elevationMap.get(p.level_id) ?? 0;
    const baseHeight = Math.max(0.5, p.height_m || 3.2);
    const visualHeight = baseHeight * VISUAL_HEIGHT_SCALE;
    const topHeightM = elev + CORRIDOR_SLAB_HEIGHT + visualHeight;
    const { areaM2, spanM } = polygonStats(feat.geometry);
    const [lx, ly] = p.label_point;
    const trimmedName = (p.name ?? "").replace(/\s+/g, " ").trim();

    catalog.set(p.id, {
      id: p.id,
      kind: "unit",
      name: trimmedName || `Unnamed ${formatCategoryLabel(p.category)}`,
      hasDisplayName: trimmedName.length > 0,
      category: p.category,
      levelId: p.level_id,
      shortLevelName: shortNameMap.get(p.level_id) ?? "L1",
      ordinal: p.ordinal,
      pointM: [lx, ly],
      worldPos: geoPointToWorld(lx, ly, topHeightM, transform),
      areaM2,
      spanM,
      topHeightM,
      hasIndoorOpening: unitsWithOpenings.has(p.id),
    });
  }

  for (const feat of bundle.opening.features) {
    const p = feat.properties;
    if (p.category !== "entrance") {
      continue;
    }
    const elev = elevationMap.get(p.level_id) ?? 0;
    const [x, y] = feat.geometry.coordinates;
    const topHeightM = elev + CORRIDOR_SLAB_HEIGHT + ENTRANCE_MARKER_TOP_Y;
    const trimmedName = (p.name ?? "").replace(/\s+/g, " ").trim();

    catalog.set(p.id, {
      id: p.id,
      kind: "entrance",
      name: trimmedName || "Entrance",
      hasDisplayName: trimmedName.length > 0,
      category: "entrance",
      levelId: p.level_id,
      shortLevelName: shortNameMap.get(p.level_id) ?? "L1",
      ordinal: p.ordinal,
      pointM: [x, y],
      worldPos: geoPointToWorld(x, y, elev + CORRIDOR_SLAB_HEIGHT, transform),
      areaM2: 0,
      spanM: 16,
      topHeightM,
      hasIndoorOpening: true,
    });
  }

  for (const feat of bundle.amenity.features) {
    const p = feat.properties;
    const elev = elevationMap.get(p.level_id) ?? 0;
    const [x, y] = feat.geometry.coordinates;
    const topHeightM = elev + CORRIDOR_SLAB_HEIGHT + AMENITY_MARKER_TOP_Y;
    const trimmedName = (p.name ?? "").replace(/\s+/g, " ").trim();

    catalog.set(p.id, {
      id: p.id,
      kind: "amenity",
      name: trimmedName || formatCategoryLabel(p.category),
      hasDisplayName: trimmedName.length > 0 || (p.category !== "" && p.category !== "unknown"),
      category: p.category,
      levelId: p.level_id,
      shortLevelName: shortNameMap.get(p.level_id) ?? "L1",
      ordinal: p.ordinal,
      pointM: [x, y],
      worldPos: geoPointToWorld(x, y, elev + CORRIDOR_SLAB_HEIGHT, transform),
      areaM2: 0,
      spanM: 12,
      topHeightM,
      hasIndoorOpening: true,
    });
  }

  return catalog;
}
