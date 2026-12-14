"""HyperLoader entry point."""
import sys


def _fatal(text: str) -> None:
    """Started with pythonw there's no console: without this box a failed start is just nothing happening."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "HyperLoader", 0x10)  # MB_ICONERROR
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    try:
        from hyperloader.app import run  # creates System/data etc. on import
        code = run()  # opens the log file, builds the window: can fail the same way
    except PermissionError:
        _fatal("HyperLoader can't write to its folder.\n\nMove the HyperLoader folder somewhere you can write to, "
               "like Documents.")
        sys.exit(1)
    except Exception as e:  # noqa: BLE001 - anything else that stops the start: say so instead of nothing
        _fatal(f"HyperLoader couldn't start.\n\n{type(e).__name__}: {e}")
        sys.exit(1)
    sys.exit(code)
