import { cn } from "@/lib/utils";
export const Card = ({ className, ...p }: React.HTMLAttributes<HTMLDivElement>) => <div className={cn("rounded-lg border border-border bg-panel-2/60", className)} {...p} />;
export const SectionTitle = ({ className, children, right }: { className?: string; children: React.ReactNode; right?: React.ReactNode }) => (
  <div className={cn("flex items-center justify-between px-3 pt-3 pb-1.5 text-[10px] font-bold uppercase tracking-[0.14em] text-muted", className)}><span>{children}</span>{right}</div>
);
export const Progress = ({ value, className, color = "bg-primary" }: { value: number; className?: string; color?: string }) => (
  <div className={cn("h-1.5 w-full overflow-hidden rounded bg-black/40", className)}><div className={cn("h-full rounded transition-all", color)} style={{ width: `${Math.max(0, Math.min(100, value))}%` }} /></div>
);
