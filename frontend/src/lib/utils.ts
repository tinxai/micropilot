import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
export function cn(...inputs: ClassValue[]) { return twMerge(clsx(inputs)); }
export const fmt = (v: unknown, d = 2) => (typeof v === "number" && isFinite(v) ? v.toFixed(d) : v == null ? "—" : String(v));
export const timeStr = (ts: number) => new Date(ts * 1000).toLocaleTimeString([], { hour12: false });

export const doseUnit = (ins?: { dose_unit?: string } | null) => (!ins?.dose_unit ? "%·s" : ins.dose_unit.startsWith("e-") ? "e⁻/nm²" : ins.dose_unit.startsWith("mJ") ? "mJ" : ins.dose_unit);
