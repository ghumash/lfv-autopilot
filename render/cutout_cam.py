"""Вырезать стримера из вебки (без фона) - видео с прозрачностью для окошка в клипе.

Запуск - Python из venv demucs (%LOCALAPPDATA%/claude-venvs/demucs: numpy, onnxruntime, pillow):
  python cutout_cam.py <src.mp4> <out.mov> --start S --end E --cam x,y,w,h --size 480x360 [--full a-b,c-d] [--radius 34]

Модель: Robust Video Matting (mobilenetv3, ONNX, %LOCALAPPDATA%/claude-tools/rvm/) - локально, CPU,
с памятью между кадрами (без мерцания). Вебка обрезается по центру под пропорции окна.
--full: отрезки (сек от начала клипа), где стример во весь кадр источника - берём весь кадр.
Выход: .mov (png, RGBA, 30 fps; png в 5-10 раз меньше qtrle).
"""
import argparse
import os
import subprocess
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageDraw

MODEL = Path(os.environ.get("LFV_RVM_MODEL") or Path(os.environ.get("LOCALAPPDATA", "")) / "claude-tools" / "rvm" / "rvm_mobilenetv3_fp32.onnx")
FPS, DEC_W, DEC_H = 30, 960, 540          # декодируем источник в 960x540 (быстро, хватает для окна)


def crop_to_aspect(x, y, w, h, aspect):
    """Центральная обрезка прямоугольника под пропорцию aspect (w/h)."""
    if w / h > aspect:
        nw = h * aspect
        return x + (w - nw) / 2, y, nw, h
    nh = w / aspect
    return x, y + (h - nh) / 3, w, nh          # по высоте - чуть выше центра (лицо)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--start", type=float, required=True)
    ap.add_argument("--end", type=float, required=True)
    ap.add_argument("--cam", required=True)
    ap.add_argument("--size", default="480x360")
    ap.add_argument("--full", default="")
    ap.add_argument("--radius", type=int, default=0)
    a = ap.parse_args()

    ow, oh = map(int, a.size.split("x"))
    cam = [v / 2 for v in map(float, a.cam.split(","))]                     # 1920 → 960
    rect_cam = crop_to_aspect(*cam, ow / oh)
    rect_full = crop_to_aspect(0, 0, DEC_W, DEC_H, ow / oh)
    full = [tuple(map(float, p.split("-"))) for p in a.full.split(",") if p]
    corner = Image.new("L", (ow, oh), 0)                                       # скруглённые углы окна
    ImageDraw.Draw(corner).rounded_rectangle((0, 0, ow - 1, oh - 1), a.radius, fill=255)
    corner = np.asarray(corner, np.float32)[None] / 255

    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", str(a.start), "-to", str(a.end), "-i", a.src,
                            "-vf", f"fps={FPS},scale={DEC_W}:{DEC_H}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           stdout=subprocess.PIPE)
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{ow}x{oh}",
                            "-r", str(FPS), "-i", "-", "-c:v", "png", a.out], stdin=subprocess.PIPE)

    sess = ort.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
    rec = [np.zeros([1, 1, 1, 1], np.float32)] * 4
    ratio = np.array([min(1.0, 512 / max(ow, oh))], np.float32)
    frame_bytes, i = DEC_W * DEC_H * 3, 0
    while True:
        buf = dec.stdout.read(frame_bytes)
        if len(buf) < frame_bytes:
            break
        t = i / FPS
        rx, ry, rw, rh = rect_full if any(s <= t < e for s, e in full) else rect_cam
        img = Image.frombuffer("RGB", (DEC_W, DEC_H), buf).crop((int(rx), int(ry), int(rx + rw), int(ry + rh)))
        img = img.resize((ow, oh), Image.LANCZOS)
        src = np.asarray(img, np.float32).transpose(2, 0, 1)[None] / 255
        fgr, pha, *rec = sess.run(None, {"src": src, "r1i": rec[0], "r2i": rec[1], "r3i": rec[2], "r4i": rec[3],
                                         "downsample_ratio": ratio})
        rgba = np.concatenate([fgr[0], pha[0] * corner], 0).transpose(1, 2, 0)
        enc.stdin.write((np.clip(rgba, 0, 1) * 255).astype(np.uint8).tobytes())
        i += 1
    enc.stdin.close()
    enc.wait()
    dec.wait()
    print(f"ok: {a.out} - {i} кадров, окно {ow}x{oh}")


if __name__ == "__main__":
    main()
