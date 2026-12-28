"use client";

import { useEffect, useRef, useState } from "react";
import Button from "@cloudscape-design/components/button";
import { copyText } from "@/lib/clipboard";
import { toast } from "@/lib/notify";

/** Copies `text`. With `icon`, `label` is only read out. */
export function CopyButton({ text, label = "Copy", icon = false }: {
  text: string;
  label?: string;
  icon?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  const copy = async () => {
    try {
      await copyText(text);
      setCopied(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1500);
    } catch (e) {
      toast.error(`Copy failed: ${e instanceof Error ? e.message : e}`);
    }
  };
  return (
    <Button
      variant={icon ? "inline-icon" : "normal"}
      iconName={copied ? "check" : "copy"}
      ariaLabel={copied ? "Copied" : label}
      onClick={() => void copy()}
    >
      {icon ? undefined : copied ? "Copied" : label}
    </Button>
  );
}
