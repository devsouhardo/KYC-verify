import type { HTMLAttributes, ReactNode } from "react";

type Tone = "default" | "sage" | "lime" | "forest";

interface CardProps extends HTMLAttributes<HTMLDivElement> {
  tone?: Tone;
  children: ReactNode;
}

/** 24px rounded card with a soft diffuse shadow. Tones follow the colour bands. */
export function Card({ tone = "default", className = "", children, ...rest }: CardProps) {
  return (
    <div className={["card", `card--${tone}`, className].filter(Boolean).join(" ")} {...rest}>
      {children}
    </div>
  );
}
