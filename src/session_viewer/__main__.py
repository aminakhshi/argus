"""CLI entry point for the session viewer.

Usage::

    session-viewer path/to/session.h5 [--video path/to/video.mp4] [--sync path/to/sync.yaml]

Or::

    python -m session_viewer path/to/session.h5 --video path/to/video.mp4
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def _ensure_qt_plugins() -> None:
    """Set QT_PLUGIN_PATH if not already configured.

    On some environments (e.g. conda), PyQt6 cannot find the platform
    plugins (cocoa on macOS) unless the path is set explicitly.
    """
    if os.environ.get("QT_PLUGIN_PATH"):
        return
    try:
        from PyQt6.QtCore import QLibraryInfo
        plugins = QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)
        if plugins and Path(plugins).is_dir():
            os.environ["QT_PLUGIN_PATH"] = plugins
            return
    except Exception:
        pass
    # Fallback: look next to the PyQt6 package
    try:
        import PyQt6
        candidate = Path(PyQt6.__file__).parent / "Qt6" / "plugins"
        if candidate.is_dir():
            os.environ["QT_PLUGIN_PATH"] = str(candidate)
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Synchronized video + photometry trace viewer",
    )
    parser.add_argument(
        "session", type=Path, nargs="?", default=None,
        help="Optional ARGUS session_store .h5 to open at launch. Omit it and "
             "pick the animal/session from the in-app dropdown instead.",
    )
    parser.add_argument(
        "--video", type=Path, default=None,
        help="Path to video file (auto-resolved from the picker if omitted)",
    )
    parser.add_argument(
        "--sync", type=Path, default=None,
        help="Path to sync YAML file (video-photometry offset)",
    )
    parser.add_argument(
        "--root", type=Path, default=None,
        help="ARGUS data root for the session picker (default: ARGUS_DATA_ROOT / "
             "<repo>/data via argus.resolve_data_root)",
    )
    args = parser.parse_args()

    # Ensure Qt platform plugins are findable before creating QApplication
    _ensure_qt_plugins()

    from PyQt6.QtWidgets import QApplication
    from session_viewer.app import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Session Viewer")

    window = MainWindow(
        session_path=args.session,
        video_path=args.video,
        sync_path=args.sync,
        data_root=args.root,
    )
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
