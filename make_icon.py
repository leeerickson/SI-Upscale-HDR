"""Build icon.ico (used by build.bat) from the SI emblem art in icons/.

16-48 px use the simple taskbar art (no streaks or tilt), larger sizes the full emblem."""
import os
from PIL import Image

here = os.path.dirname(os.path.abspath(__file__))
sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
ims = [Image.open(os.path.join(here, "icons", f"emblem-{s}.png")).convert("RGBA") for s in sizes]
ims[-1].save(os.path.join(here, "icon.ico"), format="ICO", sizes=[(s, s) for s in sizes], append_images=ims[:-1])
print("icon.ico written")
