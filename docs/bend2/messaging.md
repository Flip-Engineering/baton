# Messaging

Messages address logical session IDs. A message retains its ID, sender,
recipient, kind and complete body. Baton records delivery and each complete
recipient-owned read internally. The coordinator checks
the route before admitting a new public message. `message-file` uses the same
admission path as `message`.

## Routes

| Sender and recipient | Admission |
| --- | --- |
| Conductor to any descendant | Allowed. |
| Subordinate agent to its immediate parent | Allowed. |
| Subordinate agent to a more distant ancestor | Refused. |
| Non-operator sessions with the same current coordinator | Allowed, unless a loose Ensemble holds both or a sealed Ensemble holding both has an unrecorded member. |
| Non-operator peers sharing a tight Ensemble | Allowed, unless a sealed Ensemble holding both has an unrecorded member. |
| Peers with different coordinators and no shared tight membership | Refused. |
| Operator and its immediate child, in any Player role | Allowed in both directions. |
| Operator and a top-level Conductor | Allowed in both directions. |

Peer routes connect distinct non-operator agents with no ancestor relationship.
Messages to ancestors go to the sender's immediate parent.

Sessions with the same current coordinator form one tier: the Players of one
Conductor, the Associate Conductors of one Conductor, and the parentless
Conductors of one operator. Sessions of one tier exchange messages directly.
After a succession, a worker can reach its new coordinator. The peer route still
requires the two sessions to have no ancestor relationship.
Tight Ensemble peers can have different immediate parents and hierarchy depths.
An Ensemble with loose coupling removes the same-coordinator route between the
sessions it holds, counting its owner and its members. A Conductor declares one
to keep reviewers or repeated attempts independent of each other.

An Ensemble has a recorded owner ID, a coupling value and explicit
members. Its owner may be a member. A session can belong to several Ensembles;
a shared tight membership grants a peer route, and a shared loose membership
removes the same-coordinator route. The recorded owner manages
membership; adding a member requires an existing non-operator session. Operator
sessions can message their immediate children and top-level Conductors.

Roles and coupling are stored in the existing SQLite database. A session with
no role assignment is a Player. A Conductor with no parent is displayed as a
Principal Conductor; a Conductor with a parent is displayed as an Associate
Conductor. Explicit tier assignments require the matching parentage.
An operator assignment requires a session with no parent (`parent=NULL`).
That parent value alone grants no operator route.

## Configuration

After attaching or recruiting the sessions, declare their responsibilities:

```sh
baton2 state.db role root principal-conductor
baton2 state.db role lead associate-conductor
baton2 state.db role operator operator
baton2 state.db role lead
```

The administration command `start-setup` records a parentless Principal
Conductor and its receiver. Bind a selected subscription profile before
dispatching its first task:

```sh
baton state.db start-setup principal claude-code CLAUDE_EXECUTABLE MODEL EFFORT WORKSPACE OUTPUT_LOG
baton state.db as operator profile-bind --session principal --profile PROFILE --store EXTERNAL_STORE
baton state.db as operator dispatch --to principal --text 'Review the project.'
```

With a configured series registry, `MODEL` selects a registered model mapping.

Create an Ensemble:

```sh
baton2 state.db ensemble implementation lead
baton2 state.db ensemble-member implementation lead player-a add
baton2 state.db ensemble-member implementation lead player-b add
baton2 state.db ensemble implementation
```

The two-argument declaration creates a tight Ensemble and retains the coupling
of an existing one. Its members exchange messages directly:

```sh
baton2 state.db message review-request player-a player-b question 'Review the shared interface.'
```

Declare loose coupling to separate the members, or remove membership, for
subsequent messages:

```sh
baton2 state.db ensemble implementation lead loose
baton2 state.db ensemble-member implementation lead player-b remove
```

The Ensemble ID retains its owner. Membership names registered agents; operator
identities remain outside these peer groups. `role SESSION` and `ensemble ID`
read the current declarations.

Sections group capability-specific members of an Ensemble. Section membership
uses its Ensemble owner and existing member records. Public peer routes use
explicit tight Ensemble membership; knowledge visibility uses session scopes.
See [terminology](terminology.md) for Section and Orchestra controls.

## Sealed Ensembles and phases

A sealed Ensemble lets each member form its judgment before it reads another
member's judgment. A member records its judgment by sending its completion
request. While an Ensemble is sealed and one of its members has sent no
completion request since the current phase began:

- the two peer routes above refuse a message between any two sessions the
  Ensemble holds, counting its owner and its members; parent-child,
  Conductor-descendant, coordinator and operator routes remain;
- `knowledge` reads of a member omit the findings that another member of the
  Ensemble recorded after the phase began. The member's own findings and
  findings recorded before the phase began remain visible;
- relation reads of a member (`knowledge-relations`, the relations and
  `relationCount` of each finding, and the edges of `knowledge-search` and
  `knowledge-traverse`) omit each relation that another member recorded after
  the phase began and each relation whose source or target is an omitted
  finding.

The completion request of the last unrecorded member ends the sealed phase in
its own transaction. Baton sends each member one `sealed-records` message from
the Ensemble owner. Its JSON body lists, for every other member, the ID and
body of its completion request in this phase and the findings it recorded in
this phase. The Ensemble then begins its next stated phase, or a tight phase
when the schedule states no further phase. A `sealed-records` message wakes a
recipient whose turn has ended, through the same delivery path as any message.

`ensemble ID OWNER sealed` begins a one-phase sealed schedule. `phase` states a
schedule of several phases:

```sh
baton2 state.db as lead phase implementation loose sealed tight
baton2 state.db as lead phase implementation next
baton2 state.db as lead phase implementation
```

