"""Вступительный эффект канала - фиолетовый аниме-взрыв пламени с молниями.

Источник: эффект Тиграна (2026-11-18) - assets/intro_src.mov (2160x3840, 120 fps, ~1,1 с) на тёмно-сером
фоне с сеткой (фон не прозрачный). Используем его постоянно - перед каждым клипом.

Обработка:
  1) ключ по цветности: фон нейтрально-серый (цветность <= 5, яркость 26-56) → прозрачный;
     пламя цветное → непрозрачное; молнии и вспышки яркие → непрозрачные;
  2) 1080x1920, 60 fps; хвост без пламени обрезается.
Запуск: python -X utf8 make_intro_fx.py → assets/intro_fx.mov (RGBA, png). Превью (обычный mp4) -
Оформление/intro_fx_preview.mp4. make_clip.py накладывает эффект на начало клипа (длина не растёт).
"""
import subprocess
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
SRC, OUT = ROOT / "assets" / "intro_src.mov", ROOT / "assets" / "intro_fx.mov"
PREVIEW = ROOT.parent / "Оформление" / "intro_fx_preview.mp4"
W, H, FPS = 1080, 1920, 60
CH_LO, CH_HI = 8, 34            # цветность (max-min RGB): до LO - фон, после HI - пламя
LUM_LO, LUM_HI = 75, 120        # яркость нейтральных пикселей: молнии/вспышки


def main():
    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(SRC), "-vf", f"fps={FPS},scale={W}:{H}:flags=lanczos",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    frames, size = [], W * H * 3
    while len(buf := dec.stdout.read(size)) == size:
        f = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
        i = f.astype(np.int16)
        chroma = i.max(2) - i.min(2)
        lum = i.mean(2)
        alpha = np.maximum(np.clip((chroma - CH_LO) / (CH_HI - CH_LO), 0, 1),
                           np.clip((lum - LUM_LO) / (LUM_HI - LUM_LO), 0, 1))
        frames.append(np.dstack([f, (alpha * 255).astype(np.uint8)]))
    dec.wait()
    # обрезать пустой хвост (кадры, где почти ничего не осталось)
    last = max((k for k, fr in enumerate(frames) if (fr[..., 3] > 128).mean() > 0.002), default=len(frames) - 1)
    frames = frames[: last + 2]
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-c:v", "png", str(OUT)], stdin=subprocess.PIPE)
    for fr in frames:
        enc.stdin.write(fr.tobytes())
    enc.stdin.close()
    enc.wait()
    if PREVIEW.parent.exists():                           # на сервере GitHub папки Оформление нет - превью не нужно
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x0B0420:s={W}x{H}:r=30:d=2",
                        "-i", str(OUT), "-filter_complex", "[0][1]overlay=eof_action=pass,format=yuv420p", "-t", "2",
                        "-c:v", "libx264", "-crf", "16", "-movflags", "+faststart", str(PREVIEW)], check=True)
    print(f"ok: {OUT} - {len(frames)} кадров ({len(frames) / FPS:.2f} с); превью {PREVIEW}")


if __name__ == "__main__":
    main()
