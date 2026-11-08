import type { Pricing } from "../api/types";

const numberFormat = new Intl.NumberFormat("en-US");

export function formatNumber(n: number): string {
  return numberFormat.format(n);
}

/** Integer cents → "$0.05", "$19" (whole dollars drop the decimals), "$1,234.50". */
export function formatCents(cents: number): string {
  const negative = cents < 0;
  const abs = Math.abs(Math.round(cents));
  const dollars = Math.floor(abs / 100);
  const rest = abs % 100;
  const text =
    rest === 0
      ? `$${formatNumber(dollars)}`
      : `$${formatNumber(dollars)}.${String(rest).padStart(2, "0")}`;
  return negative ? `-${text}` : text;
}

/** LLM cost in micro-dollars → "$0.0012" (4 decimals, docs/plan/08 §3.5). */
export function formatMicros(micros: number): string {
  return `$${(micros / 1_000_000).toFixed(4)}`;
}

/** "Free", "$0.05 / run", "$19 / month" (08 §3.1). */
export function formatPricing(pricing: Pricing | null | undefined): string {
  if (!pricing || pricing.model === "free") return "Free";
  const price = formatCents(pricing.price_cents);
  return pricing.model === "per_run" ? `${price} / run` : `${price} / month`;
}

/** Seconds → "45s", "3m 05s", "2h 10m", "2d 4h". */
export function formatDuration(totalSeconds: number): string {
  const s = Math.max(0, Math.round(totalSeconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ${String(m % 60).padStart(2, "0")}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

/** Seconds between two ISO timestamps (end defaults to `now`). */
export function secondsBetween(startIso: string, endIso: string | null, now = Date.now()): number {
  const start = new Date(startIso).getTime();
  const end = endIso ? new Date(endIso).getTime() : now;
  return (end - start) / 1000;
}

/** Deadline countdown text: "Expires in 3h 10m" / "Expired". */
export function formatCountdown(deadlineIso: string, now = Date.now()): string {
  const remaining = (new Date(deadlineIso).getTime() - now) / 1000;
  if (remaining <= 0) return "Expired";
  return `Expires in ${formatDuration(remaining)}`;
}

export function capitalize(s: string): string {
  return s ? s[0]!.toUpperCase() + s.slice(1) : s;
}

/** "waiting_input" → "Waiting input", "ready_to_use" → "Ready to use". */
export function humanize(s: string): string {
  return capitalize(s.replaceAll("_", " "));
}

export const MODE_LABELS: Record<string, string> = {
  ready_to_use: "Ready to use",
  configurable: "Configurable",
};

export function modeLabel(mode: string): string {
  return MODE_LABELS[mode] ?? humanize(mode);
}
