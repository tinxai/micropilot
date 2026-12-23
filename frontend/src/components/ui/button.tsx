import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary disabled:pointer-events-none disabled:opacity-40 cursor-pointer",
  {
    variants: {
      variant: {
        default: "bg-primary text-black hover:bg-primary/85",
        secondary: "bg-panel-2 text-foreground border border-border hover:bg-[#1b2531]",
        outline: "border border-border bg-transparent hover:bg-panel-2",
        ghost: "hover:bg-panel-2 text-muted hover:text-foreground",
        success: "bg-ok/90 text-black hover:bg-ok",
        destructive: "bg-bad/90 text-black hover:bg-bad",
        warn: "bg-warn/90 text-black hover:bg-warn",
      },
      size: { default: "h-10 px-4 text-[15px]", sm: "h-9 px-3.5 text-[14px]", xs: "h-8 px-2.5 text-[13px]", icon: "h-9 w-9 text-[15px]" },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);
export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> { asChild?: boolean }
export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(({ className, variant, size, asChild, ...props }, ref) => {
  const Comp = asChild ? Slot : "button";
  return <Comp ref={ref} className={cn(buttonVariants({ variant, size }), className)} {...props} />;
});
Button.displayName = "Button";
