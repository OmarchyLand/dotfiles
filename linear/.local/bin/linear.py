#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Drive linear.app from the terminal — chiefly, start work on an issue.

    uv run scripting/linear/linear.py branch JAR-42

Fetches the issue, then checks out the branch Linear itself suggests for it
(`jfolino/jar-42-setup-aws-and-github-oidc`). The name is **not** constructed
here: it comes from the issue's `branchName` field, which Linear derives from
the workspace's branch-format setting. Building it locally would drift the day
that setting changes, and — more to the point — Linear matches a pull request
back to its issue by that exact string, so a hand-rolled near-miss silently
costs the PR↔issue link. One authority, and it isn't this script.

`work` is `branch` carried through to a pull request: it branches, hands the
issue to Claude Code in an interactive session (so the agent can ask its
clarifying questions), then commits, pushes, and opens a PR against `main`.

    uv run scripting/linear/linear.py work JAR-42

It stops at the open PR, then asks one last question: whether to deploy the
branch to a dev environment (`gh workflow run deploy-dev01.yml --ref <branch> -f
environment=dev01`, which applies `devops/envs/<env>` and then ships the apps
onto it — `--deploy <env>` answers it up front). That and merging
the PR to `main` are both live AWS changes, and so a human's call rather than a
script's.

Other commands are the read-only companions that make the first one usable
without a browser round-trip:

    uv run scripting/linear/linear.py list --mine     # what's on my plate
    uv run scripting/linear/linear.py show JAR-42     # title, state, body
    uv run scripting/linear/linear.py open            # this branch's issue, in Linear

`spec` is the spec-driven half: one markdown file per issue in `specs/`, kept in
sync with a Linear **document attached to that issue**, so the same text is
reviewable in the app and diffable in the repo.

    uv run scripting/linear/linear.py spec new        # specs/JAR-42.md + the doc
    …edit specs/JAR-42.md…
    uv run scripting/linear/linear.py spec update     # push the edits
    uv run scripting/linear/linear.py spec sync       # whichever of the two applies
    uv run scripting/linear/linear.py spec review     # is it tight enough to run headless?
    uv run scripting/linear/linear.py spec delete     # remove the doc

`steps` is the same four commands over a second file per issue,
`specs/JAR-42.manual_deploy_steps.md`, mirrored to its own document on the
issue: the ordered list of what a **human** runs by hand around the merge — a
credential minted in a console, a stack applied out of band, a secret set before
the branch lands. It exists separately from the spec because it is read at a
different time by a different reader: the spec is read once, before the work;
the steps are followed one at a time at deploy time, often from the Linear issue
rather than from a checkout.

    uv run scripting/linear/linear.py steps new        # the file + the doc
    uv run scripting/linear/linear.py steps sync       # push the edits

Issues whose change ships entirely through CI need no steps file, and an empty
checklist is worse than an absent one — so `new` is deliberately not run for you.

`spec review` is the pass that belongs before `work --headless`: it hands the
spec to Claude Code under the `spec-review` procedure, which digs out what the
repo can already answer and puts what's left to you. `--headless` turns the same
review into a gate — it asks nothing, prints the report, and exits 2 when the
spec still has blockers, so `review && work` only ever runs on a ready spec.

`open` and every `spec` / `steps` command default to the issue named by the
**current branch** (`jfolino/jar-42-…` → JAR-42), because the branch is already the one
thing that says which ticket you're standing on. Pass an issue to override it.

Authentication is a **personal API key in `LINEAR_API_KEY`**. Mint one at
Linear → Settings → Security & access → Personal API keys, and export it from
your shell profile (or devbox). Nothing is read from or written to the repo:
the key never lands in a file here, so there is no plaintext secret to
gitignore and no SOPS decrypt in the hot path.

Stdlib only, deliberately — same reasoning as `db_seed/client.py`. A one-shot
developer command shouldn't have to resolve a dependency tree before it can
tell you a branch name.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import NamedTuple

API_URL = "https://api.linear.app/graphql"
TIMEOUT = 30

# `work` branches from, and raises its pull request against, `main`. That is
# the release target the pipelines key off — deploy-frontends.yml and
# infra-deploy.yml both apply production on a push to it — so it is what a
# branch's diff should be reviewed against. Override with --base.
PR_BASE = "main"

# The workflow that deploys one branch's whole stack to a non-production
# environment — infra first if anything under devops/ changed, then the backends
# and frontends. Dispatched with `--ref <branch>`, which is why there is no dev
# branch here any more: `develop` used to be force-pushed to the current branch
# because a push to it was the only way to apply devops/envs/dev01, and JAR-151
# removed that trigger. The file is still named for the one environment that
# existed when it was written; the environment it targets is an input.
DEPLOY_WORKFLOW = "deploy-dev01.yml"

# Which environment it targets when nothing says otherwise. The real list comes
# from the workflow (see `deploy_environments`); this is only the fallback for
# when that file can't be read, and the one `--deploy` names most often.
DEPLOY_DEFAULT_ENV = "dev01"

# Production. Named here for one purpose: to be excluded. `deploy-dev01.yml`'s
# `options:` list is what actually keeps production off this path, and this is
# the belt to that braces — if the name ever appears there, it is a bug in the
# workflow and not something this script should offer to dispatch.
PRODUCTION_ENV = "jarrodfolino"

# Specs live in one flat directory at the repo root, named for the issue, so
# `specs/JAR-42.md` is findable from the branch name alone and shows up in the
# diff of the PR that implements it. The manual deploy steps sit beside it as
# `specs/JAR-42.manual_deploy_steps.md` — same directory, same naming rule, so
# both are reachable from the branch name and both are reviewed in the same PR.
SPEC_DIR = "specs"

# JAR-42, jar-42 — the human identifier Linear shows everywhere.
IDENTIFIER_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)-(\d+)$")
# https://linear.app/<workspace>/issue/JAR-42/<slug>
URL_RE = re.compile(r"/issue/([A-Za-z][A-Za-z0-9_]*-\d+)", re.IGNORECASE)
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
# The identifier inside a Linear branch name: jfolino/jar-42-some-slug → jar-42.
# Anchored to a path boundary and followed by a separator so the slug's own
# words ("…-v2") can't be read as the ticket.
BRANCH_ISSUE_RE = re.compile(r"(?:^|/)([A-Za-z][A-Za-z0-9_]*?)-(\d+)(?:-|$)")

ISSUE_FIELDS = """
    identifier
    title
    branchName
    url
    state { name type }
    assignee { displayName }
    team { key }
"""


class LinearError(RuntimeError):
    """Anything the API refuses, plus a missing key or an unknown issue."""


class GitError(RuntimeError):
    """A git command that exited non-zero, or a precondition git can't fix."""


class ToolError(RuntimeError):
    """An external command `work` needs (gh, claude) is missing or unusable."""


# --------------------------------------------------------------------------- API


def _api_key() -> str:
    key = os.environ.get("LINEAR_API_KEY", "").strip()
    if not key:
        raise LinearError(
            "LINEAR_API_KEY is not set.\n"
            "Mint a personal API key at Linear → Settings → Security & access →\n"
            "Personal API keys, then export it (e.g. in ~/.zshrc):\n"
            "    export LINEAR_API_KEY=lin_api_…"
        )
    return key


