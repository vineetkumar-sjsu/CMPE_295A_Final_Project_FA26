import type { ButtonHTMLAttributes, ReactNode } from "react";
import { Link, type LinkProps } from "react-router";

/** Small shared UI primitives (Tailwind utility classes only). */

export type ButtonVariant = "primary" | "secondary" | "danger" | "ghost";

const BASE =
  "inline-flex items-center justify-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium " +
  "transition-colors disabled:cursor-not-allowed disabled:opacity-60";

const VARIANTS: Record<ButtonVariant, string> = {
  primary: "bg-blue-700 text-white shadow-sm shadow-blue-900/20 hover:bg-blue-800",
  secondary:
    "border border-gray-300 bg-white text-gray-900 shadow-xs hover:border-blue-300 hover:bg-blue-50",
  danger: "bg-red-700 text-white shadow-sm shadow-red-900/20 hover:bg-red-800",
  ghost: "text-blue-800 hover:bg-blue-100",
};

export function buttonClass(variant: ButtonVariant = "secondary", extra = ""): string {
  return `${BASE} ${VARIANTS[variant]} ${extra}`.trim();
}

export function Button({
  variant = "secondary",
  className = "",
  type = "button",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant }) {
  return <button type={type} className={buttonClass(variant, className)} {...props} />;
}

export function LinkButton({
  variant = "secondary",
  className = "",
  ...props
}: LinkProps & { variant?: ButtonVariant }) {
  return <Link className={buttonClass(variant, className)} {...props} />;
}

export type Tone = "gray" | "blue" | "green" | "amber" | "red" | "purple";

const TONES: Record<Tone, string> = {
  gray: "bg-gray-100 text-gray-800 ring-gray-300",
  blue: "bg-blue-50 text-blue-900 ring-blue-300",
  green: "bg-green-50 text-green-900 ring-green-300",
  amber: "bg-amber-50 text-amber-900 ring-amber-300",
  red: "bg-red-50 text-red-900 ring-red-300",
  purple: "bg-purple-50 text-purple-900 ring-purple-300",
};

export function Badge({
  tone = "gray",
  children,
  className = "",
}: {
  tone?: Tone;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[tone]} ${className}`}
    >
      {children}
    </span>
  );
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <p role="status" className="flex items-center gap-2 py-6 text-sm text-gray-700">
      <span
        aria-hidden="true"
        className="inline-block size-4 animate-spin rounded-full border-2 border-gray-300 border-t-blue-700"
      />
      {label}
    </p>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-[1.7rem] leading-tight font-bold text-gray-950">{title}</h1>
        {subtitle && <div className="mt-1 text-sm text-gray-700">{subtitle}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Card({
  children,
  className = "",
  as: As = "section",
  ...rest
}: {
  children: ReactNode;
  className?: string;
  as?: "section" | "div" | "article";
  "aria-labelledby"?: string;
  "aria-label"?: string;
}) {
  return (
    <As
      className={`rounded-xl border border-gray-200 bg-white p-4 shadow-[0_1px_3px_rgb(30_27_75/0.07)] ${className}`}
      {...rest}
    >
      {children}
    </As>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-xl border-2 border-dashed border-blue-200 bg-white/60 p-8 text-center text-sm text-gray-700">
      {children}
    </div>
  );
}

/** Labelled native select with consistent styling. */
export const inputClass =
  "block w-full rounded-lg border border-gray-400 bg-white px-3 py-2 text-sm text-gray-950 " +
  "placeholder:text-gray-500";
