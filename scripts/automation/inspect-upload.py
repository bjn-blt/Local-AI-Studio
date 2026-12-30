"""Decode validation uses the existing image runtime, never the queue's Python."""
from pathlib import Path
import sys
from PIL import Image

path=Path(sys.argv[1])
with Image.open(path) as image:
    if image.width*image.height>40_000_000:raise ValueError('Image Exceeds 40 Megapixels')
    if image.format not in ('PNG','JPEG','WEBP'):raise ValueError('Unsupported Image Encoding')
    image.verify()