def graphql(query: str, variables: dict | None = None) -> dict:
    """POST a query and return `data`, turning GraphQL's 200-with-errors into a raise."""
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(
        API_URL,
        data=body,
        method="POST",
        headers={
            "Authorization": _api_key(),
            "Content-Type": "application/json",
            "User-Agent": "jarrodfolino-linear-cli",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            payload = json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace").strip()
        hint = "\n(a 400/401 here is usually an expired or mistyped LINEAR_API_KEY)" if exc.code in (400, 401) else ""
        raise LinearError(f"Linear API → {exc.code} {exc.reason}\n{detail[:800]}{hint}") from None
    except urllib.error.URLError as exc:
        raise LinearError(f"Linear API unreachable: {exc.reason}") from None
    except ValueError:
        raise LinearError("Linear API returned a non-JSON body") from None

    # GraphQL reports field-level failures inside a 200.
    if payload.get("errors"):
        messages = "; ".join(e.get("message", str(e)) for e in payload["errors"])
        raise LinearError(f"Linear API: {messages}")
    return payload.get("data") or {}


def resolve_issue(ref: str, extra_fields: str = "") -> dict:
    """Look up one issue from an identifier (`JAR-42`), an issue URL, or a UUID."""
    ref = ref.strip()
    fields = ISSUE_FIELDS + extra_fields

    if url_match := URL_RE.search(ref):
        ref = url_match.group(1)

    if UUID_RE.match(ref):
        data = graphql("query ($id: String!) { issue(id: $id) { %s } }" % fields, {"id": ref})
        issue = data.get("issue")
        if not issue:
            raise LinearError(f"no issue with id {ref}")
        return issue

    match = IDENTIFIER_RE.match(ref)
    if not match:
        raise LinearError(
            f"can't read {ref!r} as an issue — pass an identifier (JAR-42), an issue URL, or a UUID"
        )
    team_key, number = match.group(1).upper(), float(match.group(2))

    # The identifier is team key + number, so that's the filter. (`issue(id:)`
    # is documented for UUIDs; this path stays true regardless of whether it
    # also happens to accept identifiers.)
    query = """
        query ($team: String!, $number: Float!) {
          issues(filter: { team: { key: { eq: $team } }, number: { eq: $number } }, first: 1) {
            nodes { %s }
          }
        }
    """ % fields
    nodes = graphql(query, {"team": team_key, "number": number}).get("issues", {}).get("nodes", [])
    if not nodes:
        raise LinearError(f"no issue {team_key}-{int(number)} (wrong team key, or no access to it)")
    return nodes[0]


# --------------------------------------------------------------------------- git


def git(*args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} → {proc.returncode}\n{(proc.stderr or proc.stdout).strip()}")
    return proc.stdout.strip()


def git_ok(*args: str) -> bool:
    """Run a git predicate (`rev-parse --verify`, …) for its exit status alone."""
    return subprocess.run(["git", *args], capture_output=True, text=True).returncode == 0


def require_repo() -> None:
    if not git_ok("rev-parse", "--git-dir"):
        raise GitError("not inside a git repository")


def has_remote(name: str = "origin") -> bool:
    return name in git("remote", check=False).splitlines()


def repo_root() -> Path:
    require_repo()
    return Path(git("rev-parse", "--show-toplevel"))


def current_issue_ref() -> str:
    """The issue the checked-out branch belongs to, read back out of its name.

    `branch`/`work` put you on the name Linear chose, which embeds the
    identifier — so on a branch, "which ticket is this?" needs no argument and
    no local state file. Off one (main, a detached HEAD), it can't be answered,
    and the caller has to say.
    """
    require_repo()
    branch = git("rev-parse", "--abbrev-ref", "HEAD", check=False)
    match = BRANCH_ISSUE_RE.search(branch) if branch and branch != "HEAD" else None
    if not match:
        raise GitError(
            f"can't tell which issue branch {(branch or 'HEAD')!r} is for — "
            "pass the issue explicitly (e.g. JAR-42)"
        )
    return f"{match.group(1).upper()}-{match.group(2)}"


def default_branch() -> str:
    """The remote's HEAD (origin/main → main), falling back to whatever exists locally."""
    head = git("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False)
    if head.startswith("refs/remotes/origin/"):
        return head.removeprefix("refs/remotes/origin/")
    for candidate in ("main", "master"):
        if git_ok("rev-parse", "--verify", f"refs/heads/{candidate}"):
            return candidate
    return "main"


def working_tree_dirty() -> bool:
    return bool(git("status", "--porcelain", check=False))


def checkout(branch: str, base: str, *, fetch: bool, dry_run: bool) -> str:
    """Switch to `branch`, creating it off `base` if it doesn't exist yet.

    Returns a one-line description of what was (or would be) done.
    """
    local_exists = git_ok("rev-parse", "--verify", f"refs/heads/{branch}")
    remote_ref = f"refs/remotes/origin/{branch}"

    if fetch and has_remote() and not local_exists:
        # One fetch covers both questions: is the branch already pushed, and is
        # our copy of the base current enough to branch from.
        if not dry_run:
            git("fetch", "--quiet", "origin", check=False)

    remote_exists = git_ok("rev-parse", "--verify", remote_ref)

    if local_exists:
        action, cmd = f"switched to existing branch {branch}", ["switch", branch]
    elif remote_exists:
        action = f"created {branch} tracking origin/{branch}"
        cmd = ["switch", "--track", f"origin/{branch}"]
    else:
        base_ref = f"origin/{base}" if has_remote() and git_ok("rev-parse", "--verify", f"refs/remotes/origin/{base}") else base
        if not git_ok("rev-parse", "--verify", base_ref):
            raise GitError(f"base ref {base_ref!r} doesn't exist — pass --from with one that does")
        action = f"created {branch} from {base_ref}"
        cmd = ["switch", "--create", branch, base_ref]

    if dry_run:
        return f"[dry-run] would have {action}\n[dry-run]   git {' '.join(cmd)}"
    git(*cmd)
    return action


def commits_ahead(base: str) -> int:
    """How many commits this branch has that `base` doesn't — i.e. is there
    anything to open a pull request about."""
    base_ref = f"origin/{base}" if git_ok("rev-parse", "--verify", f"refs/remotes/origin/{base}") else base
    out = git("rev-list", "--count", f"{base_ref}..HEAD", check=False)
    return int(out) if out.isdigit() else 0


# --------------------------------------------------------------------- external tools


def require_tool(name: str, hint: str) -> str:
    path = shutil.which(name)
    if not path:
        raise ToolError(f"{name} is not on PATH — {hint}")
    return path


def open_url(url: str) -> bool:
    """Hand a URL to the desktop's browser; False if there was nothing to hand
    it to (a headless box, an unset BROWSER). `webbrowser` rather than a
    hard-coded `open`/`xdg-open` — it's stdlib, and it already knows the
    difference between the platforms."""
    try:
        return webbrowser.open(url)
    except webbrowser.Error:
        return False


def gh(*args: str, check: bool = True) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise ToolError(f"gh {' '.join(args)} → {proc.returncode}\n{(proc.stderr or proc.stdout).strip()}")
    return proc.stdout.strip()


def require_gh() -> None:
    """gh present *and* able to reach this repository — `gh pr create` fails
    deep into the run otherwise, after the branch and commits already exist.

    A read of the repo rather than `gh auth status`: in CI the credential is a
    GitHub App installation token in GH_TOKEN (ops-agent-work.yml, JAR-141),
    which has no user behind it, and `auth status` asks who the user is. The
    repo read answers the question that matters for both a laptop login and
    that token — can this credential see the repository the PR goes to.
    `{owner}/{repo}` is gh's own placeholder, filled from the `origin` remote.
    """
    require_tool("gh", "install it with `brew install gh`")
    probe = subprocess.run(["gh", "api", "repos/{owner}/{repo}", "--silent"], capture_output=True, text=True)
    if probe.returncode != 0:
        raise ToolError(
            "gh can't reach this repository — run `gh auth login`, or in CI set GH_TOKEN\n"
            f"{(probe.stderr or probe.stdout).strip()}"
        )


def require_git_identity() -> None:
    """A commit author, checked before the agent runs rather than discovered by
    the `git commit` after it. A laptop has one in ~/.gitconfig; a bare runner
    has none, which is why ops-agent-work.yml sets the App's bot identity
    first — and this is what fails loudly if a job forgets to.

    `git var` rather than reading `user.name` / `user.email`: git also derives
    an identity from the account name and hostname when neither is configured,
    which is enough on a Mac and not in a container. `git var` applies the same
    rules `git commit` will, so it passes exactly when the commit would."""
    for ident in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        proc = subprocess.run(["git", "var", ident], capture_output=True, text=True)
        if proc.returncode != 0:
            raise GitError(
                "git has no commit identity here — `work` commits the session's changes, so it needs one.\n"
                "Set it with `git config user.name …` and `git config user.email …`.\n"
                f"{proc.stderr.strip()}"
            )


def existing_pr(branch: str) -> str | None:
    """The URL of an open pull request already raised from `branch`, if any."""
    out = gh("pr", "list", "--head", branch, "--state", "open", "--json", "url", "--limit", "1", check=False)
    try:
        nodes = json.loads(out or "[]")
    except ValueError:
        return None
    return nodes[0]["url"] if nodes else None


def confirm(question: str, *, assume_yes: bool) -> bool:
    """Ask before anything leaves the machine. A non-interactive stdin (CI, a
    pipe) is not a yes — it's a reason to require --yes explicitly."""
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        raise ToolError(f"{question} — stdin isn't a terminal, so pass --yes to answer up front")
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def deploy_environments() -> list[str]:
    """The environments `DEPLOY_WORKFLOW` will accept, read from its own
    `options:` list.

    Derived rather than restated, because that list is the control that keeps
    production off this path (point 1 in the workflow's header) and a second copy
    of it here would be a second thing to forget. Adding a dev environment stays
    one edit, in the workflow.

    A workflow that can't be read or parsed falls back to the default instead of
    failing: GitHub validates the choice server-side anyway, so the worst case is
    a worse error message, not a wrong deploy.
    """
    path = repo_root() / ".github" / "workflows" / DEPLOY_WORKFLOW
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return [DEPLOY_DEFAULT_ENV]

    found: list[str] = []
    for i, line in enumerate(lines):
        match = re.match(r"^\s*options:\s*(.*)$", line)
        if not match:
            continue
        if inline := match.group(1).strip():
            # `options: [dev01, dev02]`
            found = [e.strip().strip("'\"") for e in inline.strip("[]").split(",")]
        else:
            # `options:` followed by `- dev01` lines
            for item in lines[i + 1:]:
                entry = re.match(r"^\s*-\s*(.+?)\s*$", item)
                if not entry:
                    if item.strip() and not item.lstrip().startswith("#"):
                        break
                    continue
                found.append(entry.group(1).strip("'\""))
        break

    return [e for e in found if e and e != PRODUCTION_ENV] or [DEPLOY_DEFAULT_ENV]


def deploy_command(branch: str, env: str) -> str:
    """The dispatch, as you'd type it — printed so a failed run can be redone by
    hand, and so the question says exactly what answering yes will do."""
    return f"gh workflow run {DEPLOY_WORKFLOW} --ref {branch} -f environment={env}"


def ask_deploy_environment(branch: str) -> str | None:
    """Which environment to deploy `branch` to, or None for "don't".

    A single environment gets a plain y/N — that's the shape of the question
    today. Two or more get a named choice instead, because "yes" stops meaning
    anything the moment there is a second one to mean.
    """
    environments = deploy_environments()
    try:
        if len(environments) == 1:
            env = environments[0]
            answer = input(f"Deploy {branch} to {env} now ({deploy_command(branch, env)})? [y/N] ")
            return env if answer.strip().lower() in ("y", "yes") else None

        listed = "/".join(environments)
        while True:
            answer = input(f"Deploy {branch} to which environment? [{listed}/N] ").strip().lower()
            if answer in ("", "n", "no"):
                return None
            if answer in environments:
                return answer
            print(f"  not one of {listed} — or N to deploy nowhere")
    except EOFError:
        return None


def offer_deploy(branch: str, *, env: str | None, never: bool, dry_run: bool) -> None:
    """Ask whether to deploy `branch` to a dev environment, and dispatch on a yes.

    Asked last, after the pull request is already open, and asked every time: it
    applies `devops/envs/<env>` and ships the branch's apps to a live AWS
    account. It is deliberately *not* covered by `--yes` — that flag is about
    not being prompted through the normal path, whereas this deploys.
    `--deploy <env>` is the way to answer it up front, and `env` here is that
    answer: a name means yes-to-that-environment, None means ask.

    A non-interactive run declines rather than raising: the PR has succeeded by
    this point, and failing here would report the whole run as a failure.

    The branch has to be pushed for this to work — `gh workflow run --ref` names
    a ref on the remote — which it is, since this is only called after the push.
    """
    if never:
        return

    if dry_run:
        if env:
            print(f"[dry-run] would have dispatched: {deploy_command(branch, env)} (--deploy {env})")
        else:
            print(f"[dry-run] would have asked which environment to deploy {branch} to "
                  f"({'/'.join(deploy_environments())}, or none)")
        return

    if env:
        print(f"Deploying {branch} to {env} (--deploy {env})")
    elif not sys.stdin.isatty():
        print("didn't deploy — pass --deploy <env> to do it in a non-interactive run")
        return
    else:
        env = ask_deploy_environment(branch)
        if env is None:
            print("deployed nowhere")
            return

    # Reported rather than raised, for the same reason the non-interactive path
    # declines: the PR is already open, so a failed dispatch is a thing to go and
    # do by hand, not a reason to call the whole run a failure. The usual cause
    # is the workflow file not being on the default branch yet — GitHub only
    # exposes a workflow_dispatch once it is.
    try:
        gh("workflow", "run", DEPLOY_WORKFLOW, "--ref", branch, "-f", f"environment={env}")
    except ToolError as exc:
        print(f"couldn't dispatch the deploy: {exc}")
        print(f"run it yourself with: {deploy_command(branch, env)}")
        return
    print(f"dispatched {DEPLOY_WORKFLOW} on {branch} → {env} — "
          f"follow it with `gh run list --workflow {DEPLOY_WORKFLOW}`")


# --------------------------------------------------------------------------- specs


class SpecError(RuntimeError):
    """A spec file that's missing, malformed, or out of step with Linear."""


# The skeleton a new spec starts from. Placeholders are `<…>` so `spec update`
# can tell an unedited template from a written one and say so before pushing.
SPEC_TEMPLATE = """\
# {title}

[{identifier}]({url})

## Problem

{description}

## Goal

<the state this leaves the repo in, in a paragraph — not a list of tasks>

## Non-goals

- <what this deliberately doesn't do, so the PR review doesn't ask for it>

## Design

<the shape of the change: which files/stacks, what data flows where, which
existing conventions it follows>

## Plan

- [ ] <step>

## Acceptance

- [ ] <an observable check that says this is done>
"""

# The manual half. Sectioned by WHEN rather than by what, because the thing that
# goes wrong with hand-steps is order — a credential created after the merge that
# needed to exist before it — and a checklist that reads top to bottom is the
# cheapest way to make that visible. Every placeholder is one line: the warning
# in `warn_on_placeholders` matches within a line, so a `<…>` wrapped across two
# would ship unnoticed.
STEPS_TEMPLATE = """\
# Manual deploy steps — {title}

[{identifier}]({url})

Everything here is run by a human, in this order. CI does the rest — a step that
turns out to be CI's job belongs in a workflow, not on this list.

## Before the merge

- [ ] <a step that has to happen first — the command, and what proves it worked>

## The merge

- [ ] <what merging actually triggers, so no deploy is a surprise>

## After the merge

- [ ] <what only becomes possible once the code is on main>

## Verification

- [ ] <an observable check, with the command that shows it>

## Rollback

<what to do if a step above fails halfway — "nothing to undo" is a valid answer>
"""

PLACEHOLDER_RE = re.compile(r"<[a-z][^>\n]*>")

# Front matter is deliberately a three-key, `key: value` subset of YAML rather
# than real YAML: it exists so the file can remember which Linear document it
# is, and a parser for that shouldn't cost a dependency.
FRONT_MATTER_KEYS = ("issue", "title", "document")


class DocKind(NamedTuple):
    """One of the two per-issue markdown files this script keeps in step with Linear.

    Both live in `specs/`, both are one file <-> one document on the issue, and
    both are pushed the same way. Only the fields below differ, so `spec new`
    and `steps new` are one function reading a different kind off the argparse
    namespace rather than two copies free to drift apart.

    `title_suffix` is load-bearing rather than decoration. `resolve_document`
    adopts an existing document by matching its title, so two kinds sharing one
    title on the same issue would each adopt the other's and overwrite it on the
    next push — silently, because both writes succeed.
    """

    name: str          # the subcommand, and the word every message uses
    suffix: str        # specs/<ID><suffix>.md
    title_suffix: str  # appended to the issue title to name the Linear document
    template: str      # what `new` writes
    summary: str       # one line, for --help


SPEC = DocKind(
    name="spec",
    suffix="",
    title_suffix="",
    template=SPEC_TEMPLATE,
    summary="the spec that says what to build",
)

STEPS = DocKind(
    name="steps",
    suffix=".manual_deploy_steps",
    title_suffix=" — manual deploy steps",
    template=STEPS_TEMPLATE,
    summary="the steps a human runs by hand around the merge",
)


def doc_path(kind: DocKind, identifier: str) -> Path:
    return repo_root() / SPEC_DIR / f"{identifier}{kind.suffix}.md"


def doc_title(kind: DocKind, issue: dict) -> str:
    """What the Linear document is called — the issue's title, plus the kind's
    suffix so the two documents on one issue can't be mistaken for each other."""
    return f"{issue['title']}{kind.title_suffix}"


def split_front_matter(text: str) -> tuple[dict, str]:
    """`(metadata, body)` — an absent or unterminated block yields `({}, text)`."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 3)
    if end == -1:
        return {}, text
    meta = {}
    for line in text[4:end].splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip()
    return meta, text[end + 5 :].lstrip("\n")


def join_front_matter(meta: dict, body: str) -> str:
    """The known keys first, in a fixed order, then anything else the file had —
    a rewrite here must not quietly drop a key someone added by hand."""
    keys = [k for k in FRONT_MATTER_KEYS if meta.get(k)]
    keys += [k for k in meta if k not in FRONT_MATTER_KEYS and meta.get(k)]
    return "---\n" + "\n".join(f"{k}: {meta[k]}" for k in keys) + "\n---\n\n" + body.lstrip("\n")


def read_doc(kind: DocKind, path: Path) -> tuple[dict, str]:
    if not path.exists():
        raise SpecError(
            f"no {kind.name} at {path.relative_to(repo_root())} — create one with `{kind.name} new`"
        )
    return split_front_matter(path.read_text())


def write_doc(path: Path, meta: dict, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(join_front_matter(meta, body))


# --------------------------------------------------------------------- spec ↔ Linear

DOCUMENT_FIELDS = "id title url updatedAt"


def fetch_document(doc_id: str) -> dict | None:
    """The document by id, or None if it's gone (deleted in the app since)."""
    try:
        return graphql("query ($id: String!) { document(id: $id) { %s } }" % DOCUMENT_FIELDS, {"id": doc_id}).get("document")
    except LinearError:
        # Linear answers a missing/trashed document with an error, not a null.
        return None


def issue_documents(issue_uuid: str) -> list[dict]:
    query = "query ($id: String!) { issue(id: $id) { documents { nodes { %s } } } }" % DOCUMENT_FIELDS
    issue = graphql(query, {"id": issue_uuid}).get("issue") or {}
    return (issue.get("documents") or {}).get("nodes") or []


def resolve_document(kind: DocKind, meta: dict, issue: dict) -> dict | None:
    """The Linear document this file stands for, if it still has one.

    The recorded id wins. Failing that, a single document already on the issue
    with the same title is adopted rather than duplicated — which is what makes
    `update` recover from a file whose front matter was lost to a merge, and
    from a document created in the app by hand. The title it matches on is the
    kind's, not the issue's; see DocKind.
    """
    if doc_id := meta.get("document"):
        if doc := fetch_document(doc_id):
            return doc
        print(f"note: document {doc_id} no longer exists in Linear — will create a new one")

    title = meta.get("title") or doc_title(kind, issue)
    matches = [d for d in issue_documents(issue["id"]) if d["title"] == title]
    if len(matches) > 1:
        raise SpecError(
            f"{len(matches)} documents on {issue['identifier']} are titled {title!r} — "
            "record the right one's id as `document:` in the spec's front matter"
        )
    if matches:
        print(f"adopted the existing document {matches[0]['title']!r} on {issue['identifier']}")
    return matches[0] if matches else None


def push_document(kind: DocKind, issue: dict, meta: dict, body: str, *, dry_run: bool) -> tuple[dict, dict]:
    """Create or update the issue's document from `body`. Returns (document, meta)."""
    title = meta.get("title") or doc_title(kind, issue)
    # Resolved even for a dry run — it's a read, and it's the only way to say
    # whether this would create a document or overwrite one.
    existing = resolve_document(kind, meta, issue)

    if dry_run:
        verb = "updated" if existing else "created"
        print(f"[dry-run] would have {verb} the document {title!r} on {issue['identifier']} ({len(body)} chars)")
        return existing or {"id": "", "url": issue["url"]}, meta

    if existing:
        mutation = """
            mutation ($id: String!, $input: DocumentUpdateInput!) {
              documentUpdate(id: $id, input: $input) { success document { %s } }
            }
        """ % DOCUMENT_FIELDS
        payload = graphql(mutation, {"id": existing["id"], "input": {"title": title, "content": body}})
        result = payload.get("documentUpdate") or {}
    else:
        mutation = """
            mutation ($input: DocumentCreateInput!) {
              documentCreate(input: $input) { success document { %s } }
            }
        """ % DOCUMENT_FIELDS
        payload = graphql(mutation, {"input": {"title": title, "content": body, "issueId": issue["id"]}})
        result = payload.get("documentCreate") or {}

    if not result.get("success") or not result.get("document"):
        raise LinearError(f"Linear refused the document write for {issue['identifier']}")

    document = result["document"]
    return document, {**meta, "title": title, "document": document["id"]}


def warn_on_placeholders(body: str) -> None:
    if found := PLACEHOLDER_RE.findall(body):
        sample = ", ".join(found[:3])
        print(f"warning: {len(found)} template placeholder(s) still in the spec ({sample}…)")


# --------------------------------------------------------------------------- output


def state_label(issue: dict) -> str:
    state = issue.get("state") or {}
    return state.get("name") or "—"


def format_row(issue: dict) -> str:
    assignee = (issue.get("assignee") or {}).get("displayName") or "unassigned"
    return f"  {issue['identifier']:<10} {state_label(issue):<14} {assignee:<16} {issue['title']}"


# --------------------------------------------------------------------------- commands


def cmd_branch(args: argparse.Namespace) -> int:
    issue = resolve_issue(args.issue)
    branch = issue.get("branchName")
    if not branch:
        raise LinearError(f"{issue['identifier']} has no branch name from Linear")

    if args.print:
        print(branch)
        return 0

    require_repo()
    if working_tree_dirty() and not args.allow_dirty:
        raise GitError(
            "working tree has uncommitted changes.\n"
            "Switching branches would carry them across — commit or stash first,\n"
            "or pass --allow-dirty if that's what you want."
        )

    base = args.base or default_branch()
    result = checkout(branch, base, fetch=not args.no_fetch, dry_run=args.dry_run)

    print(f"{issue['identifier']}  {issue['title']}")
    print(f"  state: {state_label(issue)}")
    print(f"  {issue['url']}")
    print(result)
    return 0


AGENT_PROMPT = """\
Implement Linear issue {identifier}: {title}

{url}

Follow the repo conventions in CLAUDE.md. Where the work below is ambiguous or
under-specified, **ask me rather than guessing**; I am at the terminal and this
session is interactive for exactly that reason.

Do not commit, push, or open a pull request. The `linear.py work` script that
started this session does all three once you're done, so leave the changes in
the working tree and just tell me what you changed.

--- issue body ---
{description}
{docs}"""

SPEC_PROMPT = """
--- spec: {path} ---
This file is the detailed spec, and it wins where it and the issue body differ.
If the implementation ends up diverging from it, edit the file to match what you
built — `linear.py spec update` syncs it back to the Linear document afterwards.

{body}
"""

STEPS_PROMPT = """
--- manual deploy steps: {path} ---
The hand-run half of this change: what a human does around the merge, in order.
It is followed at deploy time, so if what you build adds, removes or reorders a
manual step, edit this file to match — `linear.py steps update` syncs it back to
the Linear document afterwards.

{body}
"""

# The absent case is worth a prompt of its own. A change that needs a console
# click or a bootstrap script before it lands has no other place to say so, and
# "nobody wrote it down" is the failure this file exists to prevent — so the
# agent is told where the file goes rather than left to invent one.
STEPS_ABSENT_PROMPT = """
--- manual deploy steps ---
There is no {path} yet. If shipping this needs anything run by hand — a console
click, a bootstrap script, a stack applied out of band, a secret set before the
merge — create it with `uv run scripting/linear/linear.py steps new --no-push`,
fill in the template it writes, and mention it when you report back. If CI does
all of it, leave the file out: an empty checklist is worse than none.
"""


def docs_for_prompt(identifier: str) -> str:
    """The issue's spec and manual deploy steps, formatted for the agent."""
    out = []

    spec = doc_path(SPEC, identifier)
    if spec.exists():
        _, body = split_front_matter(spec.read_text())
        out.append(SPEC_PROMPT.format(path=spec.relative_to(repo_root()), body=body.strip()))

    steps = doc_path(STEPS, identifier)
    relative = steps.relative_to(repo_root())
    if steps.exists():
        _, body = split_front_matter(steps.read_text())
        out.append(STEPS_PROMPT.format(path=relative, body=body.strip()))
    else:
        out.append(STEPS_ABSENT_PROMPT.format(path=relative))

    return "".join(out)


def run_agent(issue: dict, *, headless: bool, dry_run: bool) -> None:
    """Hand the issue to Claude Code and block until the session ends.

    Interactive by default: `claude "<prompt>"` opens a normal session seeded
    with the issue, so the agent can ask its clarifying questions and you can
    steer. `--headless` swaps in `-p`, which can't ask anything — reserve it for
    issues specified tightly enough not to need it, which in practice means the
    ones that have a spec.
    """
    prompt = AGENT_PROMPT.format(
        identifier=issue["identifier"],
        title=issue["title"],
        url=issue["url"],
        description=(issue.get("description") or "(no description on the issue)").strip(),
        docs=docs_for_prompt(issue["identifier"]),
    )
    cmd = ["claude", "-p", prompt] if headless else ["claude", prompt]

    if dry_run:
        print(f"[dry-run] would have run: claude {'-p ' if headless else ''}<{len(prompt)}-char prompt>")
        return

    # stdio is deliberately inherited, not captured — this is the agent's
    # session, and capturing it would hide the questions it's meant to ask.
    if subprocess.run(cmd).returncode != 0:
        raise ToolError("the claude session exited non-zero — nothing was committed or pushed")


def cmd_work(args: argparse.Namespace) -> int:
    """branch → implement (Claude) → commit → push → pull request → offer to
    deploy the branch to dev01.

    Stops at an open PR: merging it to `main` deploys production, which is a
    live change and stays a human decision.

    The three things asked after the agent finishes — commit, push+PR, deploy
    — each have a flag pair, so a run can answer all three up front and need no
    terminal at all.
    """
    require_repo()
    require_tool("claude", "see https://claude.com/claude-code")
    if not args.dry_run:
        require_gh()
        if not args.no_commit:
            require_git_identity()
    if not has_remote():
        raise GitError("no `origin` remote — nothing to push to or raise a PR against")
    # A dry run neither switches branches nor commits, so a dirty tree can't
    # come to any harm — only a real run has to insist.
    if working_tree_dirty() and not args.allow_dirty and not args.dry_run:
        raise GitError(
            "working tree has uncommitted changes.\n"
            "`work` commits whatever it finds afterwards, so unrelated edits would\n"
            "land in the PR. Commit or stash first, or pass --allow-dirty."
        )

    # Checked here rather than at the dispatch: a typo an hour of agent work
    # later is a typo you find at the worst possible moment.
    if args.deploy and args.deploy not in (known := deploy_environments()):
        raise ToolError(
            f"unknown deploy environment {args.deploy!r} — {DEPLOY_WORKFLOW} takes "
            f"{', '.join(known)}"
        )

    issue = resolve_issue(args.issue, extra_fields="\n    description\n")
    branch = issue.get("branchName")
    if not branch:
        raise LinearError(f"{issue['identifier']} has no branch name from Linear")

    print(f"{issue['identifier']}  {issue['title']}")
    print(f"  {issue['url']}")

    # 1. branch — off the PR base, so the diff is against what it merges into.
    print(checkout(branch, args.base_from or args.base, fetch=not args.no_fetch, dry_run=args.dry_run))

    # 2. implement — the agent's session, questions and all.
    run_agent(issue, headless=args.headless, dry_run=args.dry_run)

    # 3. commit whatever the session left behind. The agent is told not to
    #    commit, but if it did anyway that's fine — this just finds nothing.
    if working_tree_dirty():
        subject = f"{issue['identifier']} {issue['title']}"
        if args.no_commit:
            # An asked-for stop, not a refusal, so it exits 0: the changes are
            # in the working tree where --no-commit said to leave them, and
            # nothing downstream can run without a commit.
            prefix = "[dry-run] would have stopped at --no-commit:" if args.dry_run else "--no-commit:"
            print(f"{prefix} the session's changes stay in the working tree on {branch}")
            return 0
        if args.dry_run:
            print(f"[dry-run] would have committed the working tree as: {subject}")
        elif confirm(f"Commit the working tree as {subject!r}?", assume_yes=args.yes or args.commit):
            git("add", "-A")
            git("commit", "-m", subject, "-m", issue["url"])
            print(f"committed: {subject}")
        else:
            raise GitError("declined the commit — branch left as-is, no PR raised")

    if args.no_pr:
        # Same reasoning as --no-commit, one step later: the commits are on the
        # branch, and the dev01 dispatch needs a pushed ref, so there is nothing
        # left to offer.
        prefix = "[dry-run] would have stopped at --no-pr:" if args.dry_run else "--no-pr:"
        print(f"{prefix} {branch} keeps its commits, nothing pushed, no pull request")
        return 0

    if args.dry_run:
        print(f"[dry-run] would have pushed {branch} and opened a PR into {args.base}")
        offer_deploy(branch, env=args.deploy, never=args.no_deploy, dry_run=True)
        return 0

    if not commits_ahead(args.base):
        raise GitError(
            f"{branch} has no commits {args.base} doesn't already have — "
            "the session changed nothing, so there's nothing to open a PR about"
        )

    # 4. push + PR — the first outward-facing step, hence the confirm.
    if not confirm(f"Push {branch} and open a pull request into {args.base}?", assume_yes=args.yes or args.pr):
        print("stopped before pushing — the branch and its commits are intact")
        return 0

    git("push", "--set-upstream", "origin", branch)
    print(f"pushed {branch}")

    if url := existing_pr(branch):
        print(f"pull request already open: {url}")
    else:
        body = f"{issue['url']}\n\nImplements {issue['identifier']} — {issue['title']}."
        url = gh(
            "pr", "create",
            "--base", args.base,
            "--head", branch,
            "--title", f"{issue['identifier']} {issue['title']}",
            "--body", body,
        )
        print(url.splitlines()[-1] if url else "pull request created")

    # 5. dev01 — the PR is up; ask whether the branch should also be deployed.
    offer_deploy(branch, env=args.deploy, never=args.no_deploy, dry_run=False)
    return 0


def doc_issue(args: argparse.Namespace) -> dict:
    """The issue a `spec` or `steps` command is about — the argument, or the branch."""
    return resolve_issue(args.issue or current_issue_ref(), extra_fields="\n    id\n    description\n")


def cmd_doc_new(args: argparse.Namespace, issue: dict | None = None) -> int:
    """Write the kind's file from its template, then create the Linear document.

    The template is seeded from the issue (title, url, and for a spec the
    description under *Problem*) so the first push is a real document rather
    than an empty shell, and so the sections are the same ones every time —
    that sameness is the whole of the "framework".

    `issue` is passed in by `sync`, which has already resolved it — the lookup
    is a network round-trip, and doing it twice would be visible.
    """
    kind = args.kind
    issue = issue or doc_issue(args)
    path = doc_path(kind, issue["identifier"])
    relative = path.relative_to(repo_root())

    if path.exists() and not args.force:
        raise SpecError(
            f"{relative} already exists — edit it and run `{kind.name} update`, "
            "or pass --force to start it over from the template"
        )

    body = kind.template.format(
        identifier=issue["identifier"],
        title=issue["title"],
        url=issue["url"],
        description=(issue.get("description") or "<what's wrong today, and why it's worth fixing>").strip(),
    )
    meta = {"issue": issue["identifier"], "title": doc_title(kind, issue)}

    if args.dry_run:
        print(f"[dry-run] would have written {relative} ({len(body)} chars)")
    else:
        write_doc(path, meta, body)
        print(f"wrote {relative}")

    if args.no_push:
        print(f"not pushed — write the {kind.name}, then `{kind.name} update`")
        return 0

    document, meta = push_document(kind, issue, meta, body, dry_run=args.dry_run)
    if not args.dry_run:
        write_doc(path, meta, body)
        print(f"created the document on {issue['identifier']}: {document['url']}")
    return 0


def cmd_doc_update(args: argparse.Namespace, issue: dict | None = None) -> int:
    """Push the local file to its Linear document, creating it if there isn't one.

    One direction only, local → Linear. The file is the source: it's the copy
    that's diffed in the pull request and read by the agent, so a document
    edited in the app and then pushed from here would lose the app's edits —
    which is why the document exists as the *readable* half and this is the
    writable one.
    """
    kind = args.kind
    issue = issue or doc_issue(args)
    path = doc_path(kind, issue["identifier"])
    meta, body = read_doc(kind, path)

    if not body.strip():
        raise SpecError(f"{path.relative_to(repo_root())} has no content below its front matter")
    warn_on_placeholders(body)

    document, updated = push_document(kind, issue, meta, body, dry_run=args.dry_run)
    if args.dry_run:
        return 0

    if updated != meta:
        write_doc(path, updated, body)
    print(f"synced {path.relative_to(repo_root())} → {document['url']}")
    return 0


def cmd_doc_sync(args: argparse.Namespace) -> int:
    """`new` if there's no file yet, `update` if there is.

    The one command for the keystroke you actually make — you're on a branch and
    you want the document to exist and to match what's on disk, and which of the
    two that is depends only on whether the file is there. Nothing `new` or
    `update` won't do; it just spares you having to know which.
    """
    issue = doc_issue(args)
    if doc_path(args.kind, issue["identifier"]).exists():
        return cmd_doc_update(args, issue)
    return cmd_doc_new(args, issue)


# The review procedure itself is a Claude Code skill, not prose in this file —
# `/spec-review` in an interactive session and this command are meant to be the
# same review, so there is one copy of it and both point at it.
REVIEW_SKILL = ".claude/skills/spec-review/SKILL.md"

# Headless, the report is the only thing this command can act on, so it asks for
# a first line it can read. Interactive, the skill's own report format is better
# than anything a parser would want.
REVIEW_VERDICT_RE = re.compile(r"^\s*VERDICT:\s*(NOT READY|READY)\b", re.IGNORECASE | re.MULTILINE)
NOT_READY = 2

REVIEW_PROMPT = """\
Review the spec for Linear issue {identifier}: {title}

{url}

`{skill}` is the procedure for this review and is the whole of the job — read it
first, then work through it against `{spec}`. Do not implement the issue, and
edit no file except the spec (and that only where the procedure says to).
{mode}
--- issue body ---
{description}

--- spec: {spec} ---
{body}
"""

REVIEW_INTERACTIVE = """
I am at the terminal, so run the procedure whole: put the blockers to me with
AskUserQuestion, and offer to fold the answers back into the spec.
"""

REVIEW_HEADLESS = """
Nobody is at the terminal. You cannot ask anything and must not edit the spec —
stop at the report. Print it with its first line exactly `VERDICT: READY` or
`VERDICT: NOT READY - <n> blockers`; the script that started you reads that line
to decide whether the issue can go to `work --headless`.
"""


def cmd_spec_review(args: argparse.Namespace) -> int:
    """Ask Claude Code whether the spec is tight enough to implement unattended.

    The interesting exit code is the headless one: 0 means the review found no
    blockers, 2 means it did. That is what makes this a gate rather than a
    reading exercise — `spec review --headless && work --headless` refuses to
    start a run that was always going to guess.
    """
    require_repo()
    require_tool("claude", "see https://claude.com/claude-code")

    issue = doc_issue(args)
    path = doc_path(SPEC, issue["identifier"])
    _, body = read_doc(SPEC, path)
    if not body.strip():
        raise SpecError(f"{path.relative_to(repo_root())} has no content below its front matter")

    root = repo_root()
    if not (root / REVIEW_SKILL).exists():
        raise SpecError(f"the review procedure is missing at {REVIEW_SKILL} — nothing to review against")

    relative = path.relative_to(root)
    prompt = REVIEW_PROMPT.format(
        identifier=issue["identifier"],
        title=issue["title"],
        url=issue["url"],
        skill=REVIEW_SKILL,
        spec=relative,
        mode=REVIEW_HEADLESS if args.headless else REVIEW_INTERACTIVE,
        description=(issue.get("description") or "(no description on the issue)").strip(),
        body=body.strip(),
    )
    cmd = ["claude", "-p", prompt] if args.headless else ["claude", prompt]

    if args.dry_run:
        print(f"[dry-run] would have reviewed {relative} against {REVIEW_SKILL}")
        print(f"[dry-run]   claude {'-p ' if args.headless else ''}<{len(prompt)}-char prompt>")
        return 0

    # The paths in the prompt are repo-relative, so the session starts at the
    # root regardless of where the command was typed.
    if not args.headless:
        # Same reasoning as `run_agent`: this is the agent's session, and
        # capturing it would hide the questions it exists to ask.
        if subprocess.run(cmd, cwd=root).returncode != 0:
            raise ToolError("the claude session exited non-zero — the spec was not reviewed")
        return 0

    proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr)
    if proc.returncode != 0:
        raise ToolError(f"claude -p exited {proc.returncode} — the spec was not reviewed")

    match = REVIEW_VERDICT_RE.search(proc.stdout or "")
    if not match:
        raise ToolError(
            "the review printed no VERDICT line, so it can't be read as a gate — "
            "re-run it without --headless and read the report yourself"
        )
    if match.group(1).upper() == "READY":
        print(f"\n{issue['identifier']} is ready for `work --headless`")
        return 0
    # The report went to stdout, which is block-buffered when redirected — flush
    # it so the one-line summary doesn't land above the thing it summarises.
    sys.stdout.flush()
    print(f"\n{issue['identifier']} is not ready — answer the blockers, or run `work` interactively", file=sys.stderr)
    return NOT_READY


def cmd_doc_delete(args: argparse.Namespace) -> int:
    """Delete the Linear document (and, with --local, the file too)."""
    kind = args.kind
    issue = doc_issue(args)
    path = doc_path(kind, issue["identifier"])
    meta, body = ({}, "") if not path.exists() else read_doc(kind, path)

    document = resolve_document(kind, meta, issue) if (meta or path.exists()) else None
    if document is None:
        # Fall back to the issue's own documents so a lost front matter still
        # leaves the app side deletable. By the kind's title, not the issue's —
        # matching on the issue's would delete the spec when asked for the steps.
        title = doc_title(kind, issue)
        document = next((d for d in issue_documents(issue["id"]) if d["title"] == title), None)

    if document is None:
        print(f"no document to delete on {issue['identifier']}")
    elif args.dry_run:
        print(f"[dry-run] would have deleted the document {document['title']!r} ({document['url']})")
    elif confirm(f"Delete the Linear document {document['title']!r} on {issue['identifier']}?", assume_yes=args.yes):
        result = graphql("mutation ($id: String!) { documentDelete(id: $id) { success } }", {"id": document["id"]})
        if not (result.get("documentDelete") or {}).get("success"):
            raise LinearError(f"Linear refused to delete document {document['id']}")
        print(f"deleted the document on {issue['identifier']} (recoverable from Linear's trash)")
        if path.exists():
            write_doc(path, {k: v for k, v in meta.items() if k != "document"}, body)
    else:
        print("left the document alone")
        return 0

    if args.local and path.exists():
        relative = path.relative_to(repo_root())
        if args.dry_run:
            print(f"[dry-run] would have removed {relative}")
        elif confirm(f"Remove {relative} as well?", assume_yes=args.yes):
            path.unlink()
            print(f"removed {relative}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    issue = resolve_issue(args.issue, extra_fields="\n    description\n")
    print(f"{issue['identifier']}  {issue['title']}")
    print(f"  state:    {state_label(issue)}")
    print(f"  assignee: {(issue.get('assignee') or {}).get('displayName') or 'unassigned'}")
    print(f"  branch:   {issue.get('branchName') or '—'}")
    print(f"  url:      {issue['url']}")
    if issue.get("description"):
        print()
        print(issue["description"].strip())
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    """Open the issue in Linear — by default the one the branch is named for.

    The everyday case is no argument at all: you're on
    `jfolino/jar-42-…`, and "show me this ticket" shouldn't need you to retype
    its number. `--print` gives the URL alone, for piping somewhere.
    """
    issue = resolve_issue(args.issue or current_issue_ref())
    url = issue["url"]

    if args.print:
        print(url)
        return 0

    print(f"{issue['identifier']}  {issue['title']}")
    print(f"  state: {state_label(issue)}")
    if not open_url(url):
        raise ToolError(f"no browser to open it with — the issue is at {url}")
    print(f"  opened {url}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    filters: dict = {}
    if args.mine:
        filters["assignee"] = {"isMe": {"eq": True}}
    if args.team:
        filters["team"] = {"key": {"eq": args.team.upper()}}
    if args.state:
        filters["state"] = {"name": {"eqIgnoreCase": args.state}}
    elif not args.all:
        # Default view is work that's still live.
        filters["state"] = {"type": {"nin": ["completed", "canceled"]}}

    query = """
        query ($filter: IssueFilter, $first: Int!) {
          issues(filter: $filter, first: $first, orderBy: updatedAt) {
            nodes { %s }
          }
        }
    """ % ISSUE_FIELDS
    nodes = graphql(query, {"filter": filters, "first": args.limit}).get("issues", {}).get("nodes", [])
    if not nodes:
        print("no issues matched")
        return 0
    for issue in nodes:
        print(format_row(issue))
    return 0


# --------------------------------------------------------------------------- cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linear",
        description="Terminal access to linear.app (needs LINEAR_API_KEY).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_branch = sub.add_parser("branch", help="check out the branch Linear suggests for an issue")
    p_branch.add_argument("issue", help="issue identifier (JAR-42), issue URL, or UUID")
    p_branch.add_argument("--from", dest="base", metavar="REF", help="base to branch from (default: origin's default branch)")
    p_branch.add_argument("--print", action="store_true", help="print the branch name and touch nothing")
    p_branch.add_argument("--dry-run", action="store_true", help="say what would happen, run no git commands")
    p_branch.add_argument("--no-fetch", action="store_true", help="skip the git fetch before branching")
    p_branch.add_argument("--allow-dirty", action="store_true", help="branch even with uncommitted changes")
    p_branch.set_defaults(func=cmd_branch)

    p_work = sub.add_parser("work", help="branch, implement with Claude, commit, push, open a PR")
    p_work.add_argument("issue", help="issue identifier (JAR-42), issue URL, or UUID")
    p_work.add_argument("--base", metavar="BRANCH", default=PR_BASE, help=f"branch the PR targets (default {PR_BASE})")
    p_work.add_argument("--from", dest="base_from", metavar="REF", help="base to branch from (default: --base)")
    p_work.add_argument("--headless", action="store_true", help="run the agent with -p (it can't ask questions)")
    p_work.add_argument("--yes", action="store_true", help="shorthand for --commit --pr: don't prompt before committing, pushing, or opening the PR (not the dev01 deploy)")
    # The three questions `work` asks once the agent is done, each answerable up
    # front so an unattended run needs no terminal. Mutually exclusive per pair:
    # "commit and don't commit" is a mistake, not a preference.
    g_commit = p_work.add_mutually_exclusive_group()
    g_commit.add_argument("--commit", action="store_true", help="answer question 1 up front: commit whatever the session left behind")
    g_commit.add_argument("--no-commit", action="store_true", help="leave the session's changes uncommitted and stop there")
    g_pr = p_work.add_mutually_exclusive_group()
    g_pr.add_argument("--pr", action="store_true", help="answer question 2 up front: push the branch and open the pull request")
    g_pr.add_argument("--no-pr", action="store_true", help="stop after the commit — push nothing, open no pull request")
    g_deploy = p_work.add_mutually_exclusive_group()
    g_deploy.add_argument("--deploy", metavar="ENV", help=f"answer question 3 up front: dispatch {DEPLOY_WORKFLOW} on the branch against ENV (e.g. {DEPLOY_DEFAULT_ENV})")
    g_deploy.add_argument("--no-deploy", action="store_true", help="don't ask about deploying to a dev environment at all")
    p_work.add_argument("--dry-run", action="store_true", help="say what would happen; run no git, gh, or claude")
    p_work.add_argument("--no-fetch", action="store_true", help="skip the git fetch before branching")
    p_work.add_argument("--allow-dirty", action="store_true", help="start even with uncommitted changes")
    p_work.set_defaults(func=cmd_work)

    p_show = sub.add_parser("show", help="print one issue")
    p_show.add_argument("issue", help="issue identifier (JAR-42), issue URL, or UUID")
    p_show.set_defaults(func=cmd_show)

    p_open = sub.add_parser("open", help="open an issue in the browser (default: from the current branch)")
    p_open.add_argument("issue", nargs="?", help="issue identifier, URL, or UUID (default: from the current branch)")
    p_open.add_argument("--print", action="store_true", help="print the URL and open nothing")
    p_open.set_defaults(func=cmd_open)

    p_list = sub.add_parser("list", help="list issues")
    p_list.add_argument("--mine", action="store_true", help="only issues assigned to me")
    p_list.add_argument("--team", metavar="KEY", help="only this team (e.g. JAR)")
    p_list.add_argument("--state", metavar="NAME", help="only this workflow state (e.g. 'In Progress')")
    p_list.add_argument("--all", action="store_true", help="include done/cancelled issues")
    p_list.add_argument("--limit", type=int, default=30, help="max issues (default 30)")
    p_list.set_defaults(func=cmd_list)

    # `spec` and `steps` are the same four subcommands over a different DocKind.
    # Built by one function so a flag added to one is added to both — which is
    # what stopped `spec` growing a near-copy when the manual steps arrived.
    def document_commands(kind: DocKind):
        parent = sub.add_parser(
            kind.name,
            help=f"{kind.summary} — {SPEC_DIR}/<ID>{kind.suffix}.md, synced to a Linear document",
        )
        kind_sub = parent.add_subparsers(dest=f"{kind.name}_command", required=True)

        def leaf(name: str, help_: str) -> argparse.ArgumentParser:
            """They share their subject: an optional issue (default: the branch)."""
            sp = kind_sub.add_parser(name, help=help_)
            sp.add_argument("issue", nargs="?", help="issue identifier, URL, or UUID (default: from the current branch)")
            sp.add_argument("--dry-run", action="store_true", help="say what would happen, write nothing")
            # Every leaf carries its kind, so the command functions read one
            # value off the namespace instead of being bound per subparser.
            sp.set_defaults(kind=kind)
            return sp

        p_new = leaf("new", f"write {SPEC_DIR}/<ID>{kind.suffix}.md from the template and create the document")
        p_new.add_argument("--no-push", action="store_true", help="write the file only, create no document yet")
        p_new.add_argument("--force", action="store_true", help="overwrite an existing file with a fresh template")
        p_new.set_defaults(func=cmd_doc_new)

        p_update = leaf("update", f"push the local {kind.name} to its Linear document")
        p_update.set_defaults(func=cmd_doc_update)

        p_sync = leaf("sync", "`new` if there's no file yet, `update` if there is")
        # It delegates to `new`, which reads both of these off the namespace.
        p_sync.set_defaults(func=cmd_doc_sync, no_push=False, force=False)

        p_delete = leaf("delete", "delete the Linear document for this issue")
        p_delete.add_argument("--local", action="store_true", help="delete the local file as well")
        p_delete.add_argument("--yes", action="store_true", help="don't ask before deleting")
        p_delete.set_defaults(func=cmd_doc_delete)

        return leaf

    spec_leaf = document_commands(SPEC)
    document_commands(STEPS)

    # Spec-only, and deliberately: "can this be implemented unattended" is a
    # question about what to build. The manual steps describe what a human does
    # after it is built, so there is nothing for the gate to be a gate on.
    p_review = spec_leaf("review", "review the spec for whether it can be implemented unattended")
    p_review.add_argument(
        "--headless",
        action="store_true",
        help=f"gate mode: ask nothing, print the report, exit {NOT_READY} if the spec has blockers",
    )
    p_review.set_defaults(func=cmd_spec_review)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (LinearError, GitError, ToolError, SpecError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
