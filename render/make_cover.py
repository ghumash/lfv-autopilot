"""Обложка шортса в едином стиле канала (см. Документы/Стиль_канала.md → «Обложки»).

make_cover(folder, t, text) → <folder>/cover.jpg 1080x1920:
  фон - кадр игры в момент t (как в клипе, 9:16) сочнее и с фиолетовой виньеткой;
  крупное лицо стримера без фона (кадр cam_cut.mov) - «стикер» с белым контуром и тенью;
  до 3 слов шрифтом Luckiest Guy (*слово* - розовым), белые с чёрной обводкой;
  розовая неоновая рамка (без названия канала - Тигран 2026-11-22), тёмный низ.
Нужны edit.mp4 и cam_cut.mov из make_clip.py (вызывается оттуда автоматически).
Отдельно: python -X utf8 make_cover.py <папка клипа> <t> "<текст>"
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent
FONT = ROOT / "fonts" / "LuckiestGuy-Regular.ttf"
W, H = 1080, 1920
# Сетка профиля Instagram и TikTok показывает обложку 3:4 по центру: видно только y 240-1680.
# Текст и лицо - внутри 300-1640 (скилл ig-reel: безопасная зона; Тигран 2026-11-22: текст срезался).
SAFE_TOP, SAFE_BOTTOM = 300, 1640
SAFE_X0, SAFE_X1 = 110, 970                       # телефоны срезают ~97 px по бокам
PINK, NIGHT = (255, 79, 184), (11, 4, 32)


def grab(path: Path, t: float, rgba: bool = False) -> Image.Image:
    fmt = "rgba" if rgba else "rgb24"
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                            "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip().split(",")
    w, h = int(probe[0]), int(probe[1])
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", fmt, "-"], capture_output=True).stdout
    return Image.frombuffer("RGBA" if rgba else "RGB", (w, h), raw[: w * h * (4 if rgba else 3)])


def text_layer(text: str) -> Image.Image:
    """До трёх слов, по 1-2 в строке, максимально крупно; *слово* (можно несколько слов) - розовым."""
    tokens, pink = [], False
    for word in text.split():
        if word.startswith("*"):
            pink = True
        tokens.append((word.replace("*", ""), pink))
        if "*" in word[1:]:                         # «*LEAKED*?» - выделение кончается и перед знаком
            pink = False
    lines = [tokens[:2], tokens[2:]] if len(tokens) > 2 else [tokens]
    big = ImageFont.truetype(str(FONT), 170)
    if any(big.getlength(" ".join(w for w, _ in ln)) > 800 for ln in lines if ln):
        lines = [[tk] for tk in tokens]                     # длинные слова - по одному на строку: крупно и в сетке читается
    layer = Image.new("RGBA", (W, 820), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    y = 20
    for ln in (x for x in lines if x):
        plain = " ".join(t for t, _ in ln)
        size = 230
        while ImageFont.truetype(str(FONT), size).getlength(plain) > 800 and size > 90:
            size -= 6
        font = ImageFont.truetype(str(FONT), size)
        x = (W - font.getlength(plain)) / 2
        for i, (word, pk) in enumerate(ln):
            chunk = word + (" " if i + 1 < len(ln) else "")
            d.text((x + 8, y + 12), word, font=font, fill=(0, 0, 0, 150))                     # тень
            d.text((x, y), word, font=font, fill=PINK if pk else (255, 255, 255), stroke_width=12, stroke_fill=(0, 0, 0))
            x += font.getlength(chunk)
        y += int(size * 1.02)
    return layer


def sharpen_face(person: Image.Image) -> Image.Image:
    """Лицо из вебки маленькое: ИИ-апскейл x4 (Real-ESRGAN, локально), если установлен."""
    exe = Path(os.environ.get("LOCALAPPDATA", "")) / "claude-tools" / "realesrgan" / "realesrgan-ncnn-vulkan.exe"
    if not exe.exists():
        return person
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in.png", Path(tmp) / "out.png"
        person.convert("RGB").save(src)
        r = subprocess.run([str(exe), "-i", str(src), "-o", str(dst), "-n", "realesrgan-x4plus", "-s", "4"],
                           capture_output=True)
        if r.returncode or not dst.exists():
            return person
        up = Image.open(dst).convert("RGB")
    alpha = person.getchannel("A").resize(up.size, Image.LANCZOS)
    up.putalpha(alpha)
    return up


def make_cover(folder, t: float, text: str, cam_box=(40, 230), game_center_x=960, face="center", face_scale=1.0) -> Path:
    """face: center | left | right, face_scale < 1 - стример меньше, чтобы ключевой момент на фоне был виден (правило обложки п.1)."""
    d = Path(folder)
    # фон: кусок 9:16 из кадра игры, как в клипе
    frame = grab(d / "edit.mp4", t)
    gw = round(frame.height * W / H)
    gx = min(max(game_center_x * frame.width // 1920 - gw // 2, 0), frame.width - gw)
    bg = frame.crop((gx, 0, gx + gw, frame.height)).resize((W, H), Image.LANCZOS)
    bg = ImageEnhance.Contrast(ImageEnhance.Color(bg).enhance(1.35)).enhance(1.12)
    yy, xx = np.mgrid[0:H, 0:W]
    vig = np.clip(((xx - W / 2) / (W * 0.75)) ** 2 + ((yy - H * 0.45) / (H * 0.65)) ** 2, 0, 1)
    arr = np.asarray(bg, np.float32)
    tint = np.array([60, 10, 90], np.float32)
    arr = arr * (1 - 0.75 * vig[..., None]) + tint * 0.75 * vig[..., None]
    # подложка под текст сверху и тёмный низ (скилл ui-ux-pro-max: контраст текста, чистый край серии)
    top = np.clip(1 - (yy - SAFE_TOP) / 650, 0, 1) ** 1.5 * 0.55
    bottom = np.clip((yy - (SAFE_BOTTOM - 260)) / 540, 0, 1) ** 1.2 * 0.92
    shade = np.maximum(top, bottom)[..., None]
    arr = arr * (1 - shade) + np.array([22, 12, 36], np.float32) * shade
    cover = Image.fromarray(arr.clip(0, 255).astype(np.uint8)).convert("RGBA")

    # стример-«стикер»: из вырезки без фона, по рамке силуэта, крупно внизу
    cam = grab(d / "cam_cut.mov", t, rgba=True)
    a = np.asarray(cam)[..., 3]
    ys, xs = np.nonzero(a > 40)
    if len(xs):
        person = sharpen_face(cam.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)))
        k = min(800 / person.width, 840 / person.height) * face_scale  # в безопасной зоне 110-970 px
        person = person.resize((int(person.width * k), int(person.height * k)), Image.LANCZOS)
        alpha = person.getchannel("A")
        outline = alpha.filter(ImageFilter.MaxFilter(23))
        sticker = Image.new("RGBA", (person.width + 40, person.height + 40), (0, 0, 0, 0))
        white = Image.new("RGBA", person.size, (255, 255, 255, 255))
        sticker.paste(white, (20, 20), outline)
        sticker.alpha_composite(person, (20, 20))
        shadow = Image.new("RGBA", sticker.size, (0, 0, 0, 0))
        shadow.paste(Image.new("RGBA", sticker.size, (*NIGHT, 200)), (0, 0), sticker.getchannel("A"))
        px = {"left": SAFE_X0 - 20, "right": SAFE_X1 + 20 - sticker.width}.get(face, (W - sticker.width) // 2)
        py = SAFE_BOTTOM - sticker.height                             # низ стикера внутри сетки 3:4
        cover.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(28)), (px + 10, py + 24))
        cover.alpha_composite(sticker, (px, py))

    # текст - верхняя треть, но ниже края сетки 3:4 (Instagram/TikTok режут всё выше 240 px)
    cover.alpha_composite(text_layer(text), (0, SAFE_TOP))

    # неоновая рамка. YouTube в сетке канала срезает края сверху и снизу - для него рамка отступает (cover_yt.jpg)
    base = cover
    for name, inset_y in (("cover.jpg", 26), ("cover_yt.jpg", 110)):
        c2 = base.copy()
        frame_l = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(frame_l).rounded_rectangle((26, inset_y, W - 27, H - inset_y - 1), 54, outline=(*PINK, 255), width=10)
        glow = frame_l.filter(ImageFilter.GaussianBlur(18))
        c2.alpha_composite(glow)
        c2.alpha_composite(glow)
        c2.alpha_composite(frame_l)
        c2.convert("RGB").save(d / name, quality=92)
    return d / "cover.jpg"


if __name__ == "__main__":
    print(make_cover(sys.argv[1], float(sys.argv[2]), sys.argv[3]))