The first form records the schedule and begins its first phase now. `next`
begins the phase after the current one, or a tight phase after the last stated
phase. The owner chooses when to call `next`; the begin time of each phase is
recorded, so the interval between exchanges is a measured value. A `next` out of
a sealed phase delivers no `sealed-records` message: the members read each other's
findings and exchange messages through the new phase's routes. Stating the
schedule that holds the current phase again changes nothing. Removing a member
from a sealed Ensemble removes it from the condition above. The read form returns
the current coupling, schedule number, phase position, the phases of the current
schedule with their begin times, every begun phase of the Ensemble, and each
member's completion request in the current phase. Each change takes effect for
the next message admission and the next knowledge read.

The sealed-records message and the knowledge conditions use the message
sequence number, the finding row number and the relation row number recorded
when the phase began. The operator's user interface view shows every finding
and relation.

## Reports and retained input

`ask`, `ask-file` and `report` address the sender's recorded immediate parent.
A parentless Principal Conductor uses the registered `operator` session with
the operator responsibility. `ask-file` reads the complete file or stdin before
using the same question path as `ask`. Native questions retain their recorded
parent relationship; completion reports use the report recipient resolver.
Recovery, stop results and knowledge notices retain their existing internal
constructors. Recovery input and destination-owner promotion notices can be
self-addressed internal events. Choosing their message kind on the public
`message` command does not grant a self-addressed route.

An exact retry of an accepted message ID returns its retained result. The ID,
sender, recipient, kind and body must all match. Previously accepted messages
remain pending and deliverable after a role, coupling or membership change.
The policy change governs new admission. Receipts and message bodies remain
retained.

A refused new route stores no message and invokes no recipient endpoint. The
refusal names its sender and recipient and directs the caller to inspect roles
and membership or send through its immediate Conductor.

A range notice is a self-addressed message of kind `range`. The transaction
that delivers a settled turn's report stores it for the session that stated a
range when the variable has left that range; its ID is
`range:TURN:OWNER:VARIABLE`. It is delivered with the turn's report, assignment
and exit messages, and it stays in the owner's inbox until read. See `range` in
[agent commands](agent-commands.md).

## Native delivery

A pending committed message to a non-stopped recipient invokes its endpoint
when one is registered. Reports and questions for a stopped recipient record
a handoff to its parent when it has one; unavailable parent delivery returns
a refusal. Already read messages require no further delivery. Active
retained receive leaves unread input pending; after native exit it checks
for input to start the next turn. Pending input remains in the inbox until
the read is recorded.

The OMP Player turn path accepts guidance during a native turn at response,
completed-message and tool-event boundaries. Guidance during a silent operation
waits for the next such event. Codex, OMP, Muse and Claude Code retained receive can start the next
turn from pending input. An interactive Claude Conductor's delivery uses Channels. The
[architecture](architecture.md)
describes their protocol and recovery boundaries.

Ensemble membership selects which peer messages may be sent. Messages still
address individual sessions. The Conductor sends separate messages to members
when a finding or instruction needs several recipients. Knowledge visibility
continues to follow its recorded session scopes and explicit promotions.

## Urgent messages

`urgent TEXT` (or `--text TEXT`, `--file PATH`, with `-` for stdin) sends an
urgent message from the caller to its current coordinator: the recorded parent
while it is not over, else its successor or the nearest ancestor that is not
over, and for a parentless Conductor the registered `operator` session. A
session with no current coordinator is refused with `urgent-recipient-missing`
and nothing is stored. The message has kind `urgent` and the identity
`urgent:1:KEY`. It passes ordinary admission, is delivered and wakes its
recipient like any message, and `inbox` lists unread urgent messages before
other unread input.

The session that holds an urgent message is the recipient of its latest
delivery. Baton delivers the message again, as a new message
`urgent:N:KEY` of kind `urgent` with the original sender and body, to the
holder's own current coordinator when all of these hold:

- no session that held the message has sent the original sender a message
  after its own delivery; such a message is the answer and ends the climb at
  that level;
- the holder's current coordinator exists and has not held the message;
- the holder cannot run (its `blockedCause` is not empty: a stop, an
  unsupported harness, an absent endpoint or a provider failure), or an
  attempt of the holder exited after the holder's first recorded read of the
  delivery.

The current coordinator of a root Conductor is the operator, and the operator
has none, so the climb ends at the operator. Delivery to the operator uses the
root notice route. Each new delivery is delivered like a report and wakes its
recipient; when the new holder cannot run either, the message passes on in
the same evaluation.

Baton evaluates the climb when an urgent message is sent, when an attempt of
any session exits and when a session is stopped. Each evaluation derives the
deliveries due from the retained messages, reads, execution changes and
session state of the whole database, so a cause that arose between these
events is acted on at the next one. The identity of a delivery is fixed by its
message and level, so a repeated evaluation or a crash during one stores each
delivery once. These three events are the only causes of an evaluation, and an
open urgent message changes the admission of no other action. A root Conductor
that Baton does not run records no attempt exit; it passes an urgent message
on only when it cannot run.

`urgent` with no argument reads the caller's urgent messages, sent and held.
For each message it returns `id`, `role` (`sent` or `held`), `sender`, `body`,
`sentAt`, the current `holder`, `answered`, and `levels`: for each level the
`session`, the delivery `id`, `deliveredAt`, `firstReadAt`, and the
`answerId` and `answeredAt` of that session's first message to the original
sender after the delivery. Times come from `native_changes` and are `null`
when no record supports them.

The laws in `urgent-laws.bend` state the climb on its pure model
(`urgent-climb.bend`): from any level the message reaches the operator in at
most the number of levels below the operator, the operator keeps it at every
later step, and an answer keeps it at the level that answered.

## Session identities

The local CLI addresses sessions by their recorded IDs. Parent relationships,
roles and Ensemble membership configure message routes in the shared database.
