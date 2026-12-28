import StatusIndicator, {
  type StatusIndicatorProps,
} from "@cloudscape-design/components/status-indicator";

/** A status in a sentence. Cloudscape's own breaks words anywhere. */
export function Status(props: StatusIndicatorProps) {
  return <span className="keep-words"><StatusIndicator {...props} /></span>;
}
