---
name: stack
description: Use when a new project or a major new component needs a language, framework, database, runtime, chip or hosting choice, or when someone asks which technology fits a job. Also use when a stack is about to be assumed without a stated reason.
---

# Stack

A language or a framework is a tool. The job picks it. **Name the need that decides the choice before you name any technology.**

If the project already has a stack, keep it. This is for new projects and major new components.

## 1. Establish the need

Find out:

- what it must do
- its speed and memory limits
- where it runs
- how long it should live
- who maintains it

Read the spec and the repo first, and ask only what they do not answer. Then write one sentence: "The need that decides this is ...". For example: "It must answer a sensor interrupt within 10 microseconds on a chip with 64 KB of RAM."

If several needs compete, say which one wins and why. If no need is demanding, say that. Then upkeep and simplicity decide.

## 2. Compare two or three real options

A real option is one you would be willing to build. Do not add a weak one to make another look good. Compare all of them on these points, in this order:

1. **Fit for the job**, and performance where it matters.
2. **Library support:** what is needed exists and is maintained.
3. **Upkeep a year on:** upgrades, breaking changes, hosting, how hard it is to come back to.
4. **The owner's familiarity:** a cost to count, never the deciding factor.
5. **Codebase design:** the main parts, and what each one hides from the others.

Look up library health now: the latest release and its date, open issues that affect this project, and support for the target platform. Give the source and the date. Do not answer from memory. If you could not look something up, say so.

Packaging is a choice too. Include containers, a server or a cloud service only when a need calls for them.

## 3. Measure when performance decides

If the choice depends on speed, memory or size, build a small throwaway test of the critical part first. Run it on the target hardware, or the nearest thing available. Report the numbers and the conditions. Keep the test out of the project.

## 4. Recommend one

Say which option you would pick, which need decided it, and what would change your mind. Then stop: the owner chooses.

Explain unfamiliar options in terms they can judge: what everyday work feels like, what goes wrong, what it costs to learn. Compare with something they already know. Go slower for TypeScript and Rust.

## 5. Write it down

Write `docs/decisions/NNNN-<topic>.md`, using the next free number:

```markdown
# NNNN: <topic>

Date: YYYY-MM-DD

## Need
What decides this, with numbers where there are any.

## Options
Each option on the five points, with sources and measurements.

## Choice
What the owner chose.

## Reasons
Why this one, and why not the others.

## What would change it
The facts that would make this the wrong choice.
```

If you came here from superpowers:brainstorming, go back to it with the choice and continue with the design.
