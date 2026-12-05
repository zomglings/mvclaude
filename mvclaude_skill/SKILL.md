---
name: mvclaude
description: List saved Claude accounts and move or restore local Claude Desktop Code sessions between accounts on the same Mac using mvclaude. Use for local Desktop session transfers, not cloud chats or CLI authentication changes.
---

# Claude Desktop session transfers

Use the installed `mvclaude` command. `mvclaude skill` prints these instructions
from the installed version. Run `mvclaude <command> --help` for options.

## Identify accounts

```sh
mvclaude accounts --json
```

Moves accept emails, aliases, account IDs, or explicit organization folder paths.
An email from the CLI's saved configuration resolves to that account and
organization. For an unknown email, verify ownership from other evidence, such
as the account shown in Desktop, then save a mapping:

```sh
mvclaude alias work@example.com ACCOUNT_ID ORGANIZATION_ID
```

Aliases name one organization, not every organization in an account. They are
stored in `~/.config/mvclaude/accounts.json` unless `XDG_CONFIG_HOME` or
`--aliases` selects another location. Listings distinguish saved aliases from
emails provided by Claude. Do not infer ownership from folder order or replace
an existing alias merely to suppress a conflicting identity. The saved CLI account and last-used Desktop account may differ
and do not prove a current authenticated session.

## Move sessions

```sh
mvclaude move personal@example.com work@example.com
```

This previews the move without changing files. Exact folder paths remain
supported. If an account ID matches multiple organizations, use a verified
alias or the intended folder path. Check the resolved source,
destination, session count, and conflicts before applying it. For a custom CLI
configuration directory, pass `--projects /path/to/config/projects`.

A differing record with the same session ID requires an explicit
`--replace-session local_SESSION_ID`. Compare both records before selecting the
source version: replacement does not merge fields or choose by timestamp.
Different saved pending input is refused and must be resolved in Claude first.

Quit Claude Desktop and let its workers stop before applying. Keep it closed
throughout the transfer, and do not run two transfers at once. Use a new backup
path outside both account folders and outside repositories. Backups contain
private session data.

```sh
backup_run="$(mktemp -d)"
mvclaude move "$source_sessions" "$destination_sessions" \
  --apply --backup "$backup_run/snapshot"
```

Add any reviewed `--replace-session` options to that command. For a lasting
backup, create the temporary directory under a chosen persistent backup parent.
After success, reopen Desktop in the destination account and check that the
sessions and history load. Report the backup path and the checks actually made.

## Restore

```sh
mvclaude restore /path/to/snapshot
```

Restore handles completed and interrupted moves. Quit Desktop first. Restore
refuses to overwrite session records changed since the move; preserve those
changes and compare the backup with the current files instead of bypassing the
check. It does not rewind conversations.

A fresh move in the opposite direction includes every session currently in the
source folder, including sessions that were there before the original transfer.
Do not describe it as an exact undo.

## Scope

The tool moves local Desktop Code session records and their saved pending input,
and rebuilds archive lists. Conversation files in `~/.claude/projects`, working
folders, CLI settings, and login credentials are unchanged. Cloud chats, Cowork
sessions, scheduled tasks, connectors, and sidebar settings are outside its scope.
Account-specific cloud resources are not transferred by moving a local record.

File symlinks do not provide lasting sharing: the inspected Desktop build
replaces them on save and rejects linked folders below the session store.
