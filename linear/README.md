# linear — drive linear.app from the terminal

Start work on an issue without leaving the shell: `branch` checks out the branch
Linear suggests for a ticket, `spec` writes the spec that says what to build,
`steps` writes the manual deploy steps that say what a human still has to do,
`work` carries them all the way to a pull request, and `show` / `list` / `open`
are the read-only companions that save (or, for `open`, shorten) a browser
round-trip.

```sh
# start on a ticket — creates jfolino/jar-42-… off an up-to-date main
uv run scripting/linear/linear.py branch JAR-42

# write the spec: specs/JAR-42.md, mirrored to a document on the issue
uv run scripting/linear/linear.py spec new
uv run scripting/linear/linear.py spec update      # after editing it

# is the spec tight enough to implement with nobody watching?
uv run scripting/linear/linear.py spec review

# the hand-run half: specs/JAR-42.manual_deploy_steps.md, its own document
uv run scripting/linear/linear.py steps new
uv run scripting/linear/linear.py steps sync       # after editing it

# the whole loop: branch → Claude implements the spec → commit → push → PR into main
uv run scripting/linear/linear.py work JAR-42

# what's on my plate
uv run scripting/linear/linear.py list --mine

# one issue, with its description
uv run scripting/linear/linear.py show JAR-42

# open the ticket you're standing on (the branch name says which) in the browser
uv run scripting/linear/linear.py open
```

| command  | what it does                                                       |
| -------- | ------------------------------------------------------------------ |
| `branch` | resolve the issue, then create/switch to its Linear branch name     |
| `spec`   | `new` / `update` / `sync` / `review` / `delete` the issue's spec — a markdown file synced to a Linear document (`sync` = whichever of new/update applies; `review` asks whether it's runnable unattended) |
| `steps`  | the same `new` / `update` / `sync` / `delete` over the issue's **manual deploy steps** — what a human runs by hand around the merge, in its own file and its own document |
| `work`   | `branch`, hand the issue **and both its documents** to Claude Code, then commit + push + open a PR |
| `show`   | print one issue — state, assignee, branch name, url, description    |
| `open`   | open an issue in the browser — no argument means the current branch's (`--print` for the URL alone) |
| `list`   | list issues (`--mine`, `--team`, `--state`, `--all`, `--limit`)     |

Stdlib only (no dependency to install), so `uv run` starts it cold in a blink.

## Shell aliases

The branch-defaulting commands are the ones worth a keystroke — they take no
argument, so they're aliases rather than functions of habit. Both run from the
repo root wherever you happen to be standing:

```sh
# ,ls — create-or-update the current branch's spec
,ls() {
  local root; root="$(git rev-parse --show-toplevel 2>/dev/null)"
  [ -f "$root/scripting/linear/linear.py" ] || root="$HOME/Code/ai"
  (cd "$root" && uv run scripting/linear/linear.py spec sync "$@")
}

# ,lm — create-or-update the current branch's manual deploy steps
,lm() {
  local root; root="$(git rev-parse --show-toplevel 2>/dev/null)"
  [ -f "$root/scripting/linear/linear.py" ] || root="$HOME/Code/ai"
  (cd "$root" && uv run scripting/linear/linear.py steps sync "$@")
}

# ,lo — open the current branch's issue in Linear
,lo() {
  local root; root="$(git rev-parse --show-toplevel 2>/dev/null)"
  [ -f "$root/scripting/linear/linear.py" ] || root="$HOME/Code/ai"
  (cd "$root" && uv run scripting/linear/linear.py open "$@")
}
```

The `git rev-parse` line is what makes them work from a worktree or a second
checkout: the spec belongs to the branch you're on, so the repo you're standing
in wins, and `~/Code/ai` is only the fallback for running them from elsewhere.

## Authentication

A **personal API key in `LINEAR_API_KEY`** — nothing is read from or written to
the repo, so there's no plaintext secret to gitignore and no SOPS decrypt in the
hot path.

1. Linear → Settings → Security & access → Personal API keys → **New API key**
2. `export LINEAR_API_KEY=lin_api_…` in `~/.zshrc` (then `source ~/.zshrc`)

