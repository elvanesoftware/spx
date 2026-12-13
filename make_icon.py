"""Draws the SPX icon (spx.ico) and header logo (spx_logo.png)."""
from PIL import Image, ImageDraw, ImageFont

S = 1024


def tile():
    # diagonal violet -> cyan gradient
    grad = Image.new("RGBA", (S, S))
    px = grad.load()
    a, b = (124, 58, 237), (6, 182, 212)
    for y in range(S):
        for x in range(0, S, 4):
            t = (x + y) / (2 * S)
            c = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
            for dx in range(4):
                px[x + dx, y] = c
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([24, 24, S - 24, S - 24], radius=230, fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(grad, (0, 0), mask)
    return out


def draw(text, size_px, y_shift=0):
    img = tile()
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(r"C:\Windows\Fonts\seguibl.ttf", size_px)
    box = d.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    x, y = (S - w) / 2 - box[0], (S - h) / 2 - box[1] + y_shift
    d.text((x, y), text, font=font, fill=(255, 255, 255, 255))
    return img


full = draw("SPX", 380)       # full logo: only inside the app window
s_only = draw("S", 700)       # app icon: exe, shortcuts, taskbar, title bar
sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]


def write_ico(path, images):
    """Classic Windows ICO: 32-bit BMP frames (PNG for 256 px), readable by every Windows version."""
    import io
    import struct
    blobs = []
    for im in images:
        w, h = im.size
        if w >= 256:
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            blobs.append(buf.getvalue())
            continue
        header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, 0, 0, 0, 0, 0)
        b, g, r, a = im.split()[2], im.split()[1], im.split()[0], im.split()[3]
        bgra = Image.merge("RGBA", (b, g, r, a)).transpose(Image.FLIP_TOP_BOTTOM).tobytes()
        mask = b"\x00" * (((w + 31) // 32) * 4 * h)
        blobs.append(header + bgra + mask)
    out = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    for im, blob in zip(images, blobs):
        w = im.size[0]
        out += struct.pack("<BBBBHHII", w % 256, w % 256, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    with open(path, "wb") as f:
        f.write(out + b"".join(blobs))


write_ico("spx.ico", [s_only.resize((s, s), Image.LANCZOS) for s in sizes])
full.resize((64, 64), Image.LANCZOS).save("spx_logo.png")
preview = Image.new("RGBA", (340, 160), (30, 30, 30, 255))
preview.paste(s_only.resize((160, 160), Image.LANCZOS), (0, 0))
preview.paste(full.resize((160, 160), Image.LANCZOS), (180, 0))
preview.save("spx_preview.png")
