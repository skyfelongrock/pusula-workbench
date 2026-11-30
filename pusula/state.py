"""Single-controller durable task state with fenced attempts and verified artifacts."""

import contextlib
import hashlib
import json
import os
import sqlite3
import uuid
from dataclasses import asdict
from pathlib import Path

from .io import MAX_JSON_BYTES, canonical_json, digest, parse_json, read_bounded, utc_now, within, write_json
from .policy import GateResult, evaluate_gates, validate_policy


class WorkspaceBusy(RuntimeError):
    pass


def group_is_gone(pid):
    """Probe the recorded process group. A start timestamp cannot authorize signalling it."""
    if os.name != "posix" or type(pid) is not int or pid < 2:
        return False
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):
        pass
    return False


class Store:
    def __init__(self, workspace):
        self.workspace = Path(workspace).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.workspace / "state.sqlite3", timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._locked = False
        try:
            self._initialize()
        except Exception:
            self.close()
            raise

    def _initialize(self):
        if self.db.execute("PRAGMA user_version").fetchone()[0] == 3:
            return
        with self.lock(), self.db:
            self.db.execute("BEGIN IMMEDIATE")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version == 3:
                return
            if version not in (0, 1, 2):
                raise ValueError("Unsupported workspace database version")
            if version == 0:
                self.db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, mode TEXT NOT NULL,
                    input_json TEXT NOT NULL, input_hash TEXT NOT NULL,
                    policy_json TEXT NOT NULL, policy_hash TEXT NOT NULL,
                    status TEXT NOT NULL, attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    output_path TEXT, output_hash TEXT, last_error TEXT,
                    UNIQUE(kind, mode, input_hash, policy_hash))""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id), number INTEGER NOT NULL,
                    status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
                    heartbeat_at TEXT, log_dir TEXT NOT NULL, pid INTEGER, process_identity TEXT,
                    session_id TEXT, cost_usd REAL, error TEXT, UNIQUE(task_id, number))""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT REFERENCES tasks(id),
                    at TEXT NOT NULL, event TEXT NOT NULL, data_json TEXT NOT NULL)""")
            if version < 2:
                self.db.execute("ALTER TABLE tasks ADD COLUMN gates_hash TEXT")
                self.db.execute("ALTER TABLE attempts ADD COLUMN writer_uncertain INTEGER NOT NULL DEFAULT 0")
                # v1 terminal states did not prove group exit. An interrupted v1 Claude
                # launch could also execute before registration and leave no recorded PID.
                self.db.execute("""UPDATE attempts SET writer_uncertain=1
                    WHERE pid IS NOT NULL OR (status IN ('running','interrupted') AND
                    task_id IN (SELECT id FROM tasks WHERE mode='claude'))""")
            # Before v3, a verifier could already be executing without registration.
            # A recorded Claude PID cannot prove that verifier exited. Retain that
            # PID for diagnostics, but permanently fence this unknown legacy group.
            self.db.execute("""UPDATE attempts SET writer_uncertain=2
                WHERE status IN ('running','interrupted') AND
                task_id IN (SELECT id FROM tasks WHERE kind='development')""")
            self.db.execute("PRAGMA user_version=3")

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None

    @contextlib.contextmanager
    def lock(self):
        if self._locked:
            raise RuntimeError("Controller lock is not reentrant")
        handle = (self.workspace / "controller.lock").open("a+b")
        acquired = False
        try:
            if os.name == "posix":
                import fcntl
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise WorkspaceBusy("Another controller is using this workspace") from exc
            else:
                import msvcrt
                if handle.tell() == 0:
                    handle.write(b" ")
                    handle.flush()
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise WorkspaceBusy("Another controller is using this workspace") from exc
            acquired = self._locked = True
            handle.seek(0)
            handle.write(str(os.getpid()).encode())
            handle.truncate()
            handle.flush()
            yield self
        finally:
            self._locked = False
            if acquired:
                if os.name == "posix":
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_UN)
                else:
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            handle.close()

    def _require_lock(self):
        if not self._locked:
            raise RuntimeError("A controller lock is required for mutations")

    def _event(self, task_id, event, data):
        self.db.execute("INSERT INTO events(task_id,at,event,data_json) VALUES(?,?,?,?)",
                        (task_id, utc_now(), event, canonical_json(data)))

    def event(self, task_id, event, data):
        self._require_lock()
        with self.db:
            self._event(task_id, event, data)

    def _task_dict(self, row):
        if row is None:
            raise ValueError("Task not found")
        result = dict(row)
        result["input"] = json.loads(result.pop("input_json"))
        result["policy"] = json.loads(result.pop("policy_json"))
        result["artifact_valid"] = False
        if result["status"] == "accepted":
            try:
                self._verified_output(row)
                result["artifact_valid"] = True
            except (ValueError, OSError):
                pass
        return result

    def _verified_output(self, row):
        if not row or row["status"] != "accepted" or not row["output_path"] or not row["gates_hash"]:
            raise ValueError("No current accepted artifact")
        output_path = self.workspace / row["output_path"]
        try:
            proof = read_bounded(within(self.workspace, output_path.with_name("gates.json")))
            if hashlib.sha256(proof).hexdigest() != row["gates_hash"]:
                raise ValueError("Accepted gate receipt changed")
            data = read_bounded(within(self.workspace, output_path))
        except OSError as exc:
            raise ValueError("Accepted artifact or gate receipt is unavailable") from exc
        if hashlib.sha256(data).hexdigest() != row["output_hash"]:
            raise ValueError("Accepted output changed")
        return data

    def task(self, task_id):
        return self._task_dict(self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())

    def find_task(self, kind, inputs, policy, mode):
        row = self.db.execute("SELECT * FROM tasks WHERE kind=? AND mode=? AND input_hash=? AND policy_hash=?",
                              (kind, mode, digest(inputs), digest(policy))).fetchone()
        return self._task_dict(row)

    def tasks(self, workflow_id=None):
        statement = "SELECT * FROM tasks"
        params = ()
        if workflow_id is not None:
            statement += " WHERE json_extract(input_json, '$.workflow_id')=?"
            params = (workflow_id,)
        order = "rowid" if workflow_id is not None else "created_at,id"
        return [self._task_dict(row) for row in self.db.execute(statement + f" ORDER BY {order}", params)]

    def attempts(self, task_id):
        return [dict(r) for r in self.db.execute("SELECT * FROM attempts WHERE task_id=? ORDER BY number", (task_id,))]

    def events(self, task_id=None):
        sql = "SELECT * FROM events" + (" WHERE task_id=?" if task_id else "") + " ORDER BY seq"
        rows = self.db.execute(sql, (task_id,) if task_id else ())
        return [{**dict(r), "data": json.loads(r["data_json"])} for r in rows]

    def latest_research_preflight(self):
        row = self.db.execute("SELECT * FROM events WHERE event IN (?,?) ORDER BY seq DESC LIMIT 1",
                              ("research_preflight_checked", "research_preflight_failed")).fetchone()
        return {**dict(row), "data": json.loads(row["data_json"])} if row else None

    def ensure_task(self, kind, inputs, policy, mode):
        self._require_lock()
        validate_policy(kind, policy)
        if mode not in {"demo", "claude", "verification"}:
            raise ValueError("Unknown execution mode")
        input_hash, policy_hash = digest(inputs), digest(policy)
        now = utc_now()
        with self.db:
            row = self.db.execute("SELECT * FROM tasks WHERE kind=? AND mode=? AND input_hash=? AND policy_hash=?",
                                  (kind, mode, input_hash, policy_hash)).fetchone()
            if row is None:
                task_id = uuid.uuid4().hex
                self.db.execute("""INSERT INTO tasks(id,kind,mode,input_json,input_hash,policy_json,policy_hash,
                    status,max_attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'queued',?,?,?)""",
                    (task_id, kind, mode, canonical_json(inputs), input_hash, canonical_json(policy), policy_hash,
                     policy["max_attempts"], now, now))
                self._event(task_id, "task_created", {"kind": kind, "mode": mode})
            else:
                task_id = row["id"]
                current = self._task_dict(row)
                if current["status"] == "accepted" and not current["artifact_valid"]:
                    status = "queued" if current["attempt_count"] < current["max_attempts"] else "blocked"
                    self.db.execute("UPDATE tasks SET status=?,output_path=NULL,output_hash=NULL,gates_hash=NULL,last_error=?,updated_at=? WHERE id=?",
                                    (status, "Accepted artifact is missing or changed", now, task_id))
                    self._event(task_id, "artifact_invalidated", {})
        return self.task(task_id)

    def claim(self, task_id):
        self._require_lock()
        with self.db:
            task = self.task(task_id)
            if task["status"] != "queued" or task["attempt_count"] >= task["max_attempts"]:
                raise ValueError(f"Task cannot start from {task['status']}")
            self._require_idle_workspace()
            number = task["attempt_count"] + 1
            attempt_id = uuid.uuid4().hex
            log_dir = f"attempts/{task_id}/{number:02d}-{attempt_id}"
            (self.workspace / log_dir).mkdir(parents=True)
            now = utc_now()
            self.db.execute("INSERT INTO attempts(id,task_id,number,status,started_at,heartbeat_at,log_dir) VALUES(?,?,?,'running',?,?,?)",
                            (attempt_id, task_id, number, now, now, log_dir))
            self.db.execute("UPDATE tasks SET status='running',attempt_count=?,updated_at=? WHERE id=?", (number, now, task_id))
            self._event(task_id, "attempt_started", {"attempt_id": attempt_id, "number": number})
        return self.attempts(task_id)[-1]

    def _require_idle_workspace(self):
        if self.db.execute("SELECT 1 FROM tasks WHERE status='running' LIMIT 1").fetchone():
            raise WorkspaceBusy("Another attempt is running in this workspace")
        for row in self.db.execute("SELECT id,pid,writer_uncertain FROM attempts WHERE writer_uncertain!=0").fetchall():
            if row["writer_uncertain"] == 2 or not group_is_gone(row["pid"]):
                raise WorkspaceBusy(f"Cannot confirm exit of the previous writer for attempt {row['id']}")
            self.db.execute("UPDATE attempts SET writer_uncertain=0 WHERE id=?", (row["id"],))

    def requeue(self, task_id):
        """User-requested resume preserves receipts, attempt numbers and the pinned budget."""
        self._require_lock()
        with self.db:
            task = self.task(task_id)
            if task["status"] != "blocked" or task["attempt_count"] >= task["max_attempts"]:
                raise ValueError("Only a blocked task with remaining attempts can resume")
            self._require_idle_workspace()
            self.db.execute("UPDATE tasks SET status='queued',updated_at=? WHERE id=?", (utc_now(), task_id))
            self._event(task_id, "task_requeued", {"attempt_count": task["attempt_count"]})
        return self.task(task_id)

    def _active(self, task_id, attempt_id):
        task = self.task(task_id)
        attempt = self.db.execute("SELECT * FROM attempts WHERE id=? AND task_id=?", (attempt_id, task_id)).fetchone()
        if not attempt or attempt["status"] != "running" or task["status"] != "running" or attempt["number"] != task["attempt_count"]:
            raise ValueError("Stale attempt cannot update this task")
        return task, dict(attempt)

    def record_process(self, task_id, attempt_id, pid):
        self._require_lock()
        if type(pid) is not int or pid < 2:
            raise ValueError("Registration requires a valid process group ID")
        with self.db:
            _, attempt = self._active(task_id, attempt_id)
            previous = attempt["pid"]
            if attempt["writer_uncertain"] or (previous is not None and not group_is_gone(previous)):
                raise WorkspaceBusy("Cannot confirm exit of previous writer group before registration")
            if previous is not None:
                self._event(task_id, "process_exit_confirmed", {"attempt_id": attempt_id, "pid": previous})
            self.db.execute("UPDATE attempts SET pid=?,heartbeat_at=? WHERE id=?", (pid, utc_now(), attempt_id))
            self._event(task_id, "process_registered", {"attempt_id": attempt_id, "pid": pid})

    def heartbeat(self, task_id, attempt_id):
        self._require_lock()
        self._active(task_id, attempt_id)
        with self.db:
            self.db.execute("UPDATE attempts SET heartbeat_at=? WHERE id=?", (utc_now(), attempt_id))

    def record_runtime(self, task_id, attempt_id, session_id=None, cost_usd=None):
        self._require_lock()
        self._active(task_id, attempt_id)
        with self.db:
            self.db.execute("UPDATE attempts SET session_id=?,cost_usd=? WHERE id=?", (session_id, cost_usd, attempt_id))

    def fail(self, task_id, attempt_id, error, retryable=False):
        self._require_lock()
        task, attempt = self._active(task_id, attempt_id)
        uncertain = attempt["pid"] is not None and not group_is_gone(attempt["pid"])
        if uncertain:
            error = f"{error}; cannot confirm exit of the previous writer group"
        can_retry = retryable and not uncertain and task["attempt_count"] < task["max_attempts"]
        status = "queued" if can_retry else "blocked"
        with self.db:
            now = utc_now()
            self.db.execute("UPDATE attempts SET status='failed',finished_at=?,error=?,writer_uncertain=? WHERE id=?",
                            (now, str(error), int(uncertain), attempt_id))
            self.db.execute("UPDATE tasks SET status=?,last_error=?,updated_at=? WHERE id=?", (status, str(error), now, task_id))
            self._event(task_id, "attempt_failed", {"attempt_id": attempt_id, "error": str(error), "retryable": retryable})
        return self.task(task_id)

    def complete(self, task_id, attempt_id, output, gates):
        self._require_lock()
        task, attempt = self._active(task_id, attempt_id)
        if attempt["pid"] is not None and not group_is_gone(attempt["pid"]):
            return self.fail(task_id, attempt_id, "Writer group still active or unobservable")
        try:
            gates = list(gates)
        except TypeError:
            return self.fail(task_id, attempt_id, "Untrusted gate shape")
        passed, errors = evaluate_gates(task["policy"], gates)
        if any(not isinstance(gate, GateResult) for gate in gates):
            return self.fail(task_id, attempt_id, "; ".join(errors))
        directory = within(self.workspace, self.workspace / attempt["log_dir"])
        path = directory / "output.json"
        try:
            gates_hash = write_json(directory / "gates.json", [asdict(g) for g in gates], max_bytes=MAX_JSON_BYTES)
            if not passed:
                return self.fail(task_id, attempt_id, "; ".join(errors), retryable=True)
            output_hash = write_json(path, output, max_bytes=MAX_JSON_BYTES)
        except (ValueError, TypeError, RecursionError) as exc:
            return self.fail(task_id, attempt_id, f"Invalid acceptance artifact: {exc}")
        relative = path.relative_to(self.workspace).as_posix()
        with self.db:
            self._active(task_id, attempt_id)
            now = utc_now()
            self.db.execute("UPDATE attempts SET status='accepted',finished_at=? WHERE id=?", (now, attempt_id))
            self.db.execute("UPDATE tasks SET status='accepted',output_path=?,output_hash=?,gates_hash=?,last_error=NULL,updated_at=? WHERE id=?",
                            (relative, output_hash, gates_hash, now, task_id))
            self._event(task_id, "task_accepted", {"attempt_id": attempt_id, "output_hash": output_hash, "gates_hash": gates_hash})
        return self.task(task_id)

    def output(self, task_id):
        row = self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return parse_json(self._verified_output(row))

    def recover(self):
        self._require_lock()
        recovered = []
        for task in self.tasks():
            if task["status"] != "running":
                continue
            attempt = self.attempts(task["id"])[-1]
            if attempt["writer_uncertain"] == 2:
                safe = False
            elif attempt["pid"] is None:
                # With the POSIX runtime launch interlock, no registration means no
                # worker could have begun. Legacy and unsupported launches stay fenced.
                safe = not attempt["writer_uncertain"] and (os.name == "posix" or task["mode"] != "claude")
            else:
                safe = group_is_gone(attempt["pid"])
            status = "queued" if safe and task["attempt_count"] < task["max_attempts"] else "blocked"
            uncertain = 0 if safe else max(1, attempt["writer_uncertain"])
            message = "Controller interrupted; prior process reconciled" if safe else "Previous writer group may still exist; inspect before resuming"
            with self.db:
                now = utc_now()
                self.db.execute("UPDATE attempts SET status='interrupted',finished_at=?,error=?,writer_uncertain=? WHERE id=?",
                                (now, message, uncertain, attempt["id"]))
                self.db.execute("UPDATE tasks SET status=?,last_error=?,updated_at=? WHERE id=?", (status, message, now, task["id"]))
                self._event(task["id"], "attempt_recovered", {"attempt_id": attempt["id"], "status": status})
            recovered.append(self.task(task["id"]))
        return recovered
