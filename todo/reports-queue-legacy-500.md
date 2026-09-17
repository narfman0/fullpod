# Reports queue: one legacy record 500s the whole list

`GET /api/reports?state=in_progress` and `GET /api/admin/reports` answer
500 on fullpod-dev (`docs/app-health.md` "The report queue"). The queue
is owner-only, so this hides every in-progress report from the Admin
panel — including `89e175786e` (Terramorphic Expanse ability picker,
filed by chaney.mathew), whose fix is on dev and waiting for a re-test.

Cause: report `89e175786e` predates the lifecycle fields. `reports._read`
defaults `state`, `labels`, `external_ref`, `notes`, `history`, `ship`,
`updated` and `reporter`, but not `category`, `expected`, `cards` or
`step` — nor the record-only `pending` / `provenance` / `console` — and
the `ProblemReportRecords` / `ProblemReport` response models require
them (`shapes.py`), so FastAPI raises `ResponseValidationError` for the
whole response. `state=new` answers because the four new reports carry
the fields; the failing record is the oldest, so a smaller `limit` does
not help.

Fix `_read` to default every legacy-optional field (`category: ""`,
`expected: ""`, `cards: []`, `step: {}`, `client: ""`, `pending: []`,
`provenance: {}`, `console: []`) and add a test that lists a
lifecycle-less record through both routes. Worth landing promptly: it
also blocks the owner from closing the in-progress queue.
