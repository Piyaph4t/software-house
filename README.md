# house

A Claude Code plugin that works like a small software team. It takes any project, from a website to firmware, from idea to live along one path. The stack is chosen from what each project needs. Code is checked before it goes out, and you approve each release.

## Install

```sh
npx plugins add Piyaph4t/software-house
```

This needs Node.js. Or install with Claude Code itself:

```sh
claude plugin install house --marketplace Piyaph4t/software-house
```

If your version of Claude Code does not know `--marketplace`, use two steps:

```sh
claude plugin marketplace add Piyaph4t/software-house
claude plugin install house@claude-team
```

The machine needs:

- Claude Code 2.1.271 or later
- Python 3.10 or later, on Linux or macOS
- git
- the superpowers plugin: `claude plugin install superpowers@claude-plugins-official`

There are no other packages to install.

## The path

| Step | What happens | Result |
|---|---|---|
| 1. Understand | Claude asks what you want and why | Shared understanding |
| 2. Choose the stack | Two or three options compared on what the project needs. **You choose.** | A record in `docs/decisions/` |
| 3. Spec | Claude writes the design. **You approve it.** | A design document |
| 4. Build | Planned and built test-first | Working code on a branch |
| 5. Check | Your tests run, then separate agents review the code | A pass for that exact code |
| 6. Ship | The project's own release script runs. **You approve it.** | A live, healthy release |
| 7. Run | When something breaks, an agent looks for the cause | A diagnosis and a proposed fix |

A small fix goes straight to step 4. An existing project keeps its stack.

## Use it

Open Claude Code in a project folder and type `/house:project`. It works out which step the project is at and continues from there. You can also go straight to one step:

| Command | Use it to |
|---|---|
| `/house:project` | Start a project, continue one, or set up its `.house/` folder |
| `/house:stack` | Choose the technology for a new project or a major new part |
| `/house:check` | Test and review the code |
| `/house:ship` | Release it |
| `/house:incident` | Find out why something live is broken |

You can also just say what you want. Claude can start these steps itself.

## The `.house/` folder

Each project says how it is checked and shipped in a committed `.house/` folder. `/house:project` writes it with you. The plugin itself does not know how to deploy anything.

`.house/` belongs at the top of the repo, with one release per repo. A `ship` in a `.house/` folder further down is blocked, and a `rollback` there prompts you. A submodule or a separate repo has its own top.

| File | Purpose |
|---|---|
| `check` | Script. Runs the full test suite and linters. Exit 0 means pass. |
| `ship` | Script. Performs the release: deploy, flash, publish. Returns when the release has finished or its own time limit has passed. |
| `status` | Script, changes nothing. Exit 0 means the release is healthy. |
| `rollback` | Script, optional. Returns to the previous release. |
| `try` | Script, optional. Puts unreleased code on a development board or test environment, never on a live one. It needs no pass and no approval. |
| `logs` | Script, optional, changes nothing. Fetches recent logs. |
| `guarded` | Optional. Other commands that would release the project, one per line. |
| `docs-are-product` | Optional, empty. Add it when `docs/` or the README is part of what you release. Changes there then need a new check. |
| `SHIPPING.md` | In words: where it goes, prerequisites, where credentials are kept (never their values), what to do when it fails. |

Scripts must be executable. They can be in any language.

A `guarded` file looks like this:

```
# Pushing main deploys the site
git push origin main
git push origin HEAD:main
git push -u origin main
git push --set-upstream origin main
git push --force origin main
git push -f origin main
git push --force-with-lease origin main
gh pr merge
# A leading = means exactly this and nothing after it
= git push
= git push origin
= git push --force
= git push -f
= git push --force-with-lease
= git push -u origin
= git push origin HEAD
= git push -u origin HEAD
git push origin main:main
git push origin +main
```

Push a feature branch by name, because the `HEAD` lines block that spelling on every branch.

## Checks

| Change | What runs |
|---|---|
| New project, new feature, or anything sensitive | Full check: tests, reviewer, QA and security |
| Small fix | Light check: tests and reviewer |
| Only `docs/` or the root README | Nothing new. The earlier pass carries over. |

