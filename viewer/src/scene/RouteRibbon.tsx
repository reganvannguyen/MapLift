import { useFrame } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import type { Position2D } from "../types";
import { CORRIDOR_SLAB_HEIGHT } from "./features";
import { geoPointToWorld, type VenueTransform } from "./geometry";

interface RouteRibbonProps {
  pointsM: Position2D[];
  elevationM: number;
  transform: VenueTransform;
}

const ROUTE_LIFT_Y = 0.72;
const BEAD_COUNT = 10;
const CORNER_FILLET_M = 1.4;

/**
 * Builds a smooth corridor-safe curve using small clamped quadratic bezier corner fillets
 * so routes never overshoot 90-degree bends into adjacent store walls.
 */
function buildFilletedRouteCurve(pointsWorld: THREE.Vector3[]): THREE.CurvePath<THREE.Vector3> {
  const path = new THREE.CurvePath<THREE.Vector3>();
  if (pointsWorld.length < 2) {
    return path;
  }
  if (pointsWorld.length === 2) {
    path.add(new THREE.LineCurve3(pointsWorld[0], pointsWorld[1]));
    return path;
  }

  let cursor = pointsWorld[0].clone();

  for (let i = 1; i < pointsWorld.length - 1; i += 1) {
    const prev = pointsWorld[i - 1];
    const curr = pointsWorld[i];
    const next = pointsWorld[i + 1];

    const vIn = new THREE.Vector3().subVectors(curr, prev);
    const vOut = new THREE.Vector3().subVectors(next, curr);
    const lenIn = vIn.length();
    const lenOut = vOut.length();

    if (lenIn < 0.25 || lenOut < 0.25) {
      continue;
    }

    const r = Math.min(CORNER_FILLET_M, lenIn * 0.35, lenOut * 0.35);
    const dirIn = vIn.clone().normalize();
    const dirOut = vOut.clone().normalize();

    const pEntry = curr.clone().addScaledVector(dirIn, -r);
    const pExit = curr.clone().addScaledVector(dirOut, r);

    if (cursor.distanceTo(pEntry) > 0.05) {
      path.add(new THREE.LineCurve3(cursor, pEntry));
    }
    path.add(new THREE.QuadraticBezierCurve3(pEntry, curr.clone(), pExit));
    cursor = pExit;
  }

  const last = pointsWorld[pointsWorld.length - 1];
  if (cursor.distanceTo(last) > 0.05) {
    path.add(new THREE.LineCurve3(cursor, last.clone()));
  }

  return path;
}

export function RouteRibbon({ pointsM, elevationM, transform }: RouteRibbonProps) {
  const beadRefs = useRef<Array<THREE.Mesh | null>>([]);
  const endPinRef = useRef<THREE.Group | null>(null);
  const animOffsetRef = useRef(0);

  const { curve, coreGeom, glowGeom, startPos, endPos, totalLen } = useMemo(() => {
    const routeY = elevationM + CORRIDOR_SLAB_HEIGHT + ROUTE_LIFT_Y;
    const rawPts = pointsM.map(([x, y]) => {
      const [wx, wy, wz] = geoPointToWorld(x, y, routeY, transform);
      return new THREE.Vector3(wx, wy, wz);
    });

    // Deduplicate near-identical consecutive points.
    const pts: THREE.Vector3[] = [];
    for (const pt of rawPts) {
      if (pts.length === 0 || pt.distanceTo(pts[pts.length - 1]) > 0.05) {
        pts.push(pt);
      }
    }

    if (pts.length < 2) {
      return {
        curve: null,
        coreGeom: null,
        glowGeom: null,
        startPos: pts[0] ?? new THREE.Vector3(),
        endPos: pts[pts.length - 1] ?? new THREE.Vector3(),
        totalLen: 0,
      };
    }

    const builtCurve = buildFilletedRouteCurve(pts);
    const length = builtCurve.getLength();
    const tubularSegments = Math.max(24, Math.min(420, Math.round(length * 0.9)));

    return {
      curve: builtCurve,
      coreGeom: new THREE.TubeGeometry(builtCurve, tubularSegments, 0.62, 8, false),
      glowGeom: new THREE.TubeGeometry(builtCurve, tubularSegments, 1.45, 8, false),
      startPos: pts[0],
      endPos: pts[pts.length - 1],
      totalLen: length,
    };
  }, [pointsM, elevationM, transform]);

  useEffect(() => {
    return () => {
      coreGeom?.dispose();
      glowGeom?.dispose();
    };
  }, [coreGeom, glowGeom]);

  const tmpPt = useMemo(() => new THREE.Vector3(), []);

  useFrame((state, delta) => {
    if (!curve || totalLen <= 1) return;
    const speed = Math.max(0.05, Math.min(0.22, 24 / totalLen));
    animOffsetRef.current = (animOffsetRef.current + Math.min(delta, 0.05) * speed) % 1;

    for (let i = 0; i < BEAD_COUNT; i += 1) {
      const mesh = beadRefs.current[i];
      if (!mesh) continue;
      const u = (i / BEAD_COUNT + animOffsetRef.current) % 1;
      curve.getPointAt(u, tmpPt);
      mesh.position.set(tmpPt.x, tmpPt.y + 0.35, tmpPt.z);
    }

    if (endPinRef.current) {
      const bob = Math.sin(state.clock.elapsedTime * 3.2) * 0.65;
      endPinRef.current.position.set(endPos.x, endPos.y + bob, endPos.z);
    }
  });

  if (!curve || !coreGeom || !glowGeom) {
    return null;
  }

  return (
    <group name="maplift-active-route">
      {/* Soft outer glow */}
      <mesh geometry={glowGeom}>
        <meshBasicMaterial color="#0ea5e9" transparent opacity={0.28} depthWrite={false} />
      </mesh>

      {/* Crisp inner route core */}
      <mesh geometry={coreGeom}>
        <meshStandardMaterial
          color="#2563eb"
          emissive="#1d4ed8"
          emissiveIntensity={0.45}
          roughness={0.32}
        />
      </mesh>

      {/* Animated directional pulse beads */}
      {Array.from({ length: BEAD_COUNT }).map((_, idx) => (
        <mesh
          key={`bead-${idx}`}
          ref={(el) => {
            beadRefs.current[idx] = el;
          }}
        >
          <sphereGeometry args={[0.78, 10, 8]} />
          <meshBasicMaterial color="#e0f2fe" />
        </mesh>
      ))}

      {/* Start marker ring */}
      <group position={[startPos.x, startPos.y, startPos.z]}>
        <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.3, 0]}>
          <ringGeometry args={[1.6, 2.9, 24]} />
          <meshBasicMaterial color="#059669" side={THREE.DoubleSide} />
        </mesh>
        <mesh position={[0, 1.4, 0]}>
          <sphereGeometry args={[1.55, 16, 12]} />
          <meshStandardMaterial color="#10b981" emissive="#059669" emissiveIntensity={0.3} />
        </mesh>
      </group>

      {/* Destination floating pin */}
      <group ref={endPinRef} position={[endPos.x, endPos.y, endPos.z]}>
        <mesh position={[0, 4.2, 0]}>
          <cylinderGeometry args={[0.42, 0.42, 8.0, 12]} />
          <meshStandardMaterial color="#e11d48" roughness={0.32} />
        </mesh>
        <mesh position={[0, 9.2, 0]}>
          <octahedronGeometry args={[2.35, 0]} />
          <meshStandardMaterial color="#f43f5e" emissive="#e11d48" emissiveIntensity={0.32} />
        </mesh>
      </group>
    </group>
  );
}
