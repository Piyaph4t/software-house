---
name: check
description: Use when code is built and about to be merged or released, after fixing a blocker, when a merge changed the code, or when a release was blocked because the code has not passed.
---

# Check

The project's own tests run first. Then agents who did not write the code look at it. The result is stored for that exact code, so any later code change needs a new check.

If `.house/check` is missing, set it up with `house:project` first.

## 1. Full or light

Use a light check only for a small fix that touches none of these:

- input handling
- access control
- secrets
- dependencies
- network exposure
- data storage
- hardware timing

Everything else gets a full check. When in doubt, use a full check. The first release always gets one.

If only `docs/` or the root README changed, the earlier pass carries over. Run `house status`; if it prints `passed`, you are done. A `.house/docs-are-product` file turns this off.

## 2. Run the tests

Commit first. Then run `house check`, or `house check --light`. If the suite may take more than ten minutes, run it in the background and wait for it to finish.

If it fails, fix the cause and run it again. If it succeeds, it ends with four lines:

- `tree`: identifies the code being checked
- `mode`: `full` or `light`. This can be `full` even if you asked for light.
- `base`: the last release, where the review starts. On a first release it says to review the whole project.
- `agents`: who must look at it

## 3. Start the agents

First make sure this session was opened inside this project. If it was not, ask the owner to open Claude Code there, because no verdict would be recorded.

Start every agent on the `agents` line, in parallel: `house:reviewer`, `house:qa`, `house:security`. Give each one:

- the path of the project
- the path of its spec. If a small fix has no spec, say in a sentence or two what the change is meant to do.
- the `tree`, `base` and `mode` values, copied exactly
- on a repeat check, what changed since the last one and which findings it was meant to fix

Do not tell them what you think of the code, or which result you expect. **Do not edit or commit while the agents are running.** If the code moves, they stop without a verdict.

## 4. Read the result

Run `house status`. It prints `passed`, or what is still missing. Verdicts are recorded automatically when an agent finishes.

| It says | Do |
|---|---|
| `passed` | Show the owner the non-blockers and leave them unfixed unless they ask. Then merge as they choose, and use `house:ship`. Where merging deploys, do not merge: go straight to `house:ship`. |
| No verdict from `qa` or `security` after a light check | The reviewer asked for a full check. Start both with `mode=full`. |
| No verdict from an agent that has finished | If its verdict line carries the `tree` that `house check` printed, this session is probably outside the project. Do not run the agents again: tell the owner to open Claude Code in the project. If the tree differs or the line is malformed, run that agent again. With no verdict line, it could not examine the code. Read why in its report: the code moved, there are uncommitted changes, the software would not run, a toolchain or secret was missing, or the spec was unreadable. Fix that cause and run the agent again. If the fix needed a commit or the code moved, go back to step 2 instead. Never enter the verdict yourself. |
| An agent reported blockers | Go to step 5. |
| `qa` is waiting for a test on real hardware | Give the owner the bench steps. `.house/try` can load the code onto a development board. When they report that every step passed, run `house verdict qa pass`, which asks them to confirm. If a step failed, run `house verdict qa blockers` and go to step 5. |

A `blockers` or `bench` result from any agent holds back the pass, even in a light check.

## 5. Fix blockers

1. Write a test that shows the problem, then fix it. If you believe a finding is wrong, show the owner the evidence and let them decide.
2. Commit, and go back to step 2. The new code needs the tests and every required agent again. If the last check was full, keep it full.

**After three rounds with blockers left, stop.** Tell the owner what remains, what you tried, and the choices: another approach, a smaller scope, or accepting the blocker.

Only the owner can accept a blocker. When they say so and give a reason, run `house accept "<reason>"`, which asks them to confirm. The reason is shown again when they approve the release. It covers every blocker on this exact code, so name them all first. It does not cover failed tests or a waiting bench test. To accept a failed bench step, `house verdict qa blockers` must be recorded first.
