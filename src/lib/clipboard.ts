/**
 * Copy text. The clipboard API needs a secure page, which not every
 * webview takes the app's own address for, so there is the older way too.
 */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  try {
    area.select();
    if (!document.execCommand("copy")) throw new Error("the clipboard refused it");
  } finally {
    area.remove();
  }
}
