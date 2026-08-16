import type { InputHTMLAttributes } from "react";

interface FieldProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  hint?: string;
  error?: string;
}

export function Field({ label, hint, error, id, className = "", ...rest }: FieldProps) {
  const fid = id ?? `f-${label.replace(/\s+/g, "-").toLowerCase()}`;
  const describedBy = error ? `${fid}-e` : hint ? `${fid}-h` : undefined;
  return (
    <div className={["field", error ? "field--error" : "", className].filter(Boolean).join(" ")}>
      <label className="field__label" htmlFor={fid}>
        {label}
      </label>
      <input
        id={fid}
        className="field__input"
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        {...rest}
      />
      {error ? (
        <p id={`${fid}-e`} className="field__error" role="alert">
          {error}
        </p>
      ) : hint ? (
        <p id={`${fid}-h`} className="field__hint">
          {hint}
        </p>
      ) : null}
    </div>
  );
}
