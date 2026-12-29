import { useMemo } from "react";
import type { ViewerUrlParams } from "../types";

const DEFAULT_VENUE = "orchard-park";
const VENUE_SLUG_RE = /^[a-z0-9][a-z0-9-_]*$/;

export function parseViewerUrlParams(search: string): ViewerUrlParams {
  const params = new URLSearchParams(search);
  const rawVenue = params.get("venue")?.trim().toLowerCase() ?? "";
  const venue = VENUE_SLUG_RE.test(rawVenue) ? rawVenue : DEFAULT_VENUE;
  const from = params.get("from")?.trim() || null;
  const to = params.get("to")?.trim() || null;
  const embed = params.get("embed") === "1" || params.get("embed") === "true";

  return { venue, from, to, embed };
}

export function useViewerParams(): ViewerUrlParams {
  return useMemo(() => {
    if (typeof window === "undefined") {
      return { venue: DEFAULT_VENUE, from: null, to: null, embed: false };
    }
    return parseViewerUrlParams(window.location.search);
  }, []);
}
