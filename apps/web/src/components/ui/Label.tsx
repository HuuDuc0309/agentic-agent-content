import * as React from "react";
import { cn } from "@/lib/utils";

export interface LabelProps extends React.LabelHTMLAttributes<HTMLLabelElement> {
  required?: boolean;
}

export const Label = React.forwardRef<HTMLLabelElement, LabelProps>(
  ({ className, children, required, ...props }, ref) => {
    return (
      <label
        ref={ref}
        className={cn("block text-xs font-medium text-slate-700 mb-1", className)}
        {...props}
      >
        {children}
        {required ? <span className="ml-0.5 text-rose-500">*</span> : null}
      </label>
    );
  },
);
Label.displayName = "Label";
