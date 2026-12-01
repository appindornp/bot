// Tiny classnames joiner — filters falsy values. No dependency needed for the
// small, non-conflicting class lists this app builds.
export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}
