"""Move local Claude Desktop Code sessions between account folders."""

import argparse
import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

ARCHIVE = "archived-sessions.idx"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_file(path: Path) -> bytes | None:
    require(not path.is_symlink(), f"Refusing symlink: {path}")
    return path.read_bytes() if path.exists() else None


def file_hash(path: Path) -> str | None:
    data = read_file(path)
    return None if data is None else digest(data)


def stopped() -> None:
    processes = subprocess.check_output(["ps", "-axo", "comm="], text=True)
    require(
        not any(
            "/Claude.app/Contents/MacOS/Claude" in line or "/Claude/claude-code/" in line
            for line in processes.splitlines()
        ),
        "Quit Claude Desktop and its session processes first.",
    )


def scan(root: Path) -> dict[str, bytes]:
    require(root.is_dir() and not root.is_symlink(), f"Expected a real folder: {root}")
    paths = list(root.glob("local_*.json"))
    if (root / ARCHIVE).exists():
        paths.append(root / ARCHIVE)
    waiting = root / "waiting-input"
    require(not waiting.is_symlink(), f"Refusing symlink: {waiting}")
    paths.extend(waiting.glob("*.json"))
    result = {}
    for path in sorted(paths):
        data = read_file(path)
        if data is None:
            raise ValueError(f"File disappeared: {path}")
        result[str(path.relative_to(root))] = data
    return result


def hashes(files: dict[str, bytes]) -> dict[str, str]:
    return {name: digest(data) for name, data in files.items()}


def records(files: dict[str, bytes]) -> dict[str, dict]:
    result = {}
    for name, data in files.items():
        if not name.startswith("local_") or not name.endswith(".json"):
            continue
        record = json.loads(data)
        require(record["sessionId"] == Path(name).stem, f"Session ID differs from filename: {name}")
        result[name] = record
    return result


def archive(files: dict[str, bytes]) -> bytes:
    ids = sorted(r["sessionId"] for r in records(files).values() if r.get("isArchived"))
    return (json.dumps({"v": 1, "archived": ids}) + "\n").encode()


@dataclass
class Plan:
    source: Path
    destination: Path
    before: dict[str, bytes]
    after: dict[str, bytes]
    conflicts: list[str]
    count: int

    def path(self, key: str) -> Path:
        side, name = key.split("/", 1)
        return (self.source if side == "source" else self.destination) / name


