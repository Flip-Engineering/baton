# Shared knowledge

The coordinator stores knowledge items, authored relationships and promotion records in the shared SQLite database. Records retain their author, claim, evidence reference and limits. Agents can describe an item's kind and connect findings, retained messages and external sources.

## Commands

```text
baton2 DATABASE record FINDING_ID AUTHOR CLAIM EVIDENCE LIMITS
baton2 DATABASE record-typed FINDING_ID AUTHOR KIND CLAIM EVIDENCE LIMITS
baton2 DATABASE record-claim FINDING_ID AUTHOR KIND CLAIM EVIDENCE LIMITS LINKS PROBABILITY UNKNOWN
baton2 DATABASE relate RELATION_ID AUTHOR SOURCE RELATION TARGET
baton2 DATABASE knowledge READER
baton2 DATABASE knowledge-scope READER universal|worker|group|all SUBJECT
baton2 DATABASE knowledge-relations READER [universal|worker|group|all SUBJECT] [--pretty]
baton2 DATABASE promote PROMOTION_ID PROMOTER SOURCE DESTINATION FINDING
baton2 DATABASE promote-scoped PROMOTION_ID PROMOTER SOURCE_KIND SOURCE DESTINATION_KIND DESTINATION FINDING
```

`AUTHOR`, `READER` and `PROMOTER` are session IDs. `promote` uses session IDs for `SOURCE` and `DESTINATION`. `promote-scoped` identifies each endpoint as `session` or `group`; a group ID names a recorded Ensemble. `FINDING` names a stored finding. The finding ID identifies its author, claim, evidence reference, and limits. Repeating the same ID with those same values returns the stored finding; reusing it with different values fails.

`EVIDENCE` is stored as supplied text. A registered author can record a reference before its target is retained. If the text has the form `message:ID` and that message exists, a read includes the message ID, sender, recipient, and body in `evidenceMessage`. Otherwise `evidenceMessage` is null. The finding row also contains `id`, `author`, `kind`, `claim`, `evidence`, `evidenceReference`, `limits`, `destinations`, `promotions`, `relations` and `practice` (see Probabilities and verification). Existing records have kind `finding`.

The prefixes `message:`, `finding:`, `file:`, `http://`, `https://`, and `external:` identify evidence citations. Prefix matching is case-sensitive. Complete reads, metadata indexes, search results, and traversal nodes expose each citation as `evidenceReference`, with its exact `reference`, node `kind`, and current `resolution`:

| Reference | Resolution |
|---|---|
| `message:ID` or `finding:ID` whose row exists | `retained` |
| `message:ID` or `finding:ID` whose row is absent | `missing` |
| `file:`, `http://`, `https://`, or `external:` | `external` |

Resolution describes the current database snapshot. A retained message's delivery state is reported separately by its delivery record. External references expose their authored location for consumer retrieval. Other evidence text, including `run:ID`, has `evidenceReference: null` and remains available in complete reads and search. An author can connect that text through `relate` when it should participate in the graph.

Search and traversal derive a `Cited` edge for each evidence citation. Its `provenance` is `recorded-evidence`, and `targetResolution` reports the target's resolution. References outside the returned nodes include the same `resolution` and their literal retrieval arguments. A `missing` target retains its identity and can resolve on a later read after its row is stored.

`KIND` and `RELATION` are descriptive strings chosen by the author. Examples include `observation`, `hypothesis`, `decision`, `correction`, `Supports`, `Causes`, `DerivedFrom`, and `Supersedes`. A relationship retains its ID, author, source, relationship name and target. References can name `finding:ID`, `message:ID`, a source file, a run or another external source. A correction can be recorded separately and linked to its earlier finding.

`knowledge-relations READER` uses worker scope for READER and returns its authored
relationships and links touching its held findings. Optional scope and subject use the holdings described
below. Each row contains `id`, `author`, `source`, `relation` and `target`. Links
between retained messages or external references are included even when neither
endpoint names a finding. Older databases with no relationship table return an
empty array.

Any registered session can read all findings and their promotions. An unregistered reader receives an empty array. A promotion records the finding, its original author, source, destination, and promoting session. The promoter is the destination session or the recorded owner of a destination Ensemble. A session source can be the original author. A session or group source can hold the finding through an earlier promotion to that same endpoint kind and ID. Repeating a promotion ID with identical values returns its stored record; conflicting reuse fails.

A promotion that cannot write a row returns `knowledge-promotion-refused` with the requested coordinates, stored finding author, destination owner and failed condition. `destination-owner-required` identifies a promoting session that differs from the destination's owner. The destination owner reviews the finding and supplies the promotion.

## Probabilities and verification

