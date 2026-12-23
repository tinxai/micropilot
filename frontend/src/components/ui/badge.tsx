import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva("inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide border", {
  variants: {
    variant: {
      default: "border-border bg-panel-2 text-muted",
      ok: "border-ok/40 bg-ok/10 text-ok",
      warn: "border-warn/40 bg-warn/10 text-warn",
      bad: "border-bad/40 bg-bad/10 text-bad",
      info: "border-info/40 bg-info/10 text-info",
      primary: "border-primary/40 bg-primary/10 text-primary",
      violet: "border-violet/40 bg-violet/10 text-violet",
    },
  },
  defaultVariants: { variant: "default" },
});
export function Badge({ className, variant, ...props }: React.HTMLAttributes<HTMLSpanElement> & VariantProps<typeof badgeVariants>) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}
