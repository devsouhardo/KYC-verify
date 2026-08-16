import type { CSSProperties, ReactNode } from "react";
import s from "./dashboard.module.css";

type Tone = "default" | "sage" | "forest" | "lime" | "plain";

const TONE: Record<Tone, string> = {
  default: "",
  sage: s.cellSage,
  forest: s.cellForest,
  lime: s.cellLime,
  plain: s.cellPlain,
};

/** 12-column bento grid (6-col on tablet, 2-col on mobile). */
export function Bento({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`${s.bento} ${className}`}>{children}</div>;
}

/** One bento cell. `span`/`row` are in 12-col / row units on desktop. */
export function Cell({
  span = 4,
  row = 1,
  tone = "default",
  title,
  hint,
  action,
  children,
  className = "",
  ...rest
}: {
  span?: number;
  row?: number;
  tone?: Tone;
  title?: ReactNode;
  hint?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
} & Omit<React.HTMLAttributes<HTMLDivElement>, "title">) {
  const style = { "--span": span, "--row": row } as CSSProperties;
  return (
    <section className={`${s.cell} ${TONE[tone]} ${className}`} style={style} {...rest}>
      {title ? (
        <header className={s.cellHead}>
          <h2 className={s.cellTitle}>{title}</h2>
          {action ?? (hint ? <span className={`t-caption ${s.cellHint}`}>{hint}</span> : null)}
        </header>
      ) : null}
      {children}
    </section>
  );
}
