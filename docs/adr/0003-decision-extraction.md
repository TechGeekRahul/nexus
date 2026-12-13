# ADR 0003: Decision extraction

Decision extraction is a batch job. A cheap model answers whether a conversation contains a decision. A smart model then returns a schema. Neither step is a chat agent, and neither step can call a tool.

A decision is stored only when its quote is an exact span of a document in that conversation. The same normalized statement updates the existing row instead of inserting another one. A new row points `superseded_by` at the decision it replaces only when that older statement is already stored and still proposed or accepted.

People are linked from the document's author. When that identity has no person yet, the job creates one and sets `identities.person_id`. An email is not used as the display name. Module nodes are not created here: ingested documents do not list the files they change.

Document projection retracts edges that do not touch a Decision node. Running that job again does not close `DECIDED` or `SUPERSEDES`.