**In CI it is a different key, belonging to a different Linear user.**
`ops-agent-work.yml` (JAR-141) reads `LINEAR_API_KEY` from the `agent` GitHub
Environment, and that value is a personal API key of the agent's own Linear
member, never yours. Two reasons, both about the day something goes wrong: the
issue history then says *agent* rather than you, and revoking that key stops the
agent without touching your terminal workflow. The script cannot tell the two
apart and doesn't try — which key it gets is the environment's business.

### `gh` and git, off the laptop

`work` needs `gh` able to reach this repository and git able to make a commit. On
a laptop that is `gh auth login` and whatever identity git already has. On the
agent's runner both come from the agent's **GitHub App**: its installation token
is `GH_TOKEN` (and the credential `actions/checkout` persists for the push), and
the job sets `git config user.name/email` to the App's `<slug>[bot]` identity.
The App token is the point, not a convenience — a PR opened with the default
`GITHUB_TOKEN` triggers no `pull_request` workflows, so it would arrive with no CI
at all. Both preconditions are checked before the agent starts (see below).

## Why the branch name comes from the API

`branch` does not build the name from the issue title. It reads the issue's
`branchName` field, which Linear derives from the workspace's branch-format
setting — the same string the Linear UI offers under "Copy git branch name".

That matters beyond tidiness: Linear links a pull request back to its issue by
matching that exact string, so a hand-rolled near-miss silently costs the PR↔issue
link (and the automatic status transitions that hang off it). One authority for
the format, and it's Linear.

## What `branch` does to your working tree

Given `JAR-42` it resolves the issue, then:

