# mvclaude

Move local Claude Desktop Code sessions between two accounts on the same Mac.
Preview the move, choose how to handle conflicting records, then apply it with a
backup. A restore command reverses completed or interrupted moves.

Requires Python 3.11 or newer and macOS. Runtime code uses only Python's standard
library and the `ps` and `mktemp` commands.

## Install

With [uv](https://docs.astral.sh/uv/), install from a local checkout:

```sh
uv tool install /path/to/mvclaude
mvclaude --help
```

Or install from GitHub:

```sh
uv tool install git+https://github.com/zomglings/mvclaude.git
```

This installs `mvclaude` on your user's command path, available from any folder.
It does not require administrator access. If uv reports that its executable
folder is missing from `PATH`, run `uv tool update-shell` and open a new shell.

After pulling an update to a local checkout, reinstall its current version:

```sh
uv tool install --force /path/to/mvclaude
```

For a GitHub installation, use `uv tool upgrade mvclaude`. To remove the command,
run `uv tool uninstall mvclaude`. Installation does not move sessions.
You can also run `python3 mvclaude.py` directly from the checkout.

## Agent skill

Like `clacks skill`, the default command prints the bundled instructions:

```sh
mvclaude skill
mvclaude skill --mode codex
mvclaude skill --mode claude
```

`codex` installs to `$CODEX_HOME/skills/mvclaude` (default `~/.codex/skills/mvclaude`).
`claude` uses `$CLAUDE_CONFIG_DIR/skills/mvclaude` (default `~/.claude/skills/mvclaude`).
The `codex-project` and `claude-project` modes install below the current folder.
Use `--outdir /path/to/skill` to choose an exact skill directory.

An existing skill directory is refused unless `--force` is supplied. `--force`
replaces only `SKILL.md`, preserving other files. After upgrading the command,
rerun the desired skill install with `--force` to update the instructions.
Restart the agent or start a new chat if it has already loaded its skill list.

## What moves

Claude Desktop stores Code session records here:

```text
~/Library/Application Support/Claude/claude-code-sessions/<account-id>/<organization-id>/
```

`mvclaude` moves each `local_*.json` record and its saved pending input, if any.
It rebuilds both accounts' archive lists from the session records, preserving
which sessions are archived. Existing destination sessions remain in place.

Conversation files stay in `~/.claude/projects`. The script checks that files
referenced by `cliSessionId` and `priorCliSessionIds` exist. Their contents, working
folders, and file paths are not changed.

This does not transfer cloud chats, Cowork sessions, scheduled tasks, account
credentials, connectors, or sidebar settings. It does not repair missing working
folders. Moving a local record does not transfer any account-specific cloud
resources referenced by that record.

This uses Claude's local file format, not an official account-transfer API.
A local transfer has been verified by reopening Desktop and loading moved
conversation history. File behavior is also tested with temporary folders;
compatibility with future Claude versions is not guaranteed.

## Commands

```text
mvclaude accounts [--json] [--data-dir DIR] [--cli-config FILE]
mvclaude move FROM TO [--projects DIR]
                   [--replace-session ID ...] [--apply --backup DIR]
mvclaude alias NAME ACCOUNT_ID ORGANIZATION_ID [--replace]
mvclaude restore BACKUP
mvclaude skill [--mode MODE | --outdir DIR] [--force]
```

`accounts` lists saved accounts and local Desktop session folders. `move` previews
by default; `--apply` performs the move. `restore` reverses a saved move.
Use `--help` after any command for its options.

## List accounts and choose folders

```sh
mvclaude accounts
mvclaude accounts --json
```

The list includes account IDs, organization IDs, folder paths, session counts,
and archived counts. Empty organization folders are included. Counts are local
Desktop Code records, not cloud chats or a count of all CLI conversations.

Emails come only from `oauthAccount` in the CLI configuration, normally
`~/.claude.json`. Accounts without an email in that file are marked unknown.
The output also marks the CLI's saved account and Desktop's last-used account;
these saved values do not prove an account is currently signed in. Accounts
known only through those settings are included even without session folders.
No credentials are printed, and listing does not change files.

For a different Desktop data folder or CLI configuration file:

```sh
mvclaude accounts --data-dir /path/to/Claude \
  --cli-config /path/to/.claude.json
```

## Move by email or alias

```sh
mvclaude move personal@example.com work@example.com
```

`FROM` and `TO` accept emails, saved aliases, account IDs, or exact folder paths.
Email matching is case-insensitive. The CLI's saved email resolves to its saved
account and organization. Other names require a mapping created after confirming
account ownership:

```sh
mvclaude accounts
mvclaude alias work@example.com ACCOUNT_ID ORGANIZATION_ID
mvclaude alias work ACCOUNT_ID ORGANIZATION_ID
mvclaude move personal@example.com work
```

An alias names one organization folder, not every organization belonging to an
account. Aliases are stored in `$XDG_CONFIG_HOME/mvclaude/accounts.json`, normally
`~/.config/mvclaude/accounts.json`. They contain names and IDs, not credentials.
`accounts` displays them separately from emails read from Claude's configuration.
Changing an existing mapping requires `alias --replace`. This changes only the
mapping; it does not move sessions.

Unknown or stale names fail. If a name conflicts with another known identity,
or an account ID has multiple organization folders, the command stops and lists
the matching paths. Use a saved alias for the intended organization or an exact
folder path. Use `./folder` to distinguish a relative path from an alias with the
same name. Folder arguments containing `/` are always treated as paths.

`accounts`, `alias`, and `move` accept `--data-dir DIR`, `--cli-config FILE`, and
`--aliases FILE` for custom locations. `move --help` lists all options.

The preview prints the resolved source and destination paths before any changes.
Applying by email uses the same backup and conflict rules as applying by path:

```sh
mvclaude move personal@example.com work@example.com \
  --apply --backup /path/to/new-backup
```

## Explicit folder selection

Use the printed innermost organization folders when you want to specify the
paths directly. Both folders must already exist.

Set these variables using your actual IDs:

```sh
sessions="$HOME/Library/Application Support/Claude/claude-code-sessions"
source_sessions="$sessions/SOURCE_ACCOUNT_ID/SOURCE_ORGANIZATION_ID"
destination_sessions="$sessions/DESTINATION_ACCOUNT_ID/DESTINATION_ORGANIZATION_ID"
```

## Preview

From this repository:

```sh
mvclaude move "$source_sessions" "$destination_sessions"
```

This prints the exact folders, session count, and conflicting session IDs without
changing files. For a custom Claude Code configuration directory, add
`--projects /path/to/config/projects` to each move command.

Identical records with the same session ID are combined automatically. If the
records differ, the script requires `--replace-session local_SESSION_ID` for each
source record you want to keep. Compare the two JSON files first. Replacement
uses the entire source record; it does not merge their fields or choose based on
timestamps. The backup preserves both versions.

Different saved pending input for the same session is refused even when
`--replace-session` is supplied. Resolve that input in Claude before proceeding.

## Move

Quit Claude Desktop and let its session processes stop. Keep it closed throughout
the move, and do not run two transfers at once.

Choose a new backup directory outside both account folders and outside this
repository. Backups contain private session data and must not be committed.

```sh
backup_parent="$HOME/Documents/Claude-session-backups"
mkdir -p "$backup_parent"
backup_run="$(mktemp -d "$backup_parent/move.XXXXXX")"
backup="$backup_run/snapshot"

mvclaude move "$source_sessions" "$destination_sessions" \
  --apply --backup "$backup"
```

Add the reviewed `--replace-session` options if the preview reports conflicts:

```sh
mvclaude move "$source_sessions" "$destination_sessions" \
  --replace-session local_SESSION_ID \
  --apply --backup "$backup"
```

The backup path must not exist. The script saves the original and planned records,
checks their contents, then writes destination records before removing source
records. It stops if a checked file changes unexpectedly. Several files cannot
be changed as one operation; keep the backup if a move fails partway through.

Once it succeeds, reopen Claude, sign in to the destination account, and check
that the sessions and conversation history load. Archived sessions stay archived.

## Undo or move back later

To undo a completed or interrupted move, quit Claude and run:

```sh
mvclaude restore "$backup"
```

Restore verifies the backup and refuses to overwrite session records changed
since the move. Unrelated new sessions are left alone. It restores the original
records, including both versions of a replaced session. It does not rewind
conversation files.

After continuing conversations in the destination account, preview a new move
with the source and destination reversed and use a new backup. That moves all
sessions in that folder, including ones that were already there before the first
move. To undo only the original move after later edits, compare the backup with
the current records and restore the needed files manually.

Symlinks are not supported. In the inspected Claude Desktop build, file links can
be read but are replaced when a session is saved; linked folders below the
session store are rejected.

## Development

Install [uv](https://docs.astral.sh/uv/) and run the checks from the repository:

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy mvclaude.py tests
uv run python -m unittest discover -s tests -v
uv build
```

The tests cover skill output and installation, account listing without exposing
credentials, preview, moves, archived sessions, conflicting and identical
records, pending input, changed files, missing conversations, symlinks, running
Claude processes, interrupted moves, and restoration. They do not use live
Claude data.