`record-claim` records a typed finding, or a linked finding when `LINKS` is a JSON link array, with the probability that its claim holds. Exactly one of `PROBABILITY` and `UNKNOWN` is non-empty. `PROBABILITY` is a decimal number from 0 to 1. `UNKNOWN` records the claim as unknown and names the fact that would settle it. Baton stores the value in `finding_probabilities` with the author's harness and model at record time; the model is the session's configured model, or its observed model when none is configured. The answer adds `probability` or `unknown` to the stored finding. The contextual form is `knowledge record --probability P` or `--unknown FACT`, and MCP `baton2_knowledge_record` accepts `probability` and `unknown`. Findings recorded without a probability keep their existing rows and answers.

`verify FINDING holds|fails [EVIDENCE]` records in `finding_verifications` that a session executed the finding's evidence again and what it found. A verification by the finding's author is marked `own`. The first verification by another session is the finding's outcome. `verify` without arguments reads the Brier score and the stated-probability groups of each author route; an unknown is scored as 0.5 and counted separately. Under a CSP-1 plan stated with `inspection PLAYER I F`, each finding the Player records is drawn for verification and the draw is stored in `inspection_draws`. `docs/bend2/agent-commands.md` describes the reads and the plan's limits.

Every knowledge read that prints a finding (`knowledge`, `knowledge-scope`, `--id`, `--index`, and the nodes of `knowledge-search` and `knowledge-traverse`) adds `practice` after the finding's other fields. Baton derives it from `finding_probabilities` and `finding_verifications` at read time:

- `probability`: the author's stated probability, or null.
- `unknown`: the fact the author named as settling the claim, or null.
- `counted`: the first verification by a session other than the author, with its `sequence`, `result`, `verifier`, `evidence` and `recordedAt`, or null when no such verification is recorded. It is the verification that `verify` marks `counts` true.
- `runs`: the number of verifications by `others` and by the `author`, each split into `holds` and `fails`.

A finding nobody has verified reads `counted: null` and zero runs. A database made before the claims tables exist reads every finding as `{"probability":null,"unknown":null,"counted":null,"runs":{"others":{"holds":0,"fails":0},"author":{"holds":0,"fails":0}}}`.

## Scoped graphs

`knowledge READER` returns all stored findings for discovery. `knowledge-scope` selects holdings by the requested scope:

- `worker WORKER` includes that worker's authored findings and findings explicitly promoted to it.
- `group ENSEMBLE` includes findings explicitly promoted to that Ensemble. Ensembles with the same owner retain independent holdings.
- `universal PRINCIPAL` includes the Principal Conductor's authored findings and findings explicitly promoted to it. An empty subject selects the database's root Conductors.
- `all ''` returns all findings.

The Orchestra UI's knowledge overview defaults to universal holdings. `/orchestra/knowledge/overview?actor=WORKER` selects worker holdings; `?group=ENSEMBLE` selects group holdings; `?scope=all` selects all-data discovery. Responses contain `scope`, `findings`, `promotions`, `relations`, `actors` and `groups`. HTTP promotion records include `sourceKind` and `destinationKind`. The `groups` map supplies Ensemble owner, coupling and received counts. Literal session and group IDs remain distinct through their endpoint kinds. Group relationships touch findings held by that Ensemble. Worker and universal scopes also include relationships authored by their sessions. A relation may reference a finding outside the selected holdings; its reference remains available while that finding's content appears in its own scope or all-data discovery. Cited retained message content is available in each finding's `evidenceMessage`.

MCP exposes the same operations through `baton2_knowledge_record` with optional `kind`, `baton2_knowledge_relate`, `baton2_knowledge` with optional `scope` and `subject`, and `baton2_knowledge_promote` with optional `sourceKind` and `destinationKind` (default `session`). Omitted `baton2_knowledge` scope retains all-data discovery. `baton2_knowledge_relations` defaults to the attached session's relationships and accepts optional `scope`, `subject` and `pretty`.

## Notices and delivery

Recording a finding writes a `question` notice to the author's immediate parent when one exists. The notice identifies the finding and author. A root author has no parent and produces no notice.

A committed record returns the stored finding. When its notice delivery fails, the answer includes `noticeDelivery` with `status: undelivered`, the delivery `code` and its `cause`. The finding and its notice remain committed.

Promoting a finding writes a `question` notice to the destination session or Ensemble owner. Its body identifies the promotion, finding, author, source, destination, and promoting session. Group promotion answers, provenance rows and notices include `sourceKind` and `destinationKind`. Existing session-to-session fields retain their shape. The owner can retrieve the finding and decide whether to notify other sessions.

Each notice is committed with its finding or promotion, then delivered through the coordinator's normal message path. If delivery fails, the database write remains committed and the notice remains available as pending input for inspection and retry. Stopped recipients follow the coordinator's existing stopped-input handoff behavior.

Older promotion rows retain session endpoints. Reading an older database preserves its stored rows; its group holdings are empty until an explicit group promotion is written.
