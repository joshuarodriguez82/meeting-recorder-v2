import { useEffect, useRef } from "react";

/** When what had the focus goes away with a change of `on`, the control
 *  with this ref takes it. Otherwise the keyboard starts over at the top. */
export function useKeptFocus<T extends { focus: () => void }>(on: unknown) {
  const control = useRef<T>(null);
  const before = useRef(on);
  useEffect(() => {
    if (before.current === on) return;
    before.current = on;
    if (document.activeElement === document.body) control.current?.focus();
  }, [on]);
  return control;
}
