import type { Therapy, TherapyPeriod } from "@/api/client";

export const THERAPY_PERIODS: Record<TherapyPeriod, [string, string]> = {
  hour: ["ora", "ore"],
  day: ["giorno", "giorni"],
  week: ["settimana", "settimane"],
  month: ["mese", "mesi"],
};

export function formatTherapyInterval(therapy: Pick<Therapy, "period_unit" | "period_length">): string {
  const [singular, plural] = THERAPY_PERIODS[therapy.period_unit];
  return therapy.period_length === 1 ? singular : `${therapy.period_length} ${plural}`;
}
