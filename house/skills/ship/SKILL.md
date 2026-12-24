---
name: ship
description: Use when the owner wants to release, deploy, publish or flash a project, or when checked and merged code is ready to go live.
---

# Ship

Every release goes through `.house/ship`, and the owner approves each one.

## 1. Get ready

1. Make sure `.house/ship`, `.house/status` and `.house/SHIPPING.md` exist. If one is missing, use `house:project` to set it up. Do this first, because adding a file changes the code and voids the pass.
2. Make sure everything is committed and that you are on the code the owner chose to release.
3. Run `house status`. If it does not print `passed`, use `house:check` first.
4. Read `.house/SHIPPING.md` and make sure its prerequisites are met.

## 2. Tell the owner

Before you run anything, say in a few lines:

- what is about to go out, and where
- what changed since the last release (`house where` gives its tag)
- whether this code failed or was withdrawn before (see `docs/incidents/`)
- any blocker they accepted, and any finding still open
- whether it can be undone, and how. If it cannot, say that plainly.

## 3. Release

Run `.house/ship` as a command of its own, with nothing chained to it. The owner gets a prompt, and that prompt is their approval. Do not edit anything while the prompt waits or while `ship` runs. If it may take more than ten minutes, run it in the background and wait for it to finish.

- **They decline:** stop, and ask what they want changed.
- **It is blocked:** read the reason. Uncommitted changes or a missing pass send you back to step 1. In bypass-permissions mode releases are blocked on purpose: ask the owner to switch permission mode or to run it themselves.

Do not look for another way to release. A command listed in `.house/guarded` is blocked because it would skip these steps.

## 4. Confirm

When `.house/ship` has succeeded, run `house shipped` before you commit anything else. It runs `.house/status`, and if the release is healthy it adds a local tag, `shipped/<date>-<n>`. The next check starts from that tag.

If only the health check failed and the system may still be starting, wait and run `house shipped` again. That is safe: it checks and tags, and releases nothing.

Tell the owner it is live, where, and under which tag. If `docs/incidents/` has an open note and this release fixes that incident, or the owner says it is settled, set it to `Status: resolved`, complete it and commit it.

## If either one fails

If `.house/ship` refused because main has moved, nothing went out. Take main into the branch, use `house:check`, then start again here. For anything else:

Stop. **Never retry a release on your own**, even if the error looks temporary: it may be half done.

1. Look at what happened, using the output, `.house/status` and `.house/logs`. Change nothing.
2. Tell the owner what failed, what state the live system is in, and what you do not know.
3. Propose rollback or a fix, and say which you would choose.
4. Write `docs/incidents/YYYY-MM-DD-<topic>.md` with `Status: open`, the commit, what happened and what is live now. Commit only that file. Where merging deploys, commit it on the branch the next release will come from, never on main alone. The next session needs it, because a failed release leaves no tag.
5. Wait for a yes. Then run `.house/rollback`, which also prompts them, followed by `.house/status`. Add the result and commit the updated note, because uncommitted changes block the next check and release. Or take the fix through building, `house:check` and this skill again.

If `.house/docs-are-product` exists, committing a note voids the pass. The next release then needs a new check, which can be light if `house:check` allows it for what changed since the last release.

Do not run `git tag -d` here: this release was never tagged, so the newest tag is the one before it.

If the cause is not clear, use `house:incident`.
