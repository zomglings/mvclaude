import contextlib
import io
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import mvclaude as mv


class SessionMoveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(subprocess.check_output(["mktemp", "-d"], text=True).strip()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.source, self.destination, self.projects = [
            self.root / name for name in ["source", "destination", "projects"]
        ]
        for path in [self.source, self.destination, self.projects / "project"]:
            path.mkdir(parents=True)
        self.backup = self.root / "backup"
        self.record(self.source, "local_one", archived=True)
        self.record(self.destination, "local_two")
        self.before = (mv.scan(self.source), mv.scan(self.destination))
        self.stdout = contextlib.redirect_stdout(io.StringIO())
        self.stdout.__enter__()
        self.addCleanup(self.stdout.__exit__, None, None, None)

    def record(self, folder, session, archived=False, title="Title"):
        data = {
            "sessionId": session,
            "cliSessionId": session,
            "title": title,
            "isArchived": archived,
        }
        (folder / f"{session}.json").write_text(json.dumps(data))
        (self.projects / "project" / f"{session}.jsonl").write_text('{"message":"conversation"}\n')

    def plan(self, replace=None):
        return mv.make_plan(self.source, self.destination, self.projects, replace or [])

    def apply(self, plan=None):
        with patch.object(mv, "stopped"):
            mv.apply(plan or self.plan(), self.backup)

    def restore(self):
        with patch.object(mv, "stopped"):
            mv.restore(self.backup)

    def test_move_and_restore_preserve_records_transcripts_and_unrelated_files(self):
        (self.source / "scheduled-tasks.json").write_text("[]")
        transcript = (self.projects / "project/local_one.jsonl").read_bytes()
        self.apply()
        self.assertFalse((self.source / "local_one.json").exists())
        self.assertEqual(
            mv.records(mv.scan(self.destination)).keys(), {"local_one.json", "local_two.json"}
        )
        self.assertEqual(
            json.loads((self.destination / mv.ARCHIVE).read_text())["archived"], ["local_one"]
        )
        self.restore()
        self.assertEqual((mv.scan(self.source), mv.scan(self.destination)), self.before)
        self.assertEqual((self.source / "scheduled-tasks.json").read_text(), "[]")
        self.assertEqual((self.projects / "project/local_one.jsonl").read_bytes(), transcript)

    def test_conflict_requires_explicit_choice_and_restores_both_versions(self):
        self.record(self.destination, "local_one", title="Destination version")
        before = (mv.scan(self.source), mv.scan(self.destination))
        with self.assertRaisesRegex(ValueError, "Choose which"):
            self.apply()
        self.assertFalse(self.backup.exists())
        self.apply(self.plan(["local_one"]))
        self.restore()
        self.assertEqual((mv.scan(self.source), mv.scan(self.destination)), before)

    def test_identical_records_need_no_conflict_choice(self):
        shutil.copy2(self.source / "local_one.json", self.destination / "local_one.json")
        self.assertEqual(self.plan().conflicts, [])
        self.apply()
        self.assertEqual(len(mv.records(mv.scan(self.destination))), 2)

    def test_pending_input_moves_and_restores(self):
        (self.source / "waiting-input").mkdir()
        pending = self.source / "waiting-input/local_one.json"
        pending.write_text('{"sessionId":"local_one","held":[]}')
        original = pending.read_bytes()
        self.apply()
        self.assertFalse(pending.exists())
        self.assertEqual((self.destination / "waiting-input/local_one.json").read_bytes(), original)
        self.restore()
        self.assertEqual(pending.read_bytes(), original)

    def test_pending_input_conflict_is_refused(self):
        (self.destination / "waiting-input").mkdir()
        (self.destination / "waiting-input/local_one.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "different pending input"):
            self.plan()

    def test_changed_plan_is_refused_before_backup(self):
        plan = self.plan()
        self.record(self.source, "local_new")
        with self.assertRaisesRegex(ValueError, "changed after"):
            self.apply(plan)
        self.assertFalse(self.backup.exists())

    def test_restore_refuses_later_edits_without_changing_any_file(self):
        self.apply()
        self.record(self.destination, "local_one", title="Later work")
        before = (mv.scan(self.source), mv.scan(self.destination))
        with self.assertRaisesRegex(ValueError, "changed since"):
            self.restore()
        self.assertEqual((mv.scan(self.source), mv.scan(self.destination)), before)

    def test_restore_recovers_interrupted_move(self):
        write = mv.atomic_write
        calls = 0

        def interrupted(path, data):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("Simulated interruption")
            write(path, data)

        with patch.object(mv, "atomic_write", interrupted), self.assertRaises(OSError):
            self.apply()
        self.restore()
        self.assertEqual((mv.scan(self.source), mv.scan(self.destination)), self.before)

    def test_restore_recovers_interruption_after_source_removal(self):
        unlink = Path.unlink

        def interrupted(path, *args, **kwargs):
            result = unlink(path, *args, **kwargs)
            if path == self.source / "local_one.json":
                raise OSError("Simulated interruption after removal")
            return result

        with patch.object(Path, "unlink", interrupted), self.assertRaises(OSError):
            self.apply()
        self.assertFalse((self.source / "local_one.json").exists())
        self.restore()
        self.assertEqual((mv.scan(self.source), mv.scan(self.destination)), self.before)

    def test_damaged_backup_is_refused_before_restore(self):
        self.apply()
        (self.backup / "before/source/local_one.json").write_text("damaged")
        before = (mv.scan(self.source), mv.scan(self.destination))
        with self.assertRaisesRegex(ValueError, "Backup damaged"):
            self.restore()
        self.assertEqual((mv.scan(self.source), mv.scan(self.destination)), before)

    def test_restore_preserves_unrelated_new_session(self):
        self.apply()
        self.record(self.destination, "local_new")
        original = (self.destination / "local_new.json").read_bytes()
        self.restore()
        self.assertEqual((self.destination / "local_new.json").read_bytes(), original)

    def test_missing_transcript_is_refused(self):
        (self.projects / "project/local_one.jsonl").unlink()
        with self.assertRaisesRegex(ValueError, "Missing conversation"):
            self.plan()

    def test_symlink_is_refused(self):
        path = self.source / "local_link.json"
        path.symlink_to(self.source / "local_one.json")
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.plan()

    def test_running_desktop_or_worker_is_refused(self):
        for process in [
            "/Applications/Claude.app/Contents/MacOS/Claude",
            "/Users/example/Library/Application Support/Claude/claude-code/1/claude",
        ]:
            with patch.object(subprocess, "check_output", return_value=process):
                with self.assertRaisesRegex(ValueError, "Quit Claude"):
                    mv.stopped()

    def test_cli_preview_does_not_write(self):
        result = subprocess.run(
            [
                "python3",
                str(Path(mv.__file__)),
                "move",
                str(self.source),
                str(self.destination),
                "--projects",
                str(self.projects),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("Preview only", result.stdout)
        self.assertEqual((mv.scan(self.source), mv.scan(self.destination)), self.before)


class AccountListingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(subprocess.check_output(["mktemp", "-d"], text=True).strip()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.desktop = self.root / "Desktop"
        self.cli = self.root / "cli.json"
        self.store = self.desktop / "claude-code-sessions"
        self.org = self.store / "account-one/org-one"
        self.org.mkdir(parents=True)
        (self.store / "account-two/empty-org").mkdir(parents=True)
        (self.org / "local_one.json").write_text(
            json.dumps({"sessionId": "local_one", "isArchived": True})
        )
        self.cli.write_text(
            json.dumps(
                {
                    "oauthAccount": {
                        "accountUuid": "account-one",
                        "emailAddress": "one@example.com",
                    },
                    "secret": "DO-NOT-PRINT",
                }
            )
        )
        (self.desktop / "config.json").write_text(
            json.dumps({"lastKnownAccountUuid": "account-two", "token": "DO-NOT-PRINT"})
        )

    def test_known_unknown_and_empty_accounts(self):
        before = {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        rows = mv.accounts(self.desktop, self.cli)
        one, two = rows
        self.assertEqual(one["email"], "one@example.com")
        self.assertTrue(one["cli_saved_account"])
        self.assertFalse(one["desktop_last_used"])
        self.assertEqual(one["organizations"][0]["sessions"], 1)
        self.assertEqual(one["organizations"][0]["archived"], 1)
        self.assertIsNone(two["email"])
        self.assertTrue(two["desktop_last_used"])
        self.assertEqual(two["organizations"][0]["sessions"], 0)
        self.assertEqual(
            before, {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        )

    def test_missing_optional_configuration_and_store(self):
        self.assertEqual(mv.accounts(self.root / "absent", self.root / "absent.json"), [])

    def test_saved_accounts_without_session_folders(self):
        shutil.rmtree(self.store)
        rows = mv.accounts(self.desktop, self.cli)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["organizations"] == [] for row in rows))

    def test_invalid_existing_configuration_fails(self):
        self.cli.write_text("broken json")
        with self.assertRaises(json.JSONDecodeError):
            mv.accounts(self.desktop, self.cli)

    def test_cli_json_excludes_credentials(self):
        result = subprocess.run(
            [
                "python3",
                str(Path(mv.__file__)),
                "accounts",
                "--json",
                "--data-dir",
                str(self.desktop),
                "--cli-config",
                str(self.cli),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertNotIn("DO-NOT-PRINT", result.stdout)
        self.assertEqual(json.loads(result.stdout), mv.accounts(self.desktop, self.cli))


class SkillTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(subprocess.check_output(["mktemp", "-d"], text=True).strip()).resolve()
        self.addCleanup(shutil.rmtree, self.root)

    def test_custom_install_matches_bundled_text(self):
        target = self.root / "custom"
        self.assertEqual(mv.install_skill(None, target, False), target)
        self.assertEqual((target / "SKILL.md").read_text(), mv.skill_text())

    def test_existing_skill_requires_force_and_preserves_other_files(self):
        target = self.root / "custom"
        target.mkdir()
        (target / "SKILL.md").write_text("User instructions")
        (target / "notes.txt").write_text("User notes")
        with self.assertRaisesRegex(ValueError, "exists"):
            mv.install_skill(None, target, False)
        self.assertEqual((target / "SKILL.md").read_text(), "User instructions")
        mv.install_skill(None, target, True)
        self.assertEqual((target / "SKILL.md").read_text(), mv.skill_text())
        self.assertEqual((target / "notes.txt").read_text(), "User notes")

    def test_global_modes_use_configured_roots(self):
        for mode, variable in [("codex", "CODEX_HOME"), ("claude", "CLAUDE_CONFIG_DIR")]:
            root = self.root / mode
            with patch.dict(os.environ, {variable: str(root)}):
                self.assertEqual(mv.install_skill(mode, None, False), root / "skills/mvclaude")

    def test_project_mode_uses_current_directory(self):
        with patch.object(Path, "cwd", return_value=self.root):
            target = mv.install_skill("codex-project", None, False)
        self.assertEqual(target, self.root / ".codex/skills/mvclaude")

    def test_symlink_cannot_be_overwritten_with_force(self):
        original = self.root / "original"
        original.mkdir()
        (original / "SKILL.md").write_text("Keep")
        link = self.root / "link"
        link.symlink_to(original)
        with self.assertRaisesRegex(ValueError, "symlink"):
            mv.install_skill(None, link, True)
        self.assertEqual((original / "SKILL.md").read_text(), "Keep")

    def test_cli_prints_skill_outside_repository(self):
        result = subprocess.run(
            ["python3", str(Path(mv.__file__)), "skill"],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(result.stdout, mv.skill_text())
        self.assertEqual(list(self.root.iterdir()), [])


class AccountSelectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(subprocess.check_output(["mktemp", "-d"], text=True).strip()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.data = self.root / "desktop"
        self.store = self.data / "claude-code-sessions"
        self.source = self.store / "account-one/org-one"
        self.destination = self.store / "account-two/org-two"
        self.source.mkdir(parents=True)
        self.destination.mkdir(parents=True)
        self.cli = self.root / "cli.json"
        self.cli.write_text(
            json.dumps(
                {
                    "oauthAccount": {
                        "accountUuid": "account-one",
                        "organizationUuid": "org-one",
                        "emailAddress": "one@example.com",
                    }
                }
            )
        )
        self.alias_file = self.root / "aliases.json"
        self.aliases = {
            "two@example.com": {"account_id": "account-two", "organization_id": "org-two"}
        }
        self.alias_file.write_text(json.dumps(self.aliases))
        (self.source / "local_one.json").write_text(json.dumps({"sessionId": "local_one"}))

    def resolve(self, value):
        return mv.resolve_account(value, self.data, self.cli, self.aliases)

    def test_email_alias_id_and_path_resolve_to_expected_folders(self):
        for value in ["ONE@example.com", "account-one", str(self.source)]:
            self.assertEqual(self.resolve(value), self.source)
        self.assertEqual(self.resolve("TWO@example.com"), self.destination)

    def test_multiple_organizations_require_explicit_choice(self):
        extra = self.store / "account-two/another-org"
        extra.mkdir()
        with self.assertRaisesRegex(ValueError, "Ambiguous") as error:
            self.resolve("account-two")
        self.assertIn(str(extra), str(error.exception))
        self.assertEqual(self.resolve("two@example.com"), self.destination)

    def test_unknown_and_stale_alias_fail(self):
        with self.assertRaisesRegex(ValueError, "Unknown"):
            self.resolve("missing@example.com")
        self.destination.rmdir()
        with self.assertRaisesRegex(ValueError, "no longer exists"):
            self.resolve("two@example.com")

    def test_alias_cannot_silently_override_known_email(self):
        self.aliases["one@example.com"] = self.aliases["two@example.com"]
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            self.resolve("one@example.com")
        with self.assertRaisesRegex(ValueError, "conflicts with a known account"):
            mv.save_alias(
                "one@example.com",
                "account-two",
                "org-two",
                self.data,
                self.cli,
                self.alias_file,
                True,
            )

    def test_save_preserves_other_aliases_and_requires_explicit_replacement(self):
        with contextlib.redirect_stdout(io.StringIO()):
            mv.save_alias(
                "personal", "account-one", "org-one", self.data, self.cli, self.alias_file, False
            )
            with self.assertRaisesRegex(ValueError, "already points elsewhere"):
                mv.save_alias(
                    "personal",
                    "account-two",
                    "org-two",
                    self.data,
                    self.cli,
                    self.alias_file,
                    False,
                )
            mv.save_alias(
                "personal", "account-two", "org-two", self.data, self.cli, self.alias_file, True
            )
        entries = mv.read_aliases(self.alias_file)
        self.assertEqual(entries["two@example.com"], self.aliases["two@example.com"])
        self.assertEqual(entries["personal"], self.aliases["two@example.com"])

    def test_alias_does_not_guess_a_confirmed_email_in_listing(self):
        rows = mv.accounts(self.data, self.cli, self.aliases)
        self.assertIsNone(rows[1]["email"])
        self.assertEqual(rows[1]["aliases"], {"two@example.com": "org-two"})

    def test_directory_and_alias_collision_requires_explicit_path(self):
        local = self.root / "two@example.com"
        local.mkdir()
        original = Path.cwd()
        try:
            os.chdir(self.root)
            with self.assertRaisesRegex(ValueError, "Ambiguous"):
                self.resolve("two@example.com")
            self.assertEqual(self.resolve("./two@example.com"), local)
        finally:
            os.chdir(original)

    def test_alias_move_preview_does_not_move_sessions(self):
        result = subprocess.run(
            [
                "python3",
                str(Path(mv.__file__)),
                "move",
                "one@example.com",
                "two@example.com",
                "--data-dir",
                str(self.data),
                "--cli-config",
                str(self.cli),
                "--aliases",
                str(self.alias_file),
                "--projects",
                str(self.root / "projects"),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn(str(self.source), result.stdout)
        self.assertIn(str(self.destination), result.stdout)
        self.assertIn("Preview only", result.stdout)
        self.assertTrue((self.source / "local_one.json").exists())
        self.assertEqual(list(self.destination.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
