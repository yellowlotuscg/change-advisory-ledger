# change-advisory-ledger

A small Python model of an IT change process: request, CAB decision, schedule, implement, close. It keeps a short list of configuration items and the dependencies between them, and it flags two changes whose windows overlap on the same item or on items that depend on each other. Freeze windows are checked the same way. Each step is appended to a hash chain.

The files in `examples/` are made up. Northwind Operations is not a real organization. The names and ticket numbers are not from an employer or a client.

## Why

Change management reviews, internal or from a customer, tend to ask for the same evidence:

- the change has a type, a requester, the systems it touches, and a window
- someone other than the requester approved it, and that approval is still there when the work runs
- two changes were not booked onto the same system at the same time, and a freeze was visible first
- a failed change has an incident, and there is a place to hang a review
- the log of those steps was not edited in place

This repo is that evidence as code, with tests. Running it does not by itself satisfy a control.

NIST SP 800-53 Rev. 5 is the catalog people usually map this work to. The table is only the part the code actually does.

| ID | Name | In this repo | Gap |
| --- | --- | --- | --- |
| CM-3 | Configuration Change Control | A change record, a fixed lifecycle, and CAB votes recorded before anything is scheduled or implemented. `implement` checks the votes again and refuses to move if they are gone. | No retention schedule, no real board, no ticket-system connector. |
| CM-4 | Impact Analyses | Overlap check on a configuration item and on its upstream and downstream dependencies, plus freeze windows. | The check is the clock and the CI id. It does not read the change text, and it has no view of capacity or security impact. |

ITIL 4 calls the practice change enablement. Standard, normal, and emergency changes all walk the same states here. The difference is how many approvals are required: one for standard (a pre-approved model still leaves a recorded vote), two different people for normal, one for emergency. Emergency does not skip the vote. An unrecorded "we had to" is not a useful example, so I left it out.

The requester cannot vote on their own change. That is the whole of the separation-of-duties rule. There are no accounts. `actor` is a string the caller passes.

## Quick start

Python 3.12.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
cal examples/northwind.yaml
pytest
ruff check src tests
```

`cal` replays the file, prints conflicts, and prints the audit trail.

- exit 0: the chain verifies, and every blocking conflict has a recorded exception
- exit 1: a blocking conflict has no exception
- exit 2: the file is invalid, or the chain does not verify

`examples/northwind.yaml` is written to exit 1. `examples/minimal.json` is one standard change with nothing in conflict, and it exits 0. JSON and YAML use the same fields.

The call sequence is the tests. `tests/test_transitions.py` and `tests/test_approvals.py` walk a change. `tests/test_conflicts.py` is the overlap rules.

## Example output

```
$ cal examples/northwind.yaml
Northwind Operations change sample
file: examples/northwind.yaml
changes: 9   incidents: 3   links: 3
audit: 66 events, chain ok

changes
  CHG-2411  closed       normal     Patch core-db-01
  CHG-2418  scheduled    normal     Rebuild indexes on core-db-01
  CHG-2430  closed       standard   Rotate the mail gateway certificate
  CHG-2444  approved     normal     Raise the payments switch timeout
  CHG-2450  closed       emergency  Block a scanning subnet on the edge firewall
  CHG-2466  approved     normal     Deploy core-banking 4.8.2
  CHG-2470  closed       normal     Migrate the staging schema to 4.8  [failed]
  CHG-2480  closed       normal     Drop customer.legacy_pin from core-db-01
  CHG-2490  draft        normal     Vacuum core-db-01

conflicts
  same CI  CHG-2411 CHG-2418  on ci-core-db
    waived on CHG-2418: CAB accepted a sequenced overlap with CHG-2411. 2418 waits for that change to confirm the backup.
  dependency  CHG-2411 CHG-2444  ci-payments depends on ci-core-db (via ci-payments-mid)
    blocking
  freeze  CHG-2450  freeze-year-end  year-end change freeze
    not blocking
  freeze  CHG-2466  freeze-year-end  year-end change freeze
    blocking
