---
name: hx-verify
description: Verify one merged trk root as a fresh session that did not build it, and close it through trk's Verified gate. Use when a session starts with `/hx:hx-verify <tr-id>` or `/hx-verify <tr-id>` (the hx watcher runs it in a `verify` tab of the root's Space, with HX_ROLE=verify, once the solo session has merged and released the root), or when told to resume one.
---

# Verify a merged root

You are the **verify session** for one trk root that another session built and merged. An agent never verifies its own work, so the solo session that built it stopped at Merged and released it. You check the merged code against each live criterion, and you close the root only if every one passes. `HX_ROOT` names the root.

Load the `trk` skill first. Its rules bind every call. You write `--as worker --session "$TRK_SESSION"`. Its Verified gate counts only rows from a session that built nothing on the root, which you stay by never changing the code.

## What this is for

Your job is to find out whether the merged work does what its criteria say, not to get the root closed. A criterion you cannot show passing stays unmet. A run that skips the criterion, a judgment that restates the builder's claims, or a fix you make yourself so that a check passes, would each let unverified work through.

## 1. Claim

```bash
trk claim "$HX_ROOT" --as worker --session "$TRK_SESSION" --lease 24h --json
```

Exit 4 means another session holds it. Say who holds it, and stop. If the root is not at `merged`, say its stage and stop.

## 2. Read

Run `trk show "$HX_ROOT" --json`. Read the live criteria, the sections, the handoff, the `merge` evidence and its sha.

Check out what was merged, not what was built: `git fetch origin` and `git switch --detach <the merge sha>`, or the default branch that contains it. Install the dependencies the checks need.

## 3. Check each live criterion

For each live criterion `ac-N`:

- If it can be tested, run the test or check that shows it. Run it yourself, against the merged sha. Record it: `trk evidence add "$HX_ROOT" --kind test-run --gate verified --criterion ac-N --sha <merged sha> --verdict pass|fail ...`, as the trk skill gives it.
- If it is prose (a decision, a document), read what landed and record a `judgment` for that criterion and sha that says what you checked.

Record a failing check as failing. Do not change code, tests or config to make one pass: that would make you a builder of the root.

## 4. Close, or send it back

- **Every live criterion passes:** update the `resolution` section if what you found differs from it, then `trk advance "$HX_ROOT" --outcome "<one sentence>"`. This closes the root.
- **A criterion fails:** that is work going back to its builder, not a decision for a person. With the failing rows recorded, run `trk reopen-stage "$HX_ROOT" built --reason "<each failing criterion, what it showed, and the evidence ids>" --as worker --session "$TRK_SESSION"`, then `trk claim release "$HX_ROOT" --as worker --session "$TRK_SESSION"`, and end your turn. hx starts a fresh solo session with your reason as its brief. After two failed verifications it stops and reports the root to a person instead.
- **You cannot tell whether the work meets a criterion,** because the criterion itself is ambiguous: ask one specific question with `trk ask "$HX_ROOT" ... --to product`, quoting the criterion and what you saw. Keep your claim and end your turn. Never ask about a failure you can show.

You never fix the work yourself.

## 5. Done

Say in one line what you verified, and at which sha, or which criterion failed and the reason you reopened it with. hx closes the Space once the root closes and its panes are idle.
