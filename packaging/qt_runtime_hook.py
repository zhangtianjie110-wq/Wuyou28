"""Register bundled Qt directories before the application imports PySide6."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


if getattr(sys, "frozen", False):
    _base = os.path.dirname(sys.executable)
    _internal = os.path.join(_base, "_internal")
    _app_mode = os.environ.get("WUYOU28_APP_MODE", "RUNTIME").strip().upper()
    if _app_mode == "DEV":
        _runtime_root = Path(
            os.environ.get(
                "WUYOU28_DEV_HOME",
                Path(tempfile.gettempdir()) / "Wuyou28-DEV",
            )
        ).resolve()
    else:
        _runtime_root = (
            Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "无忧28"
        )
    _runtime_log = _runtime_root / "logs" / "runtime.log"
    try:
        from app.runtime_manifest import validate_runtime

        valid, detail = validate_runtime(Path(_base))
        if not valid:
            _runtime_log.parent.mkdir(parents=True, exist_ok=True)
            _runtime_log.write_text(
                f"RUNTIME_VERSION_MISMATCH {detail}\n",
                encoding="utf-8",
            )
            raise SystemExit(78)
        _runtime_log.parent.mkdir(parents=True, exist_ok=True)
        _runtime_log.write_text(f"RUNTIME_VERSION_MATCH {detail}\n", encoding="utf-8")
    except SystemExit:
        raise
    except Exception as _exc:
        try:
            _runtime_log.parent.mkdir(parents=True, exist_ok=True)
            _runtime_log.write_text(f"RUNTIME_VERSION_MISMATCH {_exc}\n", encoding="utf-8")
        except OSError:
            pass
        raise SystemExit(78)
    # Qt6Core from PySide6-Essentials uses the Windows ICU implementation.
    # Do not add a third-party ICU directory here; the build excludes the
    # incompatible Poppler ICU 78 DLLs that can otherwise shadow System32.
    for _directory in (
        os.path.join(_internal, "PySide6"),
        os.path.join(_internal, "shiboken6"),
        _internal,
        _base,
    ):
        if os.path.isdir(_directory):
            try:
                os.add_dll_directory(_directory)
            except (AttributeError, OSError):
                pass
            os.environ["PATH"] = _directory + os.pathsep + os.environ.get("PATH", "")
    _plugins = os.path.join(_internal, "PySide6", "plugins")
    _platforms = os.path.join(_plugins, "platforms")
    if os.path.isdir(_plugins):
        os.environ.setdefault("QT_PLUGIN_PATH", _plugins)
    if os.path.isdir(_platforms):
        os.environ.setdefault("QT_QPA_PLATFORM_PLUGIN_PATH", _platforms)
