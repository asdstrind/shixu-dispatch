"""Portable history and sandbox backups using disposable instances only, with no external API calls."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from qa.support import isolated
from studio import lab, shelf
from studio.base import ROOT, Problem, dump, parse, sha
from studio.history import History
from studio.jobs import Jobs
from studio.server import Handler


def reader(history):
    return SimpleNamespace(history=history, get=history.get)


def corrupt(row, **changes):
    # Even a self-consistent file digest must not authorize the payload.
    modified = {k: v for k, v in (row | changes).items() if k != "id"}
    return dict(modified, id=sha(modified))


def changed_archive(path, target, edit):
    with ZipFile(path) as src:
        files = {name: src.read(name) for name in src.namelist()}
    manifest, rows = parse(files["manifest.json"]), parse(files["branches.json"])
    edit(files, rows)
    files["branches.json"] = dump(rows).encode()
    manifest.update(
        history=sha(files["history.sqlite3"]), branches=sha(files["branches.json"]), branch_count=len(rows)
    )
    files["manifest.json"] = dump(manifest).encode()
    with ZipFile(target, "x") as dst:
        for name, data in files.items():
            dst.writestr(name, data)
    return target


class ShelfTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated(self)
        self.enterContext(patch.dict(os.environ, {"DISPATCH_OFFLINE": "1"}))
        self.folder = self.home / "archives"
        self.history = History(self.home / "instance")
        self.root = self.history.root
        self.jobs = reader(self.history)

    def save(self, name="保留开工时刻", jobs=None, run=None):
        instance = lab.Lab(jobs or self.jobs, "S2", run)
        move = dict(task="T05", machine="M02", start=670, at=600, method="flow")
        branch = instance.evaluate(dict(seed="substitute" if run else "disrupted", moves=[move]))
        return lab.save(instance, branch, name)

    def with_history(self):
        jobs = Jobs(self.root)
        try:
            body = dict(text="请核对交期并重新比较两种调整方案。", ref="S2", mode="offline")
            run = jobs.wait(jobs.submit(dict(body, request_id=uuid4().hex))["id"])
            self.assertEqual(run["status"], "done")
            row = self.save(jobs=jobs, run=run["id"])
            return run, row
        finally:
            jobs.close()

    def test_v2_round_trip_in_a_new_process(self):
        run, first = self.with_history()
        x = lab.Lab(self.jobs, "E02")
        pin = dict(task="A02T1", machine="M02", at=600, start=720, method="exact")
        branch = x.evaluate(dict(seed="disrupted", moves=[pin]))
        other = x.alternative(branch, 600)
        second = lab.save(x, x.evaluate(other["recipe"]), "可复算的替代候选")
        self.assertIn("start_sha256", second["recipe"])
        marker = uuid4().hex
        (self.root / "connections.local.json").write_text(marker, encoding="utf-8")
        (self.root / "sandbox" / "notes.json").write_text(marker, encoding="utf-8")
        archive, stats = self.history.backup(self.folder, details=True)
        self.assertEqual((stats["runs"], stats["branches"], stats["branch_errors"]), (1, 2, 0))
        with ZipFile(archive) as z:
            self.assertEqual(sorted(z.namelist()), ["branches.json", "history.sqlite3", "manifest.json"])
            self.assertEqual(parse(z.read("manifest.json"))["version"], 2)
            rows = parse(z.read("branches.json"))
            self.assertCountEqual(rows, [first, second])
            for key in ("text", "profile", "events", "plan", "frames", "input", "api_key"):
                self.assertNotIn('"' + key + '":', dump(rows))
            self.assertNotIn(marker.encode(), b"".join(z.read(k) for k in z.namelist()))
            self.assertEqual(self.history.inspect_backup(archive), z.read("history.sqlite3"))

        target = self.home / "new instance"
        program = (
            "import sys;sys.path.insert(0,'.');from pathlib import Path;"
            "from studio.history import History;from studio.base import dump;"
            "target,archive,folder=map(Path,sys.argv[1:]);"
            "print(dump(History(target,initialize=False).restore(archive,folder)))"
        )
        result = subprocess.check_output(
            [sys.executable, "-I", "-B", "-S", "-X", "utf8", "-c", program, target, archive, self.folder],
            cwd=ROOT,
            timeout=40,
        )
        restored = History(target)
        self.assertEqual(parse(result)["branches"], 2)
        self.assertEqual(restored.verify(), stats)
        self.assertEqual(restored.get(run["id"]), run)
        restored_jobs = reader(restored)
        self.assertCountEqual(lab.saved(restored_jobs)["items"], rows)
        for row in rows:
            replay = lab.Lab(restored_jobs, row["ref"], row["run"]).evaluate(row["recipe"])
            self.assertEqual(replay["receipt"], row["receipt"])
        self.assertFalse((target / "connections.local.json").exists())

    def test_v1_clears_active_shelf_but_preserves_previous_and_damaged_files(self):
        v1 = self.history.backup(self.folder)
        with ZipFile(v1) as archive:
            self.assertEqual(sorted(archive.namelist()), ["history.sqlite3", "manifest.json"])
            self.assertEqual(parse(archive.read("manifest.json"))["version"], 1)
        run, branch = self.with_history()
        broken = self.root / "sandbox" / ("a" * 64 + ".json")
        broken.write_bytes(b"broken")
        old = self.history.restore(v1, self.folder)
        self.assertEqual((old["runs"], old["branches"]), (0, 0))
        self.assertEqual(lab.saved(self.jobs), dict(items=[], unreadable=0))
        folder = self.root / old["previous_branches"]
        self.assertEqual((folder / broken.name).read_bytes(), b"broken")
        self.assertEqual(parse((folder / (branch["id"] + ".json")).read_bytes()), branch)
        previous = self.history.restore(self.folder / old["previous"], self.folder)
        self.assertEqual((previous["runs"], previous["branches"]), (1, 1))
        self.assertEqual(self.history.get(run["id"]), run)
        self.assertEqual(lab.saved(self.jobs), dict(items=[branch], unreadable=0))

    def test_bad_local_branches_cannot_spoil_valid_backups_or_expose_extra_data(self):
        row = self.save()
        folder = self.root / "sandbox"
        marker = uuid4().hex
        errors = [
            corrupt(row, finish=row["finish"] + 1),
            corrupt(row, source="1" * 64),
            corrupt(row, profile=marker),
            corrupt(row, recipe=dict(row["recipe"], text=marker)),
            corrupt(row, receipt="a" * 64),
            corrupt(row, name="密钥=未授权"),
            corrupt(row, run="1" * 32),
            corrupt(row, hypothetical=1),
            corrupt(row, created="invalid"),
            corrupt(row, metrics=dict(row["metrics"], urgent_delay=False)),
        ]
        for entry in errors:
            (folder / (entry["id"] + ".json")).write_text(dump(entry), encoding="utf-8")
        (folder / ("b" * 64 + ".json")).write_bytes(b"1" * (shelf.ENTRY_BYTES + 1))
        self.assertEqual(lab.saved(self.jobs), dict(items=[row], unreadable=len(errors) + 1))

        # Exercise the same handler that returns the browser's backup counts.
        jobs = Jobs(self.root)
        try:
            handler = SimpleNamespace(server=SimpleNamespace(jobs=jobs, backups=self.folder))
            stats = Handler.post_api(handler, "/api/backup", {})
        finally:
            jobs.close()
        self.assertEqual(stats["branches"], 1)
        self.assertEqual(stats["branch_errors"], len(errors) + 1)
        with ZipFile(self.folder / stats["name"]) as z:
            self.assertEqual(parse(z.read("branches.json")), [row])
            self.assertNotIn(marker.encode(), z.read("branches.json"))
        # An instance with no usable branches still has a fully usable legacy history backup.
        (folder / (row["id"] + ".json")).write_bytes(b"broken")
        plain = self.history.backup(self.folder)
        with ZipFile(plain) as z:
            self.assertNotIn("branches.json", z.namelist())

    def test_tampered_archives_rejected_before_swapping_old_ledger_or_shelf(self):
        run, row = self.with_history()
        archive = self.history.backup(self.folder)
        other = History(self.home / "unrelated")
        empty = other.inspect_backup(other.backup(self.folder))
        edits = [
            lambda files, rows: rows.append(rows[0]),
            lambda files, rows: files.update({"extra": b"unexpected"}),
            # A matching run exists only in the current instance, not in the packaged database.
            lambda files, rows: files.update({"history.sqlite3": empty}),
        ]
        for forged in [
            corrupt(row, source="0" * 64),
            corrupt(row, recipe=dict(row["recipe"], moves=[])),
            corrupt(row, receipt="0" * 64),
            corrupt(row, name="api key=forged"),
            corrupt(row, metrics={}),
            corrupt(row, finish=0),
            corrupt(row, recipe=dict(row["recipe"], plan={})),
        ]:
            edits.append(lambda files, rows, entry=forged: rows.__setitem__(0, entry))
        for n, edit in enumerate(edits):
            with self.subTest(case=n):
                damaged = changed_archive(archive, self.folder / f"bad-{n}.zip", edit)
                with self.assertRaises(Problem):
                    self.history.inspect_backup(damaged)
                with self.assertRaises(Problem):
                    self.history.restore(damaged, self.folder)
                self.assertEqual(self.history.get(run["id"]), run)
                self.assertEqual(lab.saved(self.jobs)["items"], [row])
                self.assertFalse(list(self.root.glob("pre-restore-*")))

    def test_failed_swap_rolls_back_both_directories_and_database(self):
        run, row = self.with_history()
        old = self.root / "sandbox"
        other = History(self.home / "newer")
        incoming = self.save("另一条安排", reader(other))
        archive = other.backup(self.folder)
        replace = os.replace
        for stop in ("retire", "activate", "database"):

            def fail(source, target, *args, stop=stop, **kwargs):
                if (
                    stop == "retire"
                    and Path(source) == old
                    or stop == "activate"
                    and Path(target) == old
                    and Path(source).name == "sandbox"
                    or stop == "database"
                    and Path(target) == self.history.path
                ):
                    raise PermissionError("Injected swap failure")
                return replace(source, target, *args, **kwargs)

            with self.subTest(step=stop):
                with patch("studio.history.os.replace", side_effect=fail), self.assertRaises(PermissionError):
                    self.history.restore(archive, self.folder)
                self.assertEqual(self.history.get(run["id"]), run)
                self.assertEqual(lab.saved(self.jobs)["items"], [row])
                self.assertFalse(list(self.root.glob("restore-*")))
        # A later retry succeeds and never merges two instances' unbound branches.
        before = self.history.restore(archive, self.folder)
        self.assertEqual(before["runs"], 0)
        self.assertEqual(lab.saved(self.jobs)["items"], [incoming])
        self.history.restore(self.folder / before["previous"], self.folder)
        self.assertEqual(lab.saved(self.jobs)["items"], [row])