- Sensitive means input handling, access control, secrets, dependencies, network exposure, data storage or hardware timing.
- The first release always gets a full check. The reviewer can also turn a light check into a full one.
- A pass belongs to the exact code that was checked. It survives a merge that leaves the code the same. Any other code change needs a new check.
- Blockers from any agent hold back the pass, even in a light check. So does QA waiting for a test on real hardware.
- You can accept a blocker by giving a reason. You see the reason again when you approve the release.

The four agents are `house:reviewer`, `house:qa`, `house:security` and `house:ops`. They start fresh, without the conversation that produced the code.

## What prompts and what blocks

The plugin looks at each shell command Claude or its agents run in a project with a `.house/` folder. Other projects are left alone.

| Command | What happens |
|---|---|
| `.house/ship`, code passed and committed | You get a prompt |
| `.house/ship`, not passed or uncommitted changes | Blocked |
| `.house/ship` after commands in the same call that could change the code | Blocked. It must run on its own. |
| A command listed in `.house/guarded` | Blocked, with a pointer to `.house/ship` |
| `.house/rollback` | You get a prompt. No pass is needed. |
| One of the remote tools listed below | You get a prompt |
| `house accept` or `house verdict` | You get a prompt, because these are your decisions |
| Anything else | Nothing changes |

Only these remote tools prompt:

- `ssh`, `scp`, `sftp`, `mosh`, `tailscale ssh`, and `rsync` to or from another machine
- `kubectl`, `helm`, `ansible`, `ansible-playbook`, `terraform`, and `docker` when it is pointed at another host or context
- `flyctl`, `fly`, `vercel`, `wrangler`, `railway`

Other commands can change a remote system without a prompt. See Limits.

In bypass-permissions mode, everything that would prompt is blocked instead, on purpose, so that nothing goes out without your yes. Switch permission mode, or run the command yourself in a terminal.

## The `house` command

The skills use this command for you. Claude can run it by name. In your own terminal, use its full path, `house/bin/house` in this folder.

| Command | What it does |
|---|---|
| `house where` | Shows what the plugin knows about this repo |
| `house check` | Runs `.house/check`, stores the result and lists the agents needed. Add `--light` for a small fix. |
| `house status` | Says whether this code has passed, and what is missing. `.house/status` is different: it says whether the live release is healthy. |
| `house accept "<reason>"` | Accepts the blockers found in this code |
| `house verdict qa pass` | Records that your hardware test passed |
| `house shipped` | Needs a pass. Runs `.house/status` and, if the release is healthy, tags it `shipped/<date>-<n>`. |
| `house tree` | Prints the identifier of the committed code |

Results are kept inside the project's git directory and are not committed. Release tags are local.

## Limits

- **It guards against mistakes. It is not a security boundary.** A command that is disguised well enough gets past it.
- **Guarded lines match by prefix.** `git push --force origin main` gets past a line that says `git push origin main`. List every form in use. A push spelled in a way the list does not have, such as with the flags in another order, is not stopped, and branch protection on the server is the sure way.
- **Only a known list of remote tools prompts.** `curl`, database clients such as `psql`, and cloud tools such as `aws`, `gcloud` and `gh` run without one, even when they change or delete something. If one of them releases your project, list that command in `guarded`.
- **Some ways of starting a command are not recognised:** through `xargs`, `find -exec` or `watch`, or from a shell array.
- **Sending the output of `.house/ship` into a project file is not stopped.** It could empty that file just before the release. Log outside the project, or to an ignored file.
- **The pass covers the commit.** Ignored files, such as an old `dist/`, are not checked, so `ship` must build fresh.
- **It only sees commands run through Claude.** What you type in your own terminal, or merge on a website, is not checked.
- **Nothing watches while Claude is closed.** There is no monitoring and there are no alerts. The ops agent works when you ask.

## Working on the plugin

Clone the repo and load your local copy for one session:

```sh
claude --plugin-dir ./house
```

Run the tests and the validator from the same folder:

```sh
python3 -m unittest discover -s tests -v
claude plugin validate .
claude plugin validate house
```

The logic is in `house/lib/house_lib/`. The skills and agents are plain Markdown in `house/skills/` and `house/agents/`.

## License

[MIT](LICENSE)
