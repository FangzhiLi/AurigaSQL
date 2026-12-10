/** An error message can end with a status code, kept for whoever troubleshoots and shown small. */
const CODE_SUFFIX = / \(Error (\d{3})\)$/;

export function withErrorCode(message: string, code: number): string {
  return `${message} (Error ${code})`;
}

export function splitErrorCode(text: string): { text: string; code: string | null } {
  const match = CODE_SUFFIX.exec(text);
  return match ? { text: text.slice(0, match.index), code: match[1] } : { text, code: null };
}
