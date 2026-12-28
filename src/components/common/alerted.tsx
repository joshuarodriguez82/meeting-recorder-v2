import type { ReactNode } from "react";
import Alert from "@cloudscape-design/components/alert";

/** Something that went wrong, read out at once. Cloudscape's own is not. */
export function Alerted({ header, children, type = "error" }: {
  header: ReactNode;
  children?: ReactNode;
  type?: "error" | "warning";
}) {
  return <div role="alert"><Alert type={type} header={header}>{children}</Alert></div>;
}