```

The process exits 1. CHG-2444 overlaps the database patch through a dependency and was left approved, not scheduled. CHG-2466 sits in the year-end freeze. CHG-2418 overlaps the same database, but the schedule call recorded an exception, so that one does not fail the exit status. The conflict is still printed. CHG-2450 is an emergency inside the freeze: it is listed, and it is allowed to proceed.

The rest of the printout is one line per audit event (66 of them). The staging failure and the incident it opened look like this:

```
  47  2026-11-25T01:22:00Z  r.patel     implement               CHG-2470
  48  2026-11-25T01:30:00Z  r.patel     incident                INC-914
  49  2026-11-25T01:35:00Z  r.patel     link                    CHG-2470
  50  2026-11-25T02:00:00Z  m.cho       close                   CHG-2470
```

## Design notes

Legal moves:

```
draft -> submitted -> cab_review -> approved -> scheduled -> implemented -> closed
                                \-> rejected -> closed
```

Anything else raises `InvalidTransition` and writes nothing to the log. A move the state machine allows, but a control does not, writes a refusal (`approve_refused`, `schedule_refused`, `implementation_refused`, `close_refused`) and leaves the state where it was.

`implement` checks the votes again. Getting as far as `scheduled` already required them. The second check is what fails closed if the stored record is edited afterward. The tests do that edit directly, because the public methods cannot reach `scheduled` without the votes.

Windows are half-open. 01:00–02:00 and 02:00–03:00 do not overlap.

A dependency conflict means one change's CI is upstream or downstream of the other's, including through a middle tier (`ci-payments` depends on `ci-core-db` via `ci-payments-mid`). Two applications that only share a database do not conflict. Every edge is `depends_on`. Drafts are ignored, and so is a change that was rejected and then closed. A change that actually ran still counts after it is closed, so the overlap stays visible.

Freeze windows match on environment, and optionally on specific CI ids. An empty environment list means all environments. Emergency changes are still listed when they fall in a freeze. By default they can be scheduled anyway (`emergency_overrides_freeze=True` on `Ledger`). A same-CI overlap is not waived by being an emergency.

`schedule` refuses a blocking conflict unless you pass `conflict_exception`. The text is stored on the change and in the audit event. It is not parsed. The conflict still shows up in the report. Passing an exception when there is nothing to waive is an error.

Closing a change whose implementation succeeded does not need an incident. Closing one that failed requires a `failed_change` link. A `post_implementation_review` link does not satisfy that. `prompted_by` is for the incident that caused the change to be opened.

The audit hash is SHA-256 over one JSON object: sequence, time, actor, action, subject, detail, and the previous hash. Keys are sorted, separators are tight, and timestamps are UTC `YYYY-MM-DDTHH:MM:SSZ`. The first previous hash is 64 zeroes. `verify()` recomputes each hash and checks the link and the sequence.

There is no edit method. A wrong request is rejected and a new id is opened. The dataset file is a list of actions; `cal` replays them through the same methods.

## Limitations

- No authentication. Any caller can pass any actor name. The requester-cannot-vote rule only helps if the caller is honest about who is acting.
- The hash chain has no external anchor. `verify()` catches an event that was changed, removed, or re-linked without rebuilding the tail. Someone who rewrites the log and recomputes every hash from the genesis value will still pass. The CLI does not write the chain anywhere. It builds the log in memory while it replays the file.
- One process, one run. This is not a service, and two people cannot update the same ledger.
- The CMDB has an id, a name, a type, an environment, an owner, and `depends_on` edges. No clusters, no redundancy, no attributes beyond that.
- Overlap is the CI id and the clock. A read-only check and a reboot on the same host still conflict.
- No connector to ServiceNow, Jira, a calendar, or a monitoring system. No notifications, no SLA clock, no risk score.
- Standard changes do not skip CAB. If you wanted a template id and an automatic approval, it is not here.
- Times without a timezone are rejected. Stored times are UTC, to the second.

## Tests

`pytest` covers the legal and illegal transitions, the approval quorum, the fail-closed implement path, overlap and freeze cases, incident links, a tampered hash chain, and both sample files. CI on GitHub Actions runs Ruff and pytest on Python 3.12.
