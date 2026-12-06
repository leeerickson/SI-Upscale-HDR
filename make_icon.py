"""Render the SI badge to icon.ico (used by build.bat)."""
import sys, os
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPixmap, QPainter
from PySide6.QtCore import Qt, QRectF
from PIL import Image
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app
a = QApplication(sys.argv)
pm = QPixmap(256, 256); pm.fill(Qt.GlobalColor.transparent)
p = QPainter(pm); app.paint_logo(p, QRectF(0, 0, 256, 256)); p.end()
pm.save("icon_256.png")
Image.open("icon_256.png").save("icon.ico", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
os.remove("icon_256.png"); print("icon.ico written")
