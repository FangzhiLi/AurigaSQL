/** Copy plain text. The Clipboard API exists only on HTTPS and localhost; over plain HTTP this
 *  falls back to copying from a hidden text field. Rejects when neither works. */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
  if (typeof document === "undefined") throw new Error("Clipboard is unavailable");
  const focused = document.activeElement;
  const field = document.createElement("textarea");
  field.value = text;
  field.setAttribute("readonly", "");
  field.style.cssText = "position:fixed;top:0;left:0;opacity:0";
  // Inside an open dialog, focus can't leave it, so the field goes there.
  (focused?.closest("dialog, [role=dialog]") ?? document.body).append(field);
  field.select();
  const copied = document.execCommand("copy");
  field.remove();
  if (focused instanceof HTMLElement) focused.focus();
  if (!copied) throw new Error("Copy failed");
}
