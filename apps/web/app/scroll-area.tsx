import type { ReactNode } from "react";

export function focusLinkedSection(node: HTMLElement | null) {
  if (node && window.location.hash === `#${node.id}`) node.focus();
}

export function ScrollArea({ label, children }: { label: string; children: ReactNode }) {
  return (
    // biome-ignore lint/a11y/noNoninteractiveTabindex: Overflowing tables require a keyboard focus target, verified by browser tests.
    <section className="table-scroll" tabIndex={0} aria-label={label}>
      {children}
    </section>
  );
}
