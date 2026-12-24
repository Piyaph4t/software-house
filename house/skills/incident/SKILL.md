---
name: incident
description: Use when something already released is down, slow, wrong or behaving strangely, when .house/status reports unhealthy, or when the owner asks why a live system or a device in the field is failing.
---

# Incident

Find the cause first. Nothing on a live system changes without the owner's yes.

If `docs/incidents/` has a note with `Status: open`, read it first and continue from where it stopped.

## 1. Investigate

Start `house:ops`. Give it:

- the symptom in the owner's own words, and when it started if they know
- the path of the project
- the last release tag, from `house where`

Do not add your own theory. It reads status, logs and recent releases, and it only looks. The owner gets a prompt for common remote tools such as `ssh`. Other remote commands, such as `curl` or a database client, run without a prompt, so ask the owner before any that changes something.

## 2. Report

Tell the owner, in this order:

1. what is broken now, and for whom
2. the likely cause, and the evidence for it. Keep what was seen apart from what is inferred.
3. the options: roll back, fix, or wait, with the risk of each
4. which one you would choose

If the evidence does not settle the cause, say so, and name what would. Then wait for their choice.

## 3. Act

- **Rollback:** needs the owner's yes. Run `.house/rollback`, which prompts them, then `.house/status` to see whether it helped. Rolling back needs no check, because it is for emergencies. Then do step 4 at once.
- **Fix:** goes through the same path as other code. Write a test that shows the fault, fix it, then use `house:check` and `house:ship`. A small fix can have a light check. Urgency is not a reason to skip one.
- **A change on the server itself,** such as a restart or a setting: say exactly what you would run and what it affects, and ask first.

If the fault is hard to reproduce, use superpowers:systematic-debugging.

## 4. Write it down

After a rollback or a failed release, write `docs/incidents/YYYY-MM-DD-<topic>.md` straight away, or update the open note. Commit only that file. Where merging deploys, commit it on the branch the next release will come from, never on main alone. It tells the next session what is really live:

- **`Status: open`**
- **Commit:** the one that failed or was withdrawn
- **What happened:** what people saw, from when to when
- **Live now**

If the rollback worked and the withdrawn release has a `shipped/...` tag, put the tag and its commit in the note, then delete that local tag with `git tag -d <tag>`. The newest tag is then the release that is live, and the next check starts from it. A release that failed before `house shipped` has no tag. In that case the newest tag is the live release: keep it.

Set the note to `Status: resolved` when a healthy release fixes it or the owner says it is settled. For any other incident, write the note when it is resolved. Either way, complete it, commit it, and keep it short:

- **Cause**
- **Fix**
- **Test:** the one that now covers it. If there is none, say why.

If `.house/docs-are-product` exists, committing a note voids the pass. The next release then needs a new check, which can be light if `house:check` allows it for what changed since the last release.

If the cause was a gap in `.house/`, such as a `status` that said healthy while the system was down, fix that too. It changes the code, so it needs `house:check`.
