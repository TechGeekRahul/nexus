# ADR 0006: Incident timeline

The incident timeline lists documents whose lifetime overlaps a window of at most 14 days. The ACL filter is inside that query. Hypotheses come from a structured model call. A hypothesis is kept only when each quoted span is copied from an event the caller was allowed to read. The keyword and the service name are search text. They are not copied into the report or the model prompt.

An optional GitHub issue uses the same approval gate as a pull-request comment. The issue body is the report. Resume cannot replace it. The worker job returns event and hypothesis counts, so document text is not stored in the job result. It does not open the issue. There is no HTTP route.
