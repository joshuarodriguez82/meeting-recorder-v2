import SpaceBetween from "@cloudscape-design/components/space-between";
import { CopyButton } from "@/components/common/copy-button";
import { Prose } from "@/components/common/prose";

export function TextTab({ text }: { text: string | null }) {
  return (
    <SpaceBetween size="s">
      <CopyButton text={text ?? ""} />
      <Prose markdown={text ?? ""} />
    </SpaceBetween>
  );
}