- **branch exists locally** → switches to it.
- **branch exists on `origin` only** → creates a local branch tracking it.
- **neither** → `git switch --create <branch> origin/<default>`, after a `git fetch`,
  so a new branch starts from current `main` rather than from wherever you happened
  to be standing. Override the base with `--from <ref>` (e.g. `--from HEAD` to stack
  on the branch you're already on).

It **refuses to run with a dirty working tree**, because switching would carry the
changes across into an unrelated branch. Commit, stash, or pass `--allow-dirty`.

Useful flags: `--dry-run` (say what would happen, run no git), `--print` (emit just
the branch name — `git switch -c "$(… branch JAR-42 --print)"`), `--no-fetch`.

## `spec` — spec-driven development, in one file per issue

A spec is **one markdown file, `specs/JAR-42.md`, mirrored to a Linear document
attached to the issue**. Two halves on purpose: the file is what the agent reads
and what the pull request diffs, the document is what's readable in the app next
to the ticket it belongs to. `spec` keeps them the same text.

```sh
uv run scripting/linear/linear.py spec new       # file from the template + the document
…edit specs/JAR-42.md…
uv run scripting/linear/linear.py spec update    # push the edits
uv run scripting/linear/linear.py spec delete    # remove the document
```

**No issue argument needed.** All three default to the issue named by the current
branch — `jfolino/jar-42-…` → `JAR-42` — since `branch`/`work` already put you on
the one branch that says which ticket you're standing on. Pass an identifier, URL
or UUID to override it, and expect an error on `main` or a detached HEAD.

`new` seeds the template from the issue (title, url, description under
*Problem*) and lays out the same five sections every time — Problem, Goal,
Non-goals, Design, Plan, Acceptance. That sameness *is* the framework; there is
no schema and nothing validates it. Unfilled `<placeholders>` are what `spec
update` counts to warn you that you're about to publish an untouched template.
It refuses to overwrite an existing file (`--force` starts over), and `--no-push`
writes the file without creating a document yet.

`update` is **one-way, local → Linear**. The file is the source of truth, so a
document edited in the app is overwritten by the next push, not merged. If you
want the app to be where it's written, write it there and paste it back.

`review` is the pass that belongs immediately before `work --headless`, and the
one command here that costs an agent run. It starts a Claude Code session on the
issue and its spec under `.claude/skills/spec-review/SKILL.md` — the same
procedure `/spec-review` runs in a session you're already in, kept in one place
so the two can't drift. The review resolves what the repo can already answer
(does that file exist, is there a pattern to copy, does CLAUDE.md decide it),
then reports only what's genuinely left.

```sh
uv run scripting/linear/linear.py spec review              # interactive: it asks, then edits the spec
uv run scripting/linear/linear.py spec review --headless   # gate: report only, exit 2 if not ready
```

Interactive, it puts the blockers to you and offers to fold the answers back
into `specs/JAR-42.md`. `--headless` is the scriptable half: it asks nothing,
edits nothing, prints a report whose first line is `VERDICT: READY` or
`VERDICT: NOT READY - <n> blockers`, and **exits 2** on the latter — so

```sh
uv run scripting/linear/linear.py spec review JAR-42 --headless \
  && uv run scripting/linear/linear.py work JAR-42 --headless --yes
```

only starts the unattended run on a spec that survived the gate. (Exit 1 stays
what it is everywhere else here: the command itself failed — no spec file, no
`claude` on PATH, no verdict line in the output.)

`delete` removes the document (Linear keeps it in the trash, and
`documentUnarchive` can bring it back); `--local` also deletes the file, and each
step asks first unless you pass `--yes`.

Every command takes `--dry-run`, which reads from Linear but writes nothing —
neither the file nor the document.

### How the file finds its document

Front matter, a three-key subset of YAML that costs no dependency to parse:

```markdown
---
issue: JAR-42
title: pnpm audit, pip-audit
document: 4f7c…            # filled in by the first push
---

# pnpm audit, pip-audit
…
```

The recorded `document:` id is the authority. If it's missing — a lost merge
hunk, a spec someone else started — `update` falls back to the one document on
the issue with a matching title and adopts it rather than creating a second.
Two documents sharing that title is the one case it can't decide, and it says so.

Both kinds share this machinery: `push_document` is `documentCreate` /
`documentUpdate` / `documentDelete` with `issueId`, nothing more exotic, and the
whole GraphQL surface is in that one function.

## `steps` — the manual deploy steps, in a second file per issue

The other half of an issue: **`specs/JAR-42.manual_deploy_steps.md`, mirrored to
its own document on the same ticket**. It is the ordered list of what a *human*
runs by hand around the merge — a credential minted in a console, a stack applied
out of band, a secret that has to exist before the branch lands.

```sh
uv run scripting/linear/linear.py steps new       # file from the template + the document
…edit specs/JAR-42.manual_deploy_steps.md…
uv run scripting/linear/linear.py steps sync      # push the edits
```

Same four subcommands as `spec`, same branch defaulting, same `--dry-run`, same
front matter — they are one implementation over a `DocKind`, not two, so a flag
added to one is a flag on both. The differences are three: where the file lives,
what the template says, and that the Linear document's title carries a
` — manual deploy steps` suffix. That last one is load-bearing rather than
cosmetic: `update` adopts an existing document by matching its title, so if both
kinds were called the same thing on one issue they would each adopt the other's
and overwrite it, silently, because both writes succeed.

**Why it isn't just a section of the spec.** The two are read at different times
by different readers. A spec is read once, before the work, by whoever (or
whatever) implements it. Deploy steps are followed one at a time afterwards,
often weeks later, often from the Linear issue on a phone rather than from a
checkout — and the failure they exist to prevent is *order*: a credential created
after the merge that needed to exist before it. So the template is sectioned by
when rather than by what — Before the merge, The merge, After the merge,
Verification, Rollback.

`steps` has **no `review`**. "Can this be implemented unattended" is a question
about what to build; these describe what a person does once it is built, so there
is nothing for the gate to be a gate on.

**Not every issue has one, deliberately.** A change that ships entirely through
CI needs no steps file, and an empty checklist is worse than an absent one — it
reads as "nothing to do here" when what it means is "nobody wrote it down". So
`work` never creates one for you; it tells the agent where the file goes and
leaves the judgement.

## What `work` does

`branch`, carried through to an open pull request. Five steps:

1. **Branch** off `main` — the branch is the one Linear named, so the PR↔issue
   link survives.
2. **Implement** — runs `claude "<the issue>"` as a normal interactive session.
   That's deliberate: the agent is told to ask rather than guess where the issue
   is under-specified, and it can only ask if you're sitting there. `--headless`
   swaps in `claude -p`, which cannot ask anything — reserve it for issues that
   have a spec. **If `specs/JAR-42.md` exists it goes into the prompt too**, as
   the half that wins where it and the issue body disagree, with instructions to
   edit the file if the implementation ends up diverging from it. The manual
   deploy steps go in as well: the file if it exists (edit it when the change
   adds or reorders a hand-step), and if it doesn't, a note saying where it goes
   should the work turn out to need one.
3. **Commit** everything the session left in the working tree, as
   `JAR-42 <issue title>` with the issue URL in the body.
4. **Push** the branch to `origin`.
5. **Open the PR** against `main`, titled after the issue, then ask whether to
   deploy the branch to a dev environment — `gh workflow run deploy-dev01.yml
   --ref <branch> -f environment=<env>`, one dispatch that applies
   `devops/envs/<env>` if anything under `devops/` changed and then ships the
   affected backends and frontends onto it.

It **stops there**. Merging to `main` deploys production through
`deploy-frontends.yml` / `infra-deploy.yml`, and the dev01 dispatch is a live
AWS change of its own — decisions this script doesn't get to make. `gh pr merge`
is one command away when you've read the diff.

### Answering the three questions up front

Everything after the agent finishes is a question — commit, push + PR, deploy to
dev01 — and each has its own flag pair, so a run can answer all three before it
starts and need no terminal at all:

| Question                     | Yes             | No            |
| ---------------------------- | --------------- | ------------- |
| Commit the tree?             | `--commit`      | `--no-commit` |
| Push and open the PR?        | `--pr`          | `--no-pr`     |
| Deploy, and to which env?    | `--deploy dev01`| `--no-deploy` |

`--yes` is shorthand for `--commit --pr` — the two ordinary steps — and
deliberately does *not* cover the third: that flag is about not being prompted
through the normal path, whereas dev01 deploys. Each pair is mutually exclusive;
asking for both halves is a mistake, not a preference, so argparse rejects it.

The `--no-` halves each stop the run cleanly at that point and exit 0 — the work
so far is kept (changes in the tree, or commits on the branch), and nothing later
can run without the step that was skipped. `--no-deploy` is the exception: it
skips only the question, since it is the last step anyway.

`--deploy` takes the environment name because there will eventually be more than
one — it becomes `-f environment=<env>` on the dispatch. The names it accepts are
read out of `deploy-dev01.yml`'s own `options:` list, so **adding a dev
environment stays one edit, in the workflow**, and a typo is caught before the
agent starts rather than an hour later. `jarrodfolino` is filtered out of that
list whatever the workflow says: production ships on a merge to `main`.

Asked rather than answered, one environment gets a plain y/N and two or more get
a named choice (`[dev01/dev02/N]`) — "yes" stops meaning anything once there is a
second one it could mean.

Without any of them, steps 3 and 4 ask; without a terminal on stdin (CI, a pipe)
an answer flag is *required* rather than assumed, so nothing pushes itself by
accident.

Preconditions, all checked before the agent starts rather than after it has
worked: a clean working tree (`--allow-dirty` to override), `claude` on PATH,
`gh` on PATH **and able to read this repository** (a repo read rather than
`gh auth status`, which fails on an App installation token because there is no
user behind it), a git commit identity (`git var GIT_AUTHOR_IDENT` — skipped under
`--no-commit`), and an `origin` remote. If the session
changes nothing, `work` says so and raises no PR.

Flags: `--base BRANCH` (PR target, default `main`), `--from REF` (base to
branch from, defaults to `--base`), `--headless`, `--dry-run`, `--no-fetch`,
`--allow-dirty`, plus the six answer flags above (`--yes` for the first two).

`--dry-run` prints every step — including the size of the prompt the agent would
get — and runs no git, no gh, and no claude.

## Issue references

Anywhere an issue is taken, all three forms work:

```
JAR-42  ·  jar-42                                       identifier (case-insensitive)
https://linear.app/jarrod-folino/issue/JAR-42/some-slug  the URL you copied
3f1a2b4c-1111-2222-3333-444455556666                     the UUID
```

## Adding a command

`graphql(query, variables)` is the whole client — it raises `LinearError` on both
HTTP failures and GraphQL's 200-with-`errors` responses. Add a `cmd_*` function and
register it as a subparser in `build_parser()`. The obvious next one is moving the
issue to In Progress when `work` starts (and to In Review when it opens the PR),
which needs an `issueUpdate` mutation and the team's workflow-state ids.
