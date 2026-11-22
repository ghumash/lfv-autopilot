"""Глушение музыки (игровое радио, фоновые треки) в звуке клипа - против Content ID.

Запуск - Python из venv demucs (%LOCALAPPDATA%/claude-venvs/demucs):
  python mute_music.py <in.wav> <out.wav> [--report music.json] [--mode mute|keep_sfx]

Как работает: Demucs (htdemucs, локально, CPU) делит звук на голос / ударные / бас / прочее.
Музыка = секунды, где бас и ударные звучат вместе и долго (медиана за 3 с), а не короткий удар
или взрыв. В этих секундах оставляем только голос (стример + его реакция), остальное плавно убираем;
вне музыки звук остаётся как был (машины, выстрелы игры). Режим mute - убрать всё, кроме голоса,
на весь клип.
Ограничение: если в песне радио есть вокал, он попадает в «голос» и остаётся - такие клипы
отмечаются в отчёте как risky, их лучше не публиковать или сдвинуть границы.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

FRAME = 0.5                 # шаг анализа, с
MUSIC_DB = -38.0            # уровень баса и ударных, выше которого считаем «играет музыка»
HOLD = 6                    # кадров (3 с) медианного сглаживания
FADE = 0.25                 # плавность включения/выключения, с


def rms_db(x: np.ndarray, sr: int) -> np.ndarray:
    n = int(sr * FRAME)
    mono = x.mean(axis=1) if x.ndim > 1 else x
    frames = mono[: len(mono) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9)


def median_filter(v: np.ndarray, k: int) -> np.ndarray:
    pad = np.pad(v, (k // 2, k - 1 - k // 2), mode="edge")
    return np.array([np.median(pad[i:i + k]) for i in range(len(v))])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inp")
    ap.add_argument("out")
    ap.add_argument("--report")
    ap.add_argument("--mode", choices=["keep_sfx", "mute"], default="keep_sfx")
    a = ap.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, "-m", "demucs", "-n", "htdemucs", "-d", "cpu", "-o", tmp, a.inp],
                       check=True, capture_output=True)
        stem_dir = next(Path(tmp).glob("htdemucs/*"))
        stems = {s: sf.read(stem_dir / f"{s}.wav", always_2d=True) for s in ("vocals", "drums", "bass", "other")}
    sr = stems["vocals"][1]
    v, d, b, o = (stems[s][0] for s in ("vocals", "drums", "bass", "other"))

    db_bass, db_drums, db_vox = rms_db(b, sr), rms_db(d, sr), rms_db(v, sr)
    music = median_filter(((db_bass > MUSIC_DB) & (db_drums > MUSIC_DB)).astype(float), HOLD) > 0.5
    if a.mode == "mute":
        music[:] = True

    # маска по сэмплам с плавными краями
    n = int(sr * FRAME)
    gate = np.repeat(music.astype(float), n)
    gate = np.pad(gate, (0, max(0, len(v) - len(gate))), mode="edge")[: len(v)]
    k = max(1, int(sr * FADE))
    gate = np.convolve(gate, np.ones(k) / k, mode="same")
    rest = d + b + o
    clean = v + rest * (1 - gate)[:, None]
    peak = np.abs(clean).max()
    if peak > 0.99:
        clean *= 0.99 / peak
    sf.write(a.out, clean, sr)

    secs = [round(i * FRAME, 1) for i, m in enumerate(music) if m]
    # вокал радио: музыка есть, а «голос» ровный и громкий почти всё это время - похоже на песню
    sung = bool(music.any() and np.median(db_vox[music]) > -24 and
                np.std(db_vox[music]) < 4.5 and music.sum() * FRAME >= 4)
    report = {"music_seconds": round(music.sum() * FRAME, 1), "music_at": secs[:200],
              "risky_vocals": sung, "mode": a.mode}
    if a.report:
        Path(a.report).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ok: {a.out} - музыка {report['music_seconds']} с, вокал в песне: {'возможно' if sung else 'нет'}")


if __name__ == "__main__":
    main()
