from __future__ import annotations

import argparse
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from contextlib import contextmanager

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from .secure_store import load_yu28_api_key, save_yu28_api_key
from .yu28 import YU28Client, YU28Draw, YU28Error


class _Signals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(object)


class _Task(QRunnable):
    def __init__(self, function: Callable[[], object]):
        super().__init__()
        self.function = function
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result = self.function()
        except Exception as exc:
            try:
                self.signals.failed.emit(str(exc))
            except RuntimeError:
                # The application may close while the network request finishes.
                return
            return
        try:
            self.signals.finished.emit(result)
        except RuntimeError:
            return


@contextmanager
def _yu28_writer_lock(database_path: Path):
    """Ensure GUI and headless YU28 writers never overlap."""
    lock_path = Path(database_path).with_name("yu28_producer.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    locked = False
    try:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        locked = True
    except OSError as exc:
        handle.close()
        raise RuntimeError("YU28 database writer is already running") from exc
    try:
        yield handle
    finally:
        try:
            if locked:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


class YU28Controller(QObject):
    status_changed = Signal(str, str)
    latest_changed = Signal(object)
    new_draw = Signal(object)
    sync_completed = Signal(object)

    def __init__(self, database, parent=None, poll_seconds: int = 30):
        super().__init__(parent)
        self.database = database
        # Network catch-up must start even while analytics fills the shared
        # Qt pool during a cold launch.
        self.thread_pool = QThreadPool(self)
        self.thread_pool.setMaxThreadCount(1)
        self.timer = QTimer(self)
        self.timer.setInterval(max(10, int(poll_seconds)) * 1000)
        self.timer.timeout.connect(self.refresh)
        self.busy = False
        self.last_status = "未配置"
        self.last_state = "muted"
        self.latest = self.database.latest_yu28_draw()
        self._stopping = threading.Event()

    def has_api_key(self) -> bool:
        try:
            return bool(load_yu28_api_key())
        except Exception:
            return False

    def save_api_key(self, value: str) -> None:
        save_yu28_api_key(value)

    def start(self) -> None:
        self._stopping.clear()
        if self.latest:
            self.latest_changed.emit(self.latest)
        if not self.has_api_key():
            self._set_status("YU28 未配置", "muted")
            return
        self.timer.start()
        self.refresh()

    def stop(self) -> None:
        self._stopping.set()
        self.timer.stop()

    def test_connection(self) -> bool:
        if not self.has_api_key():
            self._set_status("YU28 未配置 API Key", "error")
            return False
        if not self.timer.isActive():
            self.timer.start()
        return self.refresh()

    def refresh(self) -> bool:
        if self.busy:
            return False
        try:
            api_key = load_yu28_api_key()
        except Exception as exc:
            self._set_status(f"YU28 连接失败：{exc}", "error")
            return False
        if not api_key:
            self._set_status("YU28 未配置", "muted")
            return False
        self.busy = True
        self._set_status("正在连接 YU28……", "working")

        def fetch_and_store():
            # Reuse the producer's bounded, real-source gap recovery.  It
            # verifies existing rows before inserting and refuses unsafe gaps.
            client = YU28Client(api_key, timeout=15)
            with _yu28_writer_lock(self.database.path):
                latest = client.fetch_latest()
                draw_received_at = time.perf_counter()
                result = sync_latest_draws(
                    self.database, client, latest=latest,
                    progress=task.signals.progress.emit,
                    cancelled=self._stopping.is_set,
                )
                inserted = int(result.get("inserted", 0))
                updated = self.database.update_result_by_issue(
                    latest.nbr, latest.result
                )
                current = self.database.latest_yu28_draw() or latest.payload()
                draw_committed_at = time.perf_counter()
            return {
                "draw": current,
                "inserted": inserted,
                "updated": updated,
                "timing": {
                    "t1": draw_received_at,
                    "t2": draw_committed_at,
                },
            }

        task = _Task(fetch_and_store)
        task.signals.finished.connect(self._done)
        task.signals.failed.connect(self._failed)
        task.signals.progress.connect(self._progress)
        self.thread_pool.start(task)
        return True

    def _progress(self, result: dict) -> None:
        if self._stopping.is_set():
            return
        self._set_status(
            f"YU28 自动补数 {result['completed']}/{result['total']} 期", "working"
        )
        self.latest = self.database.latest_yu28_draw()
        self.latest_changed.emit(self.latest)

    def _done(self, result: dict) -> None:
        self.busy = False
        if self._stopping.is_set():
            return
        self.latest = result["draw"]
        self._set_status("YU28 已连接", "success")
        self.latest_changed.emit(self.latest)
        if result["inserted"] or result.get("updated"):
            self.new_draw.emit(
                {
                    **result["draw"],
                    "updated_predictions": result["updated"],
                    "_stage4_timing": dict(result.get("timing") or {}),
                }
            )
        self.sync_completed.emit(result)

    def _failed(self, message: str) -> None:
        self.busy = False
        if self._stopping.is_set():
            return
        # Keep polling after transient failures. Existing data is untouched.
        self._set_status(f"YU28 连接失败：{message}", "error")

    def _set_status(self, message: str, state: str) -> None:
        self.last_status = message
        self.last_state = state
        self.status_changed.emit(message, state)


def _write_service_status(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def sync_latest_draws(
    database, client: YU28Client, *, latest: YU28Draw | None = None,
    progress: Callable[[dict], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict:
    """Catch the official database up to the latest completed YU28 issue."""
    latest = latest or client.fetch_latest()
    latest_issue = int(latest.nbr)
    local = database.latest_yu28_draw()
    missing_issues: list[int] = []
    if local is None:
        missing_issues.append(latest_issue)
    else:
        local_issue = int(local["nbr"])
        issue_numbers = getattr(database, "yu28_issue_numbers", None)
        rows = [] if callable(issue_numbers) else database.list_yu28_draws(100000)
        known = sorted(n for n in issue_numbers() if n <= latest_issue) if callable(issue_numbers) else sorted(
            {
                int(row["nbr"])
                for row in rows
                if str(row.get("nbr") or "").isdigit()
                and int(row["nbr"]) <= latest_issue
            }
        )
        # Only scan internal gaps when the bounded query includes the current
        # local tail. Otherwise retain the previous tail-only behaviour.
        if known and local_issue in known:
            for left, right in zip(known, known[1:]):
                gap_size = right - left - 1
                if gap_size <= 0:
                    continue
                missing_issues.extend(range(left + 1, right))
        first_new_issue = local_issue + 1
        if first_new_issue <= latest_issue:
            missing_issues.extend(range(first_new_issue, latest_issue + 1))

    missing_issues = sorted(set(missing_issues), reverse=True)

    inserted = 0
    completed = 0
    cached = {latest_issue: latest}
    # The official recent endpoint supplies up to 100 draws in one request.
    # Old history still uses the documented per-issue endpoint, concurrently
    # with a bounded number of workers and short, resumable DB transactions.
    recent = getattr(client, "fetch_text_trend", None)
    if len(missing_issues) > 1 and callable(recent):
        try:
            for draw in recent(100)["data"]:
                # A newer latest can arrive between the two requests. Keep
                # the initial watermark fixed for this pass.
                if int(draw.nbr) <= latest_issue:
                    cached[int(draw.nbr)] = draw
        except YU28Error as exc:
            if exc.status in {401, 403, 429}:
                raise
            # A recent-feed outage must not block per-issue gap repair.
            pass

    def fetch(issue: int) -> YU28Draw | None:
        if cancelled is not None and cancelled():
            return None
        draw = cached.get(issue)
        if draw is None:
            for attempt in range(4):
                if cancelled is not None and cancelled():
                    return None
                try:
                    draw = client.fetch_draw_by_issue(issue)
                    break
                except YU28Error as exc:
                    # Retry transient TLS/network failures within this pass;
                    # authentication, unavailable history and invalid payloads
                    # remain visible errors, never fabricated results.
                    transient = exc.status == 429 or (exc.status is not None and exc.status >= 500)
                    transient = transient or isinstance(exc.__cause__, (OSError, TimeoutError))
                    if not transient or attempt == 3 or (cancelled is not None and cancelled()):
                        raise
                    time.sleep((2.0 if exc.status == 429 else 0.4) * (2 ** attempt))
        if str(draw.nbr) != str(issue):
            raise RuntimeError(f"YU28 returned issue {draw.nbr} for requested issue {issue}")
        return draw

    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="yu28-catch-up") as pool:
        # Newest chunks first make current charts usable immediately. All
        # internal gaps are still visited, including gaps below a new tail.
        for offset in range(0, len(missing_issues), 64):
            if cancelled is not None and cancelled():
                break
            chunk = missing_issues[offset:offset + 64]
            futures = {pool.submit(fetch, issue): issue for issue in chunk}
            draws = []
            failure = None
            for future in as_completed(futures):
                try:
                    fetched = future.result()
                    if fetched is not None:
                        draws.append(fetched)
                except Exception as exc:
                    failure = failure or exc
            # Preserve successful requests if another request failed; the next
            # poll discovers and retries only the remaining real gaps.
            draws.sort(key=lambda draw: int(draw.nbr))
            save_batch = getattr(database, "save_yu28_draw_batch", None)
            if callable(save_batch):
                inserted += save_batch([draw.payload() for draw in draws])
            else:
                for draw in draws:
                    existing = database.find_yu28_draw(draw.nbr)
                    if existing is not None and any(
                        str(existing[key]) != str(draw.payload()[key])
                        for key in ("nbr", "time", "number", "combination")
                    ):
                        raise RuntimeError(f"YU28 draw conflict at issue {draw.nbr}")
                    inserted += int(database.save_yu28_draw(draw.payload()))
                    database.update_result_by_issue(draw.nbr, draw.result)
            completed += len(draws)
            if progress is not None:
                progress({"latest_issue": str(latest_issue), "inserted": inserted,
                          "completed": completed, "total": len(missing_issues)})
            if failure is not None:
                raise failure

    # Even when no insert is required, verify the official latest payload so
    # an existing conflicting draw can never be silently accepted.
    if latest_issue not in missing_issues:
        existing = database.find_yu28_draw(latest.nbr)
        if existing is not None:
            payload = latest.payload()
            fields = ("nbr", "time", "number", "combination")
            if any(str(existing[field]) != str(payload[field]) for field in fields):
                raise RuntimeError(f"YU28 draw conflict at issue {latest_issue}")
    return {"latest_issue": str(latest_issue), "inserted": inserted}


def run_headless_producer(database_path: Path, poll_seconds: int = 10) -> None:
    from .database import Database

    database_path = Path(database_path).resolve()
    status_path = database_path.with_name("yu28_producer_status.json")
    database = Database(database_path)
    client = YU28Client(load_yu28_api_key(), timeout=15)
    with _yu28_writer_lock(database_path):
        try:
            while True:
                try:
                    result = sync_latest_draws(database, client)
                    _write_service_status(
                        status_path,
                        {
                            "status": "RUNNING",
                            "pid": os.getpid(),
                            "updated_at": datetime.now().astimezone().isoformat(),
                            "latest_issue": result["latest_issue"],
                            "last_inserted": result["inserted"],
                            "database": str(database_path),
                        },
                    )
                except Exception as exc:
                    _write_service_status(
                        status_path,
                        {
                            "status": "ERROR",
                            "pid": os.getpid(),
                            "updated_at": datetime.now().astimezone().isoformat(),
                            "error": f"{type(exc).__name__}: {exc}",
                            "database": str(database_path),
                        },
                    )
                time.sleep(max(5, int(poll_seconds)))
        finally:
            _write_service_status(
                status_path,
                {
                    "status": "STOPPED",
                    "pid": os.getpid(),
                    "updated_at": datetime.now().astimezone().isoformat(),
                    "database": str(database_path),
                },
            )


def main() -> int:
    from .database import Database
    from .integration.models import IntegrationPaths

    parser = argparse.ArgumentParser(prog="YU28Producer")
    parser.add_argument("command", choices=("run-once", "run-loop", "status"))
    parser.add_argument("--database", type=Path)
    parser.add_argument("--poll-seconds", type=int, default=10)
    args = parser.parse_args()
    database_path = (args.database or IntegrationPaths.from_environment().draw_db).resolve()
    status_path = database_path.with_name("yu28_producer_status.json")
    if args.command == "run-loop":
        run_headless_producer(database_path, args.poll_seconds)
    elif args.command == "status":
        print(status_path.read_text(encoding="utf-8") if status_path.exists() else "{}")
    else:
        result = sync_latest_draws(
            Database(database_path), YU28Client(load_yu28_api_key(), timeout=15)
        )
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
