export const USER_AVATAR_TONES = 5;

const CJK = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;

/** The first character as people see it, keeping accents and emoji whole. */
function firstCharacter(text: string): string {
  const [first] = new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(text);
  return first?.segment ?? "";
}

/** "Alex Chen" → "AC", "Alex" → "A", "王小明" → "王". */
export function userInitials(name: string): string {
  const words = name.trim().split(/\s+/);
  const first = firstCharacter(words[0] ?? "");
  if (words.length === 1 || CJK.test(first)) return first.toUpperCase();
  return (first + firstCharacter(words.at(-1)!)).toUpperCase();
}

/** Which avatar color a person has. From their id, so a new name keeps it. */
export function userTone(id: string): number {
  let hash = 0;
  for (const character of id) hash = (hash * 31 + character.codePointAt(0)!) >>> 0;
  return hash % USER_AVATAR_TONES;
}

/** The name to greet someone by; null when it is too long for the greeting's one line. */
export function greetingName(name: string): string | null {
  const first = name.trim().split(/\s+/)[0] ?? "";
  return first.length > 0 && first.length <= 14 ? first : null;
}
