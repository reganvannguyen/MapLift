import type { DirectionStep, TurnManeuver } from "../routing";

interface DirectionsPanelProps {
  steps: DirectionStep[];
  activeStepIndex: number | null;
  onSelectStep: (step: DirectionStep) => void;
}

const MANEUVER_ICON: Record<TurnManeuver, string> = {
  start: "●",
  straight: "↑",
  slight_left: "↖",
  slight_right: "↗",
  turn_left: "←",
  turn_right: "→",
  sharp_left: "↰",
  sharp_right: "↱",
  arrive: "⚑",
};

function maneuverBadgeClass(maneuver: TurnManeuver, isActive: boolean): string {
  if (isActive) {
    return "bg-amber-200 text-amber-950";
  }
  if (maneuver === "start") {
    return "bg-emerald-100 text-emerald-700";
  }
  if (maneuver === "arrive") {
    return "bg-rose-100 text-rose-700";
  }
  return "bg-slate-100 text-slate-700";
}

function formatStepDistance(step: DirectionStep): string {
  if (step.maneuver === "arrive") {
    return "End";
  }
  if (step.distanceM < 1) {
    return "< 1 m";
  }
  return `${Math.round(step.distanceM)} m`;
}

export function DirectionsPanel({
  steps,
  activeStepIndex,
  onSelectStep,
}: DirectionsPanelProps) {
  if (steps.length === 0) {
    return null;
  }

  return (
    <ol className="max-h-48 space-y-1 overflow-y-auto pr-0.5" aria-label="Turn-by-turn directions">
      {steps.map((step) => {
        const isActive = activeStepIndex === step.index;
        return (
          <li key={step.index}>
            <button
              type="button"
              onClick={() => onSelectStep(step)}
              className={`flex w-full items-center gap-2 rounded-lg border px-2 py-1.5 text-left text-[10.5px] leading-snug transition ${
                isActive
                  ? "border-amber-300 bg-amber-50 text-amber-950 shadow-xs"
                  : "border-transparent bg-white/70 text-slate-700 hover:border-slate-200 hover:bg-white"
              }`}
            >
              <span
                className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-md text-[11px] font-bold ${maneuverBadgeClass(step.maneuver, isActive)}`}
                aria-hidden="true"
              >
                {MANEUVER_ICON[step.maneuver]}
              </span>
              <span className="min-w-0 flex-1 font-medium">{step.instruction}</span>
              <span
                className={`shrink-0 font-mono text-[9.5px] ${
                  isActive ? "text-amber-800" : "text-slate-500"
                }`}
              >
                {formatStepDistance(step)}
              </span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}
