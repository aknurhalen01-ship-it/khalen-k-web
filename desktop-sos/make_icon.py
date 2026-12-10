"""Build-time helper: writes icon.ico for the .exe (same red SOS circle as the tray alarm icon)."""
import sys
from PIL import Image, ImageDraw

img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.ellipse((8, 8, 248, 248), fill="#d92d20", outline="white", width=12)
d.text((60, 95), "SOS", fill="white", font_size=72)
img.save(sys.argv[1] if len(sys.argv) > 1 else "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
