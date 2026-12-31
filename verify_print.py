"""Read back the actual packets captured by test.js. Requires zxing-cpp."""

import csv
import json
import lzma
import os
from pathlib import Path

import zxingcpp
from PIL import Image, ImageOps

folder = Path(os.environ["RASTER_DIR"])
with open(os.environ["TEST_CSV"], encoding="utf-8-sig") as stream:
    labels = list(csv.DictReader(stream))


def check(model, index, size, data, mirrored=False):
    image = Image.frombytes("1", size, data).convert("L")
    if mirrored:
        image = ImageOps.mirror(image)
    decoded = zxingcpp.read_barcode(ImageOps.invert(image))
    assert decoded and decoded.text == labels[index]["barcode"], (model, index)
    print(model, index + 1, decoded.text)


for i in range(len(labels)):
    check("Brother", i, (720, 271), (folder / f"{i}.bin").read_bytes(), True)

for model in ("m110", "ble"):
    data = (folder / f"{model}.bin").read_bytes()
    for i in range(len(labels)):
        start = i * 9627 + 19
        check(model, i, (320, 240), data[start : start + 9600])

# SUPVAN transmits LZMA-compressed 4096-byte blocks, with LSB first
# and reversed horizontal order. Reverse bytes in each row to undo both.
pixels = bytearray()
for chunk in json.loads((folder / "supvan.json").read_text()):
    blocks = lzma.decompress(bytes(chunk))
    for offset in range(0, len(blocks), 4096):
        block = blocks[offset : offset + 4096]
        assert block[6] == 48
        for y in range(int.from_bytes(block[4:6], "little")):
            x = 14 + y * 48
            pixels.extend(block[x : x + 48][::-1])
assert len(pixels) == len(labels) * 11520
for i in range(len(labels)):
    check("SUPVAN", i, (384, 240), bytes(pixels[i * 11520 : (i + 1) * 11520]))
