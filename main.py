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
    except PermissionError:
        _fatal("HyperLoader can't write to its folder.\n\nMove the HyperLoader folder somewhere you can write to, "
               "like Documents.")
        sys.exit(1)
    except OSError as e:
        _fatal(f"HyperLoader couldn't start.\n\n{e}")
        sys.exit(1)
    sys.exit(run())
