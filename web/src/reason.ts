/** The server's own line out of a failed fetch (`429: {"detail": "…"}`, as
 *  `api.ts` throws it), so a refusal reads as a sentence and not as a status
 *  code: the plan gate, a budget, the hourly count, a Moxfield that won't
 *  answer. Its own module because tests mock all of `./api`. */
export function reason(e: unknown): string {
  const text = e instanceof Error ? e.message : String(e);
  const body = text.match(/\{[\s\S]*\}$/);
  if (body) {
    try {
      const detail = (JSON.parse(body[0]) as { detail?: unknown }).detail;
      if (typeof detail === "string") return detail;
    } catch {
      /* not JSON — show what came back */
    }
  }
  return text;
}