def make_plan(source: Path, destination: Path, projects: Path, replace: list[str]) -> Plan:
    require(
        not source.is_symlink() and not destination.is_symlink(),
        "Account folders must not be symlinks.",
    )
    source, destination = source.resolve(strict=True), destination.resolve(strict=True)
    require(
        source != destination
        and source not in destination.parents
        and destination not in source.parents,
        "Source and destination must be separate folders.",
    )
    src, dst = scan(source), scan(destination)
    src_records, dst_records = records(src), records(dst)
    require(bool(src_records), "No source sessions found.")
    conflicts = [Path(name).stem for name in src_records if name in dst and src[name] != dst[name]]
    require(
        set(replace) <= set(conflicts),
        "A --replace-session ID is not a conflicting source session.",
    )
    transcript_ids = set()
    for record in [*src_records.values(), *dst_records.values()]:
        transcript_ids.update(record.get("priorCliSessionIds", []))
        if record.get("cliSessionId"):
            transcript_ids.add(record["cliSessionId"])
    available = {p.stem for p in projects.glob("*/*.jsonl")}
    require(
        transcript_ids <= available,
        f"Missing conversation files: {sorted(transcript_ids - available)}",
    )
    before = {
        f"{side}/{name}": data
        for side, files in [("source", src), ("destination", dst)]
        for name, data in files.items()
    }
    new_src, new_dst = dict(src), dict(dst)
    for name in src_records:
        new_dst[name] = new_src.pop(name)
        pending = f"waiting-input/{name}"
        require(
            pending not in dst or src.get(pending) == dst[pending],
            f"Destination has different pending input: {name}. Resolve it in Claude first.",
        )
        if pending in new_src:
            new_dst[pending] = new_src.pop(pending)
    new_src[ARCHIVE] = archive(new_src)
    new_dst[ARCHIVE] = archive(new_dst)
    after = {
        f"{side}/{name}": data
        for side, files in [("source", new_src), ("destination", new_dst)]
        for name, data in files.items()
    }
    return Plan(
        source, destination, before, after, sorted(set(conflicts) - set(replace)), len(src_records)
    )


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(
        subprocess.check_output(
            ["mktemp", str(path.parent / ".mvclaude.XXXXXX")], text=True
        ).strip()
    )
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def apply(plan: Plan, backup: Path) -> None:
    stopped()
    require(
        not plan.conflicts,
        f"Choose which source records should replace destination records: {plan.conflicts}",
    )
    backup = backup.expanduser().absolute()
    require(not backup.exists(), f"Backup path already exists: {backup}")
    resolved_backup = backup.resolve()
    require(
        all(
            resolved_backup != root and root not in resolved_backup.parents
            for root in [plan.source, plan.destination]
        ),
        "Keep the backup outside both account folders.",
    )
    current = {
        f"{side}/{name}": data
        for side, root in [("source", plan.source), ("destination", plan.destination)]
        for name, data in scan(root).items()
    }
    require(current == plan.before, "Session files changed after the preview. Run again.")
    backup.mkdir(mode=0o700, parents=True)
    for version, files in [("before", plan.before), ("after", plan.after)]:
        for name, data in files.items():
            path = backup / version / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            require(file_hash(path) == digest(data), f"Backup check failed: {path}")
    before_hashes, after_hashes = hashes(plan.before), hashes(plan.after)
    manifest = {
        "source": str(plan.source),
        "destination": str(plan.destination),
        "before": before_hashes,
        "after": after_hashes,
    }
    (backup / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Backup: {backup}", flush=True)
    stopped()
    # Write destination records before removing any source record.
    keys = sorted(
        plan.before.keys() | plan.after.keys(), key=lambda key: (key.startswith("source/"), key)
    )
    for key in keys:
        path = plan.path(key)
        require(
            file_hash(path) == before_hashes.get(key),
            f"File changed: {path}; restore from {backup}",
        )
        if plan.before.get(key) == plan.after.get(key):
            continue
        if key in plan.after:
            atomic_write(path, plan.after[key])
        else:
            path.unlink()
    for key in keys:
        require(file_hash(plan.path(key)) == after_hashes.get(key), f"Final check failed: {key}")
    print(f"Moved {plan.count} sessions. Conversation files were not changed.")


def restore(backup: Path) -> None:
    stopped()
    manifest = json.loads((backup / "manifest.json").read_text())
    roots = {side: Path(manifest[side]) for side in ["source", "destination"]}
    before, after = manifest["before"], manifest["after"]
    keys = sorted(
        before.keys() | after.keys(), key=lambda key: (key.startswith("destination/"), key)
    )
    paths = {}
    for key in keys:
        side, name = key.split("/", 1)
        relative = Path(name)
        require(
            not relative.is_absolute() and ".." not in relative.parts, f"Invalid backup path: {key}"
        )
        path = roots[side] / relative
        require(not any(p.is_symlink() for p in [path, *path.parents]), f"Refusing symlink: {path}")
        paths[key] = path
        require(
            file_hash(path) in {before.get(key), after.get(key)},
            f"File changed since the move: {path}. Restore manually to preserve later work.",
        )
        if key in before:
            require(file_hash(backup / "before" / key) == before[key], f"Backup damaged: {key}")
    for key in keys:
        path = paths[key]
        require(
            file_hash(path) in {before.get(key), after.get(key)},
            f"File changed during restore: {path}",
        )
        if key in before:
            atomic_write(path, (backup / "before" / key).read_bytes())
        elif path.exists():
            path.unlink()
    for key in keys:
        require(file_hash(paths[key]) == before.get(key), f"Restore check failed: {key}")
    print("Restored the session records. Conversation files were not changed.")


def accounts(data_dir: Path, cli_config: Path, aliases: dict | None = None) -> list[dict]:
    config_path = data_dir / "config.json"
    desktop = json.loads(config_path.read_text()) if config_path.exists() else {}
    cli = json.loads(cli_config.read_text()) if cli_config.exists() else {}
    identity = cli.get("oauthAccount", {})
    cli_id = identity.get("accountUuid")
    desktop_id = desktop.get("lastKnownAccountUuid")
    store = data_dir / "claude-code-sessions"
    account_dirs = (
        sorted(path for path in store.iterdir() if path.is_dir()) if store.exists() else []
    )
    ids = {path.name for path in account_dirs} | {value for value in [cli_id, desktop_id] if value}
    result = []
    for account_id in sorted(ids):
        organizations = []
        folder = store / account_id
        if folder.is_dir():
            for org in sorted(path for path in folder.iterdir() if path.is_dir()):
                sessions = records(scan(org))
                organizations.append(
                    {
                        "organization_id": org.name,
                        "path": str(org),
                        "sessions": len(sessions),
                        "archived": sum(
                            bool(record.get("isArchived")) for record in sessions.values()
                        ),
                    }
                )
        result.append(
            {
                "account_id": account_id,
                "email": identity.get("emailAddress") if account_id == cli_id else None,
                "cli_saved_account": account_id == cli_id,
                "desktop_last_used": account_id == desktop_id,
                "organizations": organizations,
                "aliases": {
                    name: entry["organization_id"]
                    for name, entry in (aliases or {}).items()
                    if entry["account_id"] == account_id
                },
            }
        )
    return result


def print_accounts(rows: list[dict]) -> None:
    if not rows:
        print("No saved accounts or Desktop session folders found.")
    for row in rows:
        print(f"{row['email'] or 'Email unknown'} — {row['account_id']}")
        print(
            f"  CLI saved account: {row['cli_saved_account']}; Desktop last used: {row['desktop_last_used']}"
        )
        if row["aliases"]:
            print(f"  Saved aliases: {', '.join(row['aliases'])}")
        for org in row["organizations"]:
            print(
                f"  Organization: {org['organization_id']}; sessions: {org['sessions']}; archived: {org['archived']}"
            )
            print(f"  Folder: {org['path']}")


def read_aliases(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def named_paths(reference: str, data_dir: Path, cli_config: Path, aliases: dict) -> set[Path]:
    store = data_dir / "claude-code-sessions"
    matches = set()
    name = reference.casefold()
    if name in aliases:
        entry = aliases[name]
        for key in ["account_id", "organization_id"]:
            require(
                Path(entry[key]).name == entry[key] and entry[key] not in [".", ".."],
                f"Invalid alias {name}: {key}",
            )
        matches.add(store / entry["account_id"] / entry["organization_id"])
    cli = json.loads(cli_config.read_text()) if cli_config.exists() else {}
    identity = cli.get("oauthAccount", {})
    email = identity.get("emailAddress")
    if email and email.casefold() == name:
        matches.add(store / identity["accountUuid"] / identity["organizationUuid"])
    if "/" not in reference and (store / reference).is_dir():
        matches.update(path for path in (store / reference).iterdir() if path.is_dir())
    return matches


def resolve_account(reference: str, data_dir: Path, cli_config: Path, aliases: dict) -> Path:
    path = Path(reference).expanduser()
    if "/" in reference or reference in [".", ".."] or reference.startswith("~"):
        require(path.is_dir(), f"Session folder does not exist: {path}")
        return path.resolve()
    matches = named_paths(reference, data_dir, cli_config, aliases)
    if path.is_dir():
        matches.add(path.resolve())
    matches = {match.resolve() for match in matches}
    require(
        bool(matches),
        f"Unknown account or alias: {reference}. Run 'mvclaude accounts', then 'mvclaude alias NAME ACCOUNT_ID ORGANIZATION_ID', or use a folder path.",
    )
    require(
        len(matches) == 1,
        f"Ambiguous account or alias: {reference}. Use an exact folder path:\n"
        + "\n".join(str(p) for p in sorted(matches)),
    )
    selected = next(iter(matches))
    require(
        selected.is_dir(),
        f"Saved account folder no longer exists: {selected}. Update the alias or use a folder path.",
    )
    return selected


def save_alias(
    name: str,
    account_id: str,
    organization_id: str,
    data_dir: Path,
    cli_config: Path,
    path: Path,
    replace: bool,
) -> None:
    require(
        bool(name)
        and "/" not in name
        and not name.startswith(("~", "-"))
        and name not in [".", ".."],
        "Use a nonempty email or short name without path separators.",
    )
    for value in [account_id, organization_id]:
        require(
            Path(value).name == value and value not in [".", ".."],
            "Use account and organization IDs, not paths.",
        )
    folder = data_dir / "claude-code-sessions" / account_id / organization_id
    require(folder.is_dir(), f"Session folder does not exist: {folder}")
    name = name.casefold()
    aliases = read_aliases(path)
    target = {"account_id": account_id, "organization_id": organization_id}
    known = named_paths(name, data_dir, cli_config, {})
    require(
        not known or {p.resolve() for p in known} == {folder.resolve()},
        f"Alias {name} conflicts with a known account. Choose a different name or use a folder path.",
    )
    require(
        name not in aliases or aliases[name] == target or replace,
        f"Alias {name} already points elsewhere; use --replace to change it.",
    )
    aliases[name] = target
    require(not path.is_symlink(), f"Refusing symlink: {path}")
    atomic_write(path, (json.dumps(aliases, indent=2) + "\n").encode())
    print(f"Saved {name}: {folder.resolve()}")


def account_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data-dir", type=Path, default=Path.home() / "Library/Application Support/Claude"
    )
    parser.add_argument("--cli-config", type=Path, default=Path.home() / ".claude.json")
    parser.add_argument(
        "--aliases",
        type=Path,
        default=Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        / "mvclaude/accounts.json",
    )


def skill_text() -> str:
    return resources.files("mvclaude_skill").joinpath("SKILL.md").read_text(encoding="utf-8")


def install_skill(mode: str | None, outdir: Path | None, force: bool) -> Path:
    if outdir is not None:
        target = outdir.expanduser().absolute()
    else:
        roots = {
            "codex": Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")),
            "claude": Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")),
            "codex-project": Path.cwd() / ".codex",
            "claude-project": Path.cwd() / ".claude",
        }
        require(mode in roots, f"Unknown skill installation mode: {mode}")
        target = roots[str(mode)].expanduser().absolute() / "skills/mvclaude"
    require(not target.is_symlink(), f"Refusing symlink: {target}")
    require(
        not target.exists() or force,
        f"Skill directory exists: {target}; use --force to replace SKILL.md.",
    )
    require(not (target / "SKILL.md").is_symlink(), f"Refusing symlink: {target / 'SKILL.md'}")
    atomic_write(target / "SKILL.md", skill_text().encode("utf-8"))
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    skill = commands.add_parser("skill", help="Print or install the bundled agent skill.")
    target = skill.add_mutually_exclusive_group()
    target.add_argument(
        "-m", "--mode", choices=["codex", "claude", "codex-project", "claude-project"]
    )
    target.add_argument("-o", "--outdir", type=Path, help="Write SKILL.md into this directory.")
    skill.add_argument("-f", "--force", action="store_true", help="Replace an existing SKILL.md.")
    listing = commands.add_parser(
        "accounts", help="List saved accounts and Desktop session folders."
    )
    account_options(listing)
    listing.add_argument("--json", action="store_true", help="Print structured account data.")
    move = commands.add_parser("move", help="Preview a move; add --apply to change files.")
    move.add_argument("source", help="Email, saved alias, account ID, or session folder.")
    move.add_argument("destination", help="Email, saved alias, account ID, or session folder.")
    account_options(move)
    move.add_argument("--projects", type=Path, default=Path.home() / ".claude/projects")
    move.add_argument("--replace-session", action="append", default=[], metavar="SESSION_ID")
    move.add_argument("--apply", action="store_true")
    move.add_argument("--backup", type=Path, help="New backup directory; required with --apply.")
    alias = commands.add_parser("alias", help="Save a name for an account and organization.")
    alias.add_argument("name")
    alias.add_argument("account_id")
    alias.add_argument("organization_id")
    alias.add_argument("--replace", action="store_true", help="Replace an existing alias mapping.")
    account_options(alias)
    undo = commands.add_parser("restore", help="Restore a completed or interrupted move.")
    undo.add_argument("backup", type=Path)
    args = parser.parse_args()
    if args.command == "skill":
        if args.mode is not None or args.outdir is not None:
            print(f"Installed skill: {install_skill(args.mode, args.outdir, args.force)}")
        else:
            require(not args.force, "--force requires --mode or --outdir.")
            print(skill_text(), end="")
        return
    if args.command == "accounts":
        rows = accounts(
            args.data_dir.expanduser().resolve(),
            args.cli_config.expanduser(),
            read_aliases(args.aliases.expanduser()),
        )
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            print_accounts(rows)
        return
    if args.command == "alias":
        save_alias(
            args.name,
            args.account_id,
            args.organization_id,
            args.data_dir.expanduser(),
            args.cli_config.expanduser(),
            args.aliases.expanduser(),
            args.replace,
        )
        return
    if args.command == "restore":
        restore(args.backup.expanduser().resolve(strict=True))
        return
    aliases = read_aliases(args.aliases.expanduser())
    source = resolve_account(
        args.source, args.data_dir.expanduser(), args.cli_config.expanduser(), aliases
    )
    destination = resolve_account(
        args.destination, args.data_dir.expanduser(), args.cli_config.expanduser(), aliases
    )
    plan = make_plan(
        source,
        destination,
        args.projects.expanduser(),
        args.replace_session,
    )
    print(f"Source: {plan.source}\nDestination: {plan.destination}\nSessions to move: {plan.count}")
    print(f"Unresolved conflicts: {', '.join(plan.conflicts) or 'none'}")
    if args.apply:
        require(args.backup is not None, "--apply requires --backup.")
        apply(plan, args.backup)
    else:
        print("Preview only. No files changed.")


if __name__ == "__main__":
    main()
