/** What a list shows before its first response. A fetched list is `null` until
 *  it has loaded and `[]` only once the server said so; the empty-state copy
 *  under a list is a claim about the account ("No decks yet"), and before the
 *  response it was a claim about a request that hadn't come back (#85,
 *  docs/board-ui.md "Loading, empty, failed"). */
export function Loading({ what = "Loading…" }: { what?: string }) {
  return (
    <p className="muted loading" role="status">
      <span className="spinner spinner-sm" aria-hidden="true" /> {what}
    </p>
  );
}
