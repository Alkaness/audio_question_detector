---
description: Run several spec changes in parallel, each in its own worktree and background session, with one review stop for all proposals and one for all pull requests
argument-hint: draft <change>; <change>; ... | build | clean
---

Spec change batch: $ARGUMENTS

You coordinate. `<repo>` is the main checkout's absolute path. Each change gets a branch, a worktree and background sessions. Only a worktree's session edits files in it. You run git there only while that session is idle. Start every Bash command with `cd <absolute path> &&` and never use `git -C`, so that the rules in `.claude/settings.json` match. Start sessions inside `( ... )`, so your shell stays in `<repo>`. Sessions commit. Only you push, and only the user merges.

Change `NNNN-name` has branch `NNNN-name`, worktree `<repo>/.claude/worktrees/NNNN-name` and sessions `NNNN-draft`, `NNNN-build` and `NNNN-fix`. The base is the branch checked out in `<repo>` when the batch starts. Each batch branch tracks it until it is pushed, so `git status` in a worktree names it. Stack order is number order.

Sessions: `claude agents --json --all` lists every session with its `name`, `sessionId` and `status`: `busy`, `idle`, `waiting` (for a permission) or none (stopped). `claude stop`, `claude rm` and `claude attach` take the short id, the first 8 characters of `sessionId`. Read a session's last replies from its transcript:
`jq -r 'select(.type=="assistant" and .isSidechain != true) | .message.content[]? | select(.type=="text") | .text' ~/.claude/projects/*/<sessionId>.jsonl | tail -n 40`
`claude logs <short id>` prints the raw terminal screen, which loses spaces. Use it only to see what a waiting session asks.

To wait, run this with `run_in_background`, with the batch's numbers in both patterns. It exits when one of their sessions waits for a permission or none is busy, then prints their status:
`sleep 30; until claude agents --json | jq -e '[.[] | select((.name // "") | test("^(NNNN|NNNN)-"))] | any(.status == "waiting") or all(.status != "busy")' >/dev/null; do sleep 20; done; claude agents --json --all | jq -r '.[] | select((.name // "") | test("^(NNNN|NNNN)-")) | "\(.name) \(.status) \(.sessionId)"'`
A session that is `waiting` waits for a permission. If its task does not need the command it asks for, stop it and resume it with what to do instead. Otherwise tell the user what it asks and to answer it with `claude attach <short id>`.

To send a session more work, stop it with `claude stop <short id>`, even when it is idle. Then run `(cd <worktree> && claude --bg --resume <sessionId> "<text>")` with no other flag: it continues with its saved name and options. Resuming a session that still runs, or passing any flag, starts a copy instead. Do not use `SendMessage`: a session in another permission mode holds the message until someone approves it. Stopping a session also stops its subagents, but a resume revives each one that was still running, and one that was waiting at a prompt asks again. So the resume text tells the session to stop each subagent it no longer needs with TaskStop, by its agent id. A subagent's transcript is `~/.claude/projects/*/<sessionId>/subagents/agent-<id>.jsonl`: its last tool call without a result is what it waits for.

## draft <change>; <change>; ...

1. Number the changes. A change that names its existing proposal keeps that number. The others take the next numbers, one more than the highest `NNNN` in `specs/changes/` and `specs/changes/archive/`, in the order given.
2. In one Bash command, for each change:
   `git worktree add --track -b NNNN-name .claude/worktrees/NNNN-name <base> && ln -s ../../../.venv .claude/worktrees/NNNN-name/.venv && (cd .claude/worktrees/NNNN-name && claude --bg -n NNNN-draft --permission-mode acceptEdits "/spec-change <change> Use number NNNN. Do not commit.")`
3. Wait.
4. Have `lookup` list the IDs under `### ADDED` in each new proposal. If two proposals add the same ID, or `specs/capabilities/` already has it, the change with the higher number takes the next free ID: send it that.
5. Show each proposal's path, one line per delta, and its open questions. Stop for review. Send each piece of feedback to the session of its change, and wait again.

## build

1. In one Bash command, for each change:
   `(cd <worktree> && claude --bg -n NNNN-build --permission-mode acceptEdits "Commit the approved proposal in specs/changes/. Then run /spec-implement NNNN (base: <base>). When the verifier says READY, commit the work with a body that says what changes for the user. Never push. End your reply with the /spec-implement report.")`
2. Wait. Read each build session's last replies: the verdict, the test result and the open manual checks. A change that is not READY goes to the user.
3. Stack the branches in number order. For each branch after the first: `cd <worktree> && git rebase <branch below>`. No allow rule covers starting a rebase, so the user approves each one. On a conflict, leave the rebase open and send it to `NNNN-build`, which may not start one itself: it resolves the files, runs `git add`, `git commit --no-edit` and `git rebase --continue` until the rebase ends, then runs the gates and the verifier with the new base. Otherwise run the gates in that worktree.
4. Run the `code-review` skill with the arguments `high <top branch>`. It runs as a fork of this session and ignores `--stack` when a target is given, so in your message just before the call, name the stack from the base up and ask for each branch to be reviewed against the one below it, and for how the branches interact. Send each finding you confirm to the session of its branch. If a lower branch changes, rebase the branches above it again, in order.
5. Push all branches in one command: `git push -u origin <branch> <branch> ...`. Then open the pull requests in one command, in stack order: `gh pr create --base <branch below, or the base> --head NNNN-name --title "NNNN: <proposal title>" --body-file <scratchpad>/pr-NNNN.md`. Write each body from `.github/pull_request_template.md`: the commit body (`git log -1 --format=%b NNNN-name`), the checklist with the test results, and the manual steps from the proposal's Verification section (ask `lookup`).
6. Watch CI with one background Bash command: `sleep 30; for n in <numbers>; do gh pr checks $n --watch --fail-fast > <scratchpad>/checks-$n.txt; echo "#$n exit $?"; done`. Do not trust the exit status: it was 0 for checks that had failed. When the loop ends, take the run ids from `gh run list --branch NNNN-name --limit 2 --json databaseId,headSha,conclusion` (pushing a pull request's head and base together starts two runs) and read each job's result with `gh run view <run id> --json jobs`. A job with no steps never got a runner: `gh api repos/{owner}/{repo}/check-runs/<job id>/annotations` then says "not acquired by Runner". Rerun it with `gh run rerun <run id> --failed`, and start no fix session. For a failure, save `gh run view <run id> --log-failed` to the scratchpad and have `lookup` return the failing lines. Start `NNNN-fix` in that worktree with them: it fixes and commits. Then merge the fixed branch into each branch above it, in order (`git merge --no-edit <branch below>`), and push them in one command. Never rebase or force-push a pushed branch.
7. Report the pull request links in merge order, one manual-check sheet grouped by setup (for example Wayland overlay, microphone, Windows), and what is still open. Stop: the user reviews, runs the checks and merges in stack order with "Create a merge commit".

## clean

After the user merged the batch, run `git fetch --prune`. Then, for each change: `git worktree remove .claude/worktrees/NNNN-name`, `git branch -d NNNN-name`, and `claude rm <short id>` for each of its sessions. Remove the worktree first, so that `claude rm` only drops the session from the list. If `git branch -d` says the branch is not merged, tell the user and keep the branch.
