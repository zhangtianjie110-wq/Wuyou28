"""Read-only directory size inventory; never follow reparse points."""
import heapq
import json
import os
from pathlib import Path
import shutil
import time

OUTPUT = Path(__file__).resolve().parents[1] / "disk_usage_20261101.json"
sizes = {}
large_files = []
skipped = []
errors = 0
files = 0
started = last_progress = time.monotonic()


def scan(path):
    global errors, files, last_progress
    total = 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    stat = entry.stat(follow_symlinks=False)
                    if getattr(stat, "st_file_attributes", 0) & 0x400:
                        skipped.append(entry.path)
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        total += scan(entry.path)
                    else:
                        files += 1
                        total += stat.st_size
                        item = (stat.st_size, entry.path)
                        if len(large_files) < 60:
                            heapq.heappush(large_files, item)
                        elif item > large_files[0]:
                            heapq.heapreplace(large_files, item)
                    if time.monotonic() - last_progress > 15:
                        print(json.dumps({"progress": entry.path, "files": files, "seconds": round(time.monotonic()-started)}, ensure_ascii=True), flush=True)
                        last_progress = time.monotonic()
                except OSError:
                    errors += 1
    except OSError:
        errors += 1
    sizes[path] = total
    return total


scan("C:\\")
usage = shutil.disk_usage("C:\\")
result = {"bytes_total": usage.total, "bytes_used": usage.used, "bytes_free": usage.free,
          "seconds": round(time.monotonic()-started, 2), "files": files, "access_errors": errors,
          "sizes": sizes, "largest_files": sorted(large_files, reverse=True), "skipped_reparse": skipped,
          "note": "Logical file bytes; hardlinks can be counted more than once. Junctions and inaccessible paths skipped. No deletion."}
OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({key: result[key] for key in ("bytes_used", "bytes_free", "seconds", "files", "access_errors")}), flush=True)
print("SAVED " + str(OUTPUT), flush=True)
