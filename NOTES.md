# Implementation Notes

## Goal grouping

Goals use a deterministic temporal heuristic. Prompts are partitioned by session, sorted by `(timestamp, id)`, and kept in the same goal while each consecutive timestamp gap is at most 1,800 units. A larger gap starts a new goal. The goal ID combines the session and earliest prompt ID; its display name is the cleaned, length-limited text of that earliest prompt.

I chose this because it is explainable, works before subprompts provide file evidence, and fits the supplied stream: likely within-goal gaps are at most 808 units while likely boundaries start at 4,359. File overlap and keyword scoring were considered, but generic implementation files and verbs can create surprising links. The threshold is a named constant rather than a claim of universal correctness.

Assignments are recomputed whenever a prompt arrives. A late prompt can therefore join or bridge existing temporal segments, but results depend on event data rather than arrival order. This deliberately favors eventual determinism over stable first assignment.

Known failures are rapid context switches, which may be merged, and work resumed after a long pause, which may be split. A production version would calibrate the threshold on labeled data or combine time with normalized repository areas and lightweight text similarity while keeping the decision trace inspectable.

## Incremental graph handling

Prompts and subprompts are immutable records stored by ID. A subprompt is retained immediately even when its prompt, parent, or both are absent. Reverse `waiting_for_prompt` and `waiting_for_parent` indexes record missing dependencies. When a dependency arrives, all waiters resolve automatically; set-based indexes make resolution idempotent and preserve branches and multiple roots.

An identical duplicate is ignored. A duplicate ID with conflicting normalized data raises `ValueError`, leaving the original state intact. A parent belonging to another prompt is retained as an invalid relationship and is not attached. Rendering also detects cycles and reports detached or cyclic components instead of recursing forever.

`snapshot()` returns fresh JSON-compatible nodes, edges, goals, roots, unresolved references, and invalid relationships, so callers can inspect partial state without mutating the organizer. Terminal rendering is separate: the default is a prompt-level goal summary, while `--full` prints every subprompt.

## Tradeoffs and next steps

Normal ingestion and dependency resolution are approximately constant time per edge. Goal recomputation is `O(P log P)` on prompt arrival, and snapshots/rendering sort indexes in `O(N log N)`. The organizer retains the full stream in memory, which is appropriate for 500 events but not an unbounded feed.

With more time I would add configurable error quarantine instead of stopping on malformed input, configurable goal policies, stronger static typing around snapshot schemas, property-based arrival-order tests, and persistence or compaction for long-running streams. Those additions were kept out to preserve a clean take-home-sized core.
