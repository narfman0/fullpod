// Owner health, metrics and problem reports — generated from the server's
// response shapes (`make types`, openapi.d.ts; server: health.py, reports.py).
import type { components } from "./openapi";

type S = components["schemas"];

export type OwnerAlert = S["OwnerAlert"];
export type HealthGame = S["HealthGame"];
export type HealthView = S["HealthView"];
export type MetricsDay = S["MetricsDay"];
export type MetricsView = S["MetricsView"];
/** The dropdown: no status · in progress · closed (closed is done for ever and leaves every list). */
export type ReportState = S["ProblemReport"]["state"];
export type ReportNote = S["ReportNote"];
/** A list row: the record without its payloads, the events counted. */
export type ProblemReport = S["ProblemReport"];
/** The full record: the capture that reproduces the problem. */
export type ProblemReportRecord = S["ProblemReportRecord"];
