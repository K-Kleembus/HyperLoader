"""Renders the app logo to hyperloader/assets/icon.ico (used for the .exe files) and icon.png (256 px, used by
the setup window and wherever a plain image of the logo is needed)."""
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

app = QGuiApplication([])
from hyperloader.core.icons import app_icon_pixmap  # noqa: E402

pm = app_icon_pixmap(256)
buf = QBuffer()
buf.open(QIODevice.WriteOnly)
pm.save(buf, "PNG")
img = Image.open(io.BytesIO(bytes(buf.data())))
out = ROOT / "hyperloader" / "assets" / "icon.ico"
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon:", out)
png = ROOT / "hyperloader" / "assets" / "icon.png"
pm.save(str(png), "PNG")
print("icon:", png)
