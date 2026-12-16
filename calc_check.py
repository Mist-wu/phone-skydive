"""Local color/geometry check. No OCR or local model."""

import base64
import io

from PIL import Image

from control import local


def inspect(b):
    img = Image.open(io.BytesIO(b)).convert("RGB")
    a = img.resize((180, 390))
    cells = []
    for y in range(390):
        xs = []
        for x in range(125, 180):
            red, green, blue = a.getpixel((x, y))
            if red > 170 and 70 < green < 208 and blue < 121 and red > 1.17 * green:
                xs.append(x)
        if len(xs) > 9:
            if not cells or cells[-1][-1][1] < y - 1:
                cells.append([])
            cells[-1].append((sum(xs) / len(xs), y))
    return img, [
        (
            round(sum(x for x, y in cell) / len(cell), 1),
            round(sum(y for x, y in cell) / len(cell), 1),
            len(cell),
        )
        for cell in cells
        if len(cell) > 13
    ]


def grab():
    b = base64.b64decode(local({"op": "frame"})["image"])
    return b, inspect(b)


if __name__ == "__main__":
    b, (im, cells) = grab()
    print(im.size, cells)
