import * as THREE from "three";
import type {
  GeoJSONMultiPolygon,
  GeoJSONPolygon,
  Position2D,
} from "../types";

export interface VenueTransform {
  centerX: number;
  centerY: number;
  widthM: number;
  depthM: number;
  maxSpanM: number;
}

export function computeVenueTransform(
  boundsM: [number, number, number, number],
): VenueTransform {
  const [minX, minY, maxX, maxY] = boundsM;
  const widthM = Math.max(1, maxX - minX);
  const depthM = Math.max(1, maxY - minY);
  return {
    centerX: (minX + maxX) * 0.5,
    centerY: (minY + maxY) * 0.5,
    widthM,
    depthM,
    maxSpanM: Math.max(widthM, depthM),
  };
}

/**
 * Convert a local-meter map coordinate (+X east, +Y north) to Three.js world space
 * (+X east, +Y up, -Z north) centered around the venue bounds.
 */
export function geoPointToWorld(
  xM: number,
  yM: number,
  elevationY: number,
  tf: VenueTransform,
): [number, number, number] {
  return [xM - tf.centerX, elevationY, -(yM - tf.centerY)];
}

function appendRingToPath(path: THREE.Path | THREE.Shape, ring: Position2D[], tf: VenueTransform) {
  if (ring.length < 3) {
    return false;
  }
  const [x0, y0] = ring[0];
  path.moveTo(x0 - tf.centerX, y0 - tf.centerY);
  for (let i = 1; i < ring.length; i += 1) {
    const [x, y] = ring[i];
    path.lineTo(x - tf.centerX, y - tf.centerY);
  }
  path.closePath();
  return true;
}

/**
 * Convert a GeoJSON polygon ring array (outer ring + optional hole rings) into a THREE.Shape
 * in local centered meters. Meshes using this shape should sit inside a group rotated by
 * `[-Math.PI / 2, 0, 0]` so +Y north maps to -Z north and extrusion depth maps to +Y height.
 */
export function polygonCoordsToShape(
  rings: Position2D[][],
  tf: VenueTransform,
): THREE.Shape | null {
  if (rings.length === 0 || rings[0].length < 3) {
    return null;
  }
  const shape = new THREE.Shape();
  if (!appendRingToPath(shape, rings[0], tf)) {
    return null;
  }

  for (let h = 1; h < rings.length; h += 1) {
    const holeRing = rings[h];
    if (holeRing.length < 3) {
      continue;
    }
    const holePath = new THREE.Path();
    if (appendRingToPath(holePath, holeRing, tf)) {
      shape.holes.push(holePath);
    }
  }
  return shape;
}

export function buildExtrudedPolygonalGeometries(
  geom: GeoJSONPolygon | GeoJSONMultiPolygon,
  depth: number,
  tf: VenueTransform,
): THREE.ExtrudeGeometry[] {
  const polygonList: Position2D[][][] =
    geom.type === "Polygon" ? [geom.coordinates] : geom.coordinates;

  const out: THREE.ExtrudeGeometry[] = [];
  for (const rings of polygonList) {
    const shape = polygonCoordsToShape(rings, tf);
    if (!shape) {
      continue;
    }
    out.push(
      new THREE.ExtrudeGeometry(shape, {
        depth,
        bevelEnabled: false,
        curveSegments: 1,
      }),
    );
  }
  return out;
}

export function buildEdgesGeometry(
  geometry: THREE.BufferGeometry,
  thresholdAngle = 25,
): THREE.EdgesGeometry {
  return new THREE.EdgesGeometry(geometry, thresholdAngle);
}
