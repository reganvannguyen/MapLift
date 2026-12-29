import { useCallback, useEffect, useState } from "react";
import type {
  AmenityCollection,
  BuildingCollection,
  LevelCollection,
  OpeningCollection,
  RoutingGraph,
  UnitCollection,
  VenueBundle,
  VenueCollection,
  VenueManifest,
} from "../types";

export interface UseVenueBundleResult {
  status: "loading" | "ready" | "error";
  bundle: VenueBundle | null;
  error: string | null;
  reload: () => void;
}

async function fetchJson<T>(url: string, signal: AbortSignal, label: string): Promise<T> {
  const res = await fetch(url, { signal });
  if (!res.ok) {
    throw new Error(`Failed to load ${label} (${res.status} ${res.statusText})`);
  }
  return (await res.json()) as T;
}

function assertValidManifest(raw: unknown, venue: string): VenueManifest {
  if (!raw || typeof raw !== "object") {
    throw new Error(`Invalid manifest.json for venue "${venue}"`);
  }
  const m = raw as Partial<VenueManifest>;
  if (
    typeof m.venue_id !== "string" ||
    !Array.isArray(m.bounds_m) ||
    m.bounds_m.length !== 4 ||
    !m.files ||
    typeof m.files !== "object"
  ) {
    throw new Error(`manifest.json for venue "${venue}" is missing required fields`);
  }
  return m as VenueManifest;
}

export function useVenueBundle(venue: string): UseVenueBundleResult {
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [bundle, setBundle] = useState<VenueBundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  const reload = useCallback(() => {
    setAttempt((prev) => prev + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const baseUrl = `./${encodeURIComponent(venue)}`;

    setStatus("loading");
    setError(null);

    async function load() {
      const manifestRaw = await fetchJson<unknown>(
        `${baseUrl}/manifest.json`,
        controller.signal,
        `${venue}/manifest.json`,
      );
      const manifest = assertValidManifest(manifestRaw, venue);
      const f = manifest.files;

      const [
        venueFc,
        buildingFc,
        levelFc,
        unitFc,
        openingFc,
        amenityFc,
        routingGraph,
      ] = await Promise.all([
        fetchJson<VenueCollection>(`${baseUrl}/${f.venue}`, controller.signal, f.venue),
        fetchJson<BuildingCollection>(`${baseUrl}/${f.building}`, controller.signal, f.building),
        fetchJson<LevelCollection>(`${baseUrl}/${f.level}`, controller.signal, f.level),
        fetchJson<UnitCollection>(`${baseUrl}/${f.unit}`, controller.signal, f.unit),
        fetchJson<OpeningCollection>(`${baseUrl}/${f.opening}`, controller.signal, f.opening),
        fetchJson<AmenityCollection>(`${baseUrl}/${f.amenity}`, controller.signal, f.amenity),
        fetchJson<RoutingGraph>(`${baseUrl}/${f.routing_graph}`, controller.signal, f.routing_graph),
      ]);

      if (!controller.signal.aborted) {
        setBundle({
          manifest,
          venue: venueFc,
          building: buildingFc,
          level: levelFc,
          unit: unitFc,
          opening: openingFc,
          amenity: amenityFc,
          routingGraph,
        });
        setStatus("ready");
      }
    }

    load().catch((err: unknown) => {
      if (controller.signal.aborted) {
        return;
      }
      const message =
        err instanceof Error ? err.message : `Unable to load spatial bundle for "${venue}"`;
      setBundle(null);
      setError(message);
      setStatus("error");
    });

    return () => controller.abort();
  }, [venue, attempt]);

  return { status, bundle, error, reload };
}
