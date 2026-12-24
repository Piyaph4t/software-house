---
name: project
description: Use when starting a new project, picking an existing one back up, asking what comes next in it, or setting up how it is checked and shipped. Also use when a repo has no .house/ folder and is about to be checked or released.
---

# Project

Take a project from idea to live, one step at a time: understand, choose the stack, spec, build, check, ship, run.

"Owner" means the person you work for. They approve the spec and each release.

## Find the step

1. Look for the superpowers skills in your list of available skills. If they are missing, tell the owner this plugin needs them, and stop.
2. Run `house where`. It prints the repo root, the files in `.house/`, whether there are uncommitted changes, and the last release tag. If this is not a git repo yet, agree with the owner on a folder and run `git init` there. After you create a project in another folder, or move to one, stop and ask the owner to open Claude Code there before you go on: check results are only recorded for the project the session was opened in.
3. Read the repo: README, specs, plans, decisions, recent commits, open branches. Look in `docs/incidents/` for a note with `Status: open`. If there is one, go to `house:incident` before anything in the table.
4. Tell the owner which step the project is at and what showed you that. Then continue from there.

| Found | Next |
|---|---|
| New idea, or a new feature | superpowers:brainstorming. For a new project or a major new component, use `house:stack` when it reaches the approaches. The owner approves the spec there. |
| Approved spec, no plan | superpowers:writing-plans |
| Plan unfinished | The superpowers execution skill the owner chose |
| Built, not passed (`house status` says what is missing) | `house:check` |
| Passed, not released | Merge as the owner chooses, then `house:ship`. Where merging deploys, go straight to `house:ship`. |
| Released and something is wrong | `house:incident` |
| Released and healthy | Say so, and ask what they want next |

The code is released when nothing but documentation differs between the last release tag and HEAD. If `.house/docs-are-product` exists, documentation counts as a difference too, except notes in `docs/incidents/`.

## Two shortcuts

- **Small fix:** if the whole change can be described in one message, go straight to building. Use superpowers:test-driven-development, then `house:check`, which can be light. No spec and no plan.
- **Existing project:** it keeps its stack. Use `house:stack` only for a new project or a major new component.

## Building

Keep the reviews superpowers runs after each task. Skip its final whole-branch review, because `house:check` replaces it. Go to `house:check` when the last task is done, before superpowers:finishing-a-development-branch.

Where a push or merge to main deploys, the merge is the release. Take the latest main into the branch before `house:check`, and leave the merge to `house:ship`. If a merge changes the code, `house status` no longer says `passed`. Check again before shipping.

## Set up `.house/`

Do this before the first check if the folder or a required file is missing.

`.house/` belongs at the top of the repo, with one release per repo. A `ship` in a folder below it is refused.

1. Write `check` from the test and lint commands this project really uses. Run them first to see that they work.
2. Ask the owner once how this project ships: where it goes, what triggers a release, how to tell that it is healthy, and how to undo it. Skip what the repo already answers.
3. Write the other files from the answers. Fit them to this project; do not bring in a deployment tool it does not need.
4. Show the owner every file before its first use. Then make the scripts executable and commit the folder.

| File | Needed | Rules |
|---|---|---|
| `check` | yes | Runs the full test suite and linters. Exit 0 means pass. Leaves no uncommitted files behind. |
| `ship` | yes | Performs the release. Builds from the commit, in a clean export or after removing old build output, and never releases a build left from earlier. Returns only when the release has finished or its own time limit has passed. Exits non-zero on failure. Makes no commits, because they would be unchecked code. The one exception is a pinned pull request merge (see below), because its result is the code that was checked. |
| `status` | yes | Exit 0 means the release is healthy. Never changes anything. |
| `SHIPPING.md` | yes | Where it goes, prerequisites, where credentials are kept (never their values), what to do when it fails, and whether a release can be undone. |
| `rollback` | if possible | Returns to the previous release. |
| `try` | optional | Puts unreleased code on a development board or test environment. Never reaches a live system. |
| `logs` | optional | Fetches recent logs. Never changes anything. |
| `guarded` | optional | Other commands that would release this project, one per line. |
| `docs-are-product` | optional | Empty file. Add it when `docs/` or the README is itself released, so that changes there need a new check. |

`guarded` lines match from the start of a command, so `git push origin main` also covers `git push origin main --tags`. It does not cover `git push --force origin main`: list every form in use. Start a line with `=` for an exact match. `= git push` guards a bare push and still allows `git push -u origin feature`. Lines starting with `#` are comments.

### When a push or merge to main deploys

`ship` must publish only the code that was checked:

- **Normally:** `git push origin HEAD:main`. This creates no commit, and git refuses it if main has moved. Never force it.
- **If the project only allows merging through a pull request:** fetch, and stop unless `git merge-base --is-ancestor origin/main HEAD` succeeds. Then merge with `gh pr merge --match-head-commit "$(git rev-parse HEAD)"`, which pins the checked commit, plus `--merge`, `--squash` or `--rebase`. With a merge queue this only queues, so wait until `gh pr view --json state` says `MERGED` before going on, and fail if the time limit passes. End on the updated main branch, so that the release tag lands there.

If the push or merge is refused, nothing went out. Read the reason. If main has moved, take it in, check again, then ship. Branch protection or an unpushed branch can also refuse: fix that cause instead.

Put these lines in `guarded`, with the project's own branch and remote if they differ:

```
= git push
= git push origin
git push origin main
git push origin HEAD:main
git push -u origin main
git push --set-upstream origin main
git push --force origin main
git push -f origin main
git push --force-with-lease origin main
= git push --force
= git push -f
= git push --force-with-lease
= git push -u origin
= git push origin HEAD
= git push -u origin HEAD
git push origin main:main
git push origin +main
gh pr merge
```

Push a feature branch by name, because the `HEAD` lines block that spelling on every branch. Warn the owner that a merge on a website is not checked.
