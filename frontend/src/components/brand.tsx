import clsx from "clsx";

/**
 * Avenza wordmark. Rendered as type so it stays crisp and themeable.
 * To use an official logo file instead, drop it at public/avenza-logo.svg and swap this for
 * <img src="/avenza-logo.svg" alt="avenza" className="h-6" />.
 */
export function AvenzaWordmark({ className }: { className?: string }) {
  return (
    <span
      aria-label="avenza"
      className={clsx("font-display text-[28px] font-black leading-none tracking-tight text-accent lowercase", className)}
    >
      avenza
    </span>
  );
}

/** Two-line product mark in the "Retrofit Studio" style: heavy rounded type with one accent letter. */
export function ProductWordmark() {
  return (
    <span className="font-display text-[26px] font-black leading-[1.05] text-fg">
      <span className="block">BA</span>
      <span className="block">
        Copil<span className="text-accent">o</span>t
      </span>
    </span>
  );
}

export function PoweredByAvenza() {
  return (
    <span className="flex items-center gap-2.5">
      <span className="text-[15px] leading-tight text-muted">
        Powered
        <br />
        by
      </span>
      <AvenzaWordmark />
    </span>
  );
}
