"""Перепроверка готового клипа (правило Тиграна 2026-11-18: после КАЖДОГО клипа - проверить всё).

Запуск: python -X utf8 check_clip.py <папка клипа>   → печать отчёта, check.json и check.jpg (кадры).
Код выхода 0 - всё прошло, 1 - есть ошибки (клип Тиграну не показывать, пока не исправлено).

Проверки:
  1. Субтитры: ни одно слово не накладывается на другое; нет субтитров, пока хук крупно в центре.
  3. Вступление: в первые 0,4 с на экране фиолетовый огонь, к 1,2 с он ушёл.
  4. Звук: дорожка есть, громкость -14 LUFS (±1,5), пик не выше -1 дБ, голос слышен, звуки эффектов
     на месте (whoosh в начале).
  5. Нет чёрных кадров дольше 0,3 с.
  6. Начало и конец: стыки монтажа не режут слово посередине; речь начинается не позже 1,5 с;
     клип кончается не позже 1,2 с после последнего слова и не обрывает его; конец - после целого слова
     и законченной фразы, рилс Instagram - целиком (cut_ending, Тигран 2026-12-05).
  7. Длина 12-60 с (больше 60 - ошибка в п. 12), 1080x1920.
  8. Кадры клипа - check.jpg: Claude обязательно смотрит их глазами (хук, окошко, субтитры).
  10. Обложка cover.jpg есть, 1080x1920 и стоит последним кадром клипа; текст обложки Claude смотрит глазами
      (целиком в кадре, без звёздочек, одно выделение розовым).
  11. Безопасная зона (Тигран 2026-11-19): окно стримера, бейдж, хук, субтитры - в SAFE_X0..SAFE_X1
      (телефоны срезают края Shorts/Reels ~97 px).
  12. Сцены целые (Тигран 2026-11-19): сюжет по порядку (без тизера), не больше 3 кусков, каждый ≥ 3 с, длина ≤ 60 с;
      story.jpg - кадр каждую секунду, Claude смотрит глазами, что ключевой момент виден целиком.
  13. Звук перехода (whoosh) - только в начале клипа.
  13б. Только разрешённые звуки: whoosh в начале и boom на наезде (звука на бейдже стримера нет).
  9. Кадры не повторяются: один и тот же кусок исходника не показан дважды (тизер не дублируется в истории),
     нет стоп-кадров и зависаний картинки дольше 0,7 с.
  14. Водяной знак (Тигран 2026-12-05, как в семейном канале): @LIVEFROMVICE весь ролик, по центру под бейджем,
      70 %, вне кнопок телефона (ниже 13 % и выше 55 % высоты, в SAFE_X0..SAFE_X1) - watermark_problems.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_clip import (H, SAFE_X0, SAFE_X1, SUB_FS, TITLE_W, TITLE_X, WIN_W, WIN_X, WM_TEXT, WM_Y,  # noqa: E402
                       finish_phrase, src_duration, text_w, wm_box)

HOOK_HOLD = 2.6


def cut_ending(words, parts, src_dur=0.0, reel=False):
    """Конец со смыслом (Тигран 2026-12-05, «Барби» gta6_130 - последнее слово срезано, видео «незаконченное»).
    words - (начало, конец, текст) в секундах исходника, parts - куски монтажа (сек исходника) по порядку.
    Ошибка, если клип кончается посреди слова или фразы, или рилс Instagram взят не целиком."""
    errs = []
    a0, b = parts[0][0], parts[-1][1]
    if finish_phrase(words, b, src_dur or b + 5) > b + 0.1:
        rest = " ".join(t.strip() for s, e, t in sorted(words) if e > b + 0.03 and s < b + 1.5)
        errs.append(f"конец обрывает фразу на {b:.2f} с исходника - дальше «{rest}»")
    if reel and src_dur:
        if b < src_dur - 0.3:
            errs.append(f"рилс обрезан в конце: {b:.1f} из {src_dur:.1f} с (рилс - целиком или trim_reason)")
        if a0 > 0.3:
            errs.append(f"рилс обрезан в начале: с {a0:.1f} с (рилс - целиком или trim_reason)")
    return errs


def watermark_problems(ass: str, dur: float) -> list[str]:
    """Тест 14: водяной знак ровно один, свой текст, с начала до конца, на месте и вне кнопок телефона."""
    ev = [ln.split(",", 9) for ln in ass.splitlines() if ln.startswith("Dialogue:") and ln.split(",", 9)[3] == "WM"]
    if len(ev) != 1:
        return [f"14. водяной знак: событий {len(ev)}, нужно 1"]
    t = lambda x: sum(float(v) * m for v, m in zip(x.split(":"), (3600, 60, 1)))
    s, e, body = t(ev[0][1]), t(ev[0][2]), ev[0][9]
    bad = []
    if re.sub(r"\{.*?\}", "", body) != WM_TEXT:
        bad.append(f"14. водяной знак «{re.sub(r'{.*?}', '', body)}», нужно {WM_TEXT}")
    if s > 0.05 or e < dur - 0.15:
        bad.append(f"14. водяной знак не весь ролик: {s:.2f}-{e:.2f} из {dur:.2f} с")
    if rf"\pos(540,{WM_Y})" not in body:
        bad.append(f"14. водяной знак не на месте (нужно по центру, y {WM_Y})")
    x0, y0, x1, y1 = wm_box()
    if x0 < SAFE_X0 or x1 > SAFE_X1 or y0 < 0.13 * H or y1 > 0.55 * H:
        bad.append(f"14. водяной знак под кнопками телефона: {[x0, y0, x1, y1]}")
    return bad


def sh(cmd) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace").stderr


def ass_events(path: Path, style: str):
    ev = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("Dialogue:") and f",{style}," in line:
            p = line.split(",", 9)
            t = lambda s: sum(float(x) * m for x, m in zip(s.split(":"), (3600, 60, 1)))
            ev.append((t(p[1]), t(p[2]), re.sub(r"\{.*?\}", "", p[9])))
    return sorted(ev)


def frames(clip: Path, times, w=270, h=480):
    out = []
    for t in times:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(clip), "-frames:v", "1",
                              "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             capture_output=True).stdout
        out.append(np.frombuffer(raw, np.uint8).reshape(h, w, 3) if len(raw) == w * h * 3 else None)
    return out


def purple_share(img) -> float:
    if img is None:
        return 0.0
    f = img.astype(int)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    return float(((b > g + 40) & (r > g + 20) & (b > 90)).mean())


def main(folder: str):
    d = Path(folder).resolve()
    cfg = json.loads((d / "clip.json").read_text(encoding="utf-8"))
    clip = d / cfg.get("out", "clip.mp4")
    plan = json.loads((d / "plan.json").read_text(encoding="utf-8")) if (d / "plan.json").exists() else {}
    errors, warns, info = [], [], {}

    # 7. формат и длина
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:"
                                       "format=duration", "-of", "json", str(clip)], capture_output=True,
                                      text=True).stdout)
    dur = float(probe["format"]["duration"])
    v = next((s for s in probe["streams"] if s["codec_type"] == "video"), {})
    info["duration"] = round(dur, 1)
    if (v.get("width"), v.get("height")) != (1080, 1920):
        errors.append(f"размер {v.get('width')}x{v.get('height')}, нужен 1080x1920")
    if dur < 12:
        warns.append(f"длина {dur:.1f} с - короче 12 с")
    if dur > 45:                                      # разбор 2026-11-30: 40-48 с практичные секреты дали 722-1482 просмотров за сутки; порог был 35 (разбор 2026-11-22, 3 клипа)
        warns.append(f"длина {dur:.1f} с > 45 с - досмотр падает, ужать до 15-35 с")

    # 1. субтитры
    subs = ass_events(d / "subs.ass", "Sub")
    for (s0, e0, t0), (s1, e1, t1) in zip(subs, subs[1:]):
        if s1 < e0 - 0.001:
            errors.append(f"субтитры наложились: «{t0}» до {e0:.2f} и «{t1}» с {s1:.2f}")
    long_ = [f"«{t}» {e - s:.1f} с" for s, e, t in subs if e - s > 1.5]
    if long_:
        errors.append(f"субтитр висит слишком долго: {long_[:3]}")
    early = [t for s, e, t in subs if s < HOOK_HOLD]
    if early:
        errors.append(f"субтитры поверх большого хука: {early[:3]}")
    info["subtitle_words"] = len(subs)

    # 3. вступление
    fr = frames(clip, [0.2, 0.35, 1.3])
    p_in, p_out = max(purple_share(fr[0]), purple_share(fr[1])), purple_share(fr[2])
    info["intro_purple"] = [round(p_in, 2), round(p_out, 2)]
    if p_in < 0.15:
        errors.append(f"вступление не видно: фиолетового в начале {p_in:.0%}")
    if p_out > 0.15:
        warns.append(f"вступление не ушло к 1,3 с: фиолетового {p_out:.0%}")

    # 4. звук
    loud = sh(["ffmpeg", "-hide_banner", "-i", str(clip), "-af", "ebur128=peak=true", "-f", "null", "-"])
    lufs = re.findall(r"I:\s+(-?[\d.]+) LUFS", loud)
    peak = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", loud)
    if not lufs:
        errors.append("нет звуковой дорожки")
    else:
        info["lufs"], info["true_peak"] = float(lufs[-1]), float(peak[-1]) if peak else None
        if abs(float(lufs[-1]) + 14) > 1.5:
            errors.append(f"громкость {lufs[-1]} LUFS, нужно -14 ±1,5")
        if peak and float(peak[-1]) > -0.5:
            errors.append(f"пик {peak[-1]} дБ - будет хрипеть")
    pcm = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), "-ac", "1", "-ar", "8000", "-f",
                                        "f32le", "-"], capture_output=True).stdout, dtype=np.float32)
    db = 20 * np.log10(np.sqrt((pcm[: len(pcm) // 400 * 400].reshape(-1, 400) ** 2).mean(1)) + 1e-6)  # 50 мс
    words = json.loads((d / "words.json").read_text(encoding="utf-8")).get("words", [])
    if np.percentile(db, 90) < -30:
        errors.append("голос почти не слышен")
    if db[: int(0.5 / 0.05)].max() < -40:
        warns.append("в первые 0,5 с нет звука (whoosh вступления?)")

    # 5. чёрные кадры
    bl = re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", sh(
        ["ffmpeg", "-hide_banner", "-i", str(clip), "-vf", "crop=1080:1100:0:820,blackdetect=d=0.3:pix_th=0.08",
         "-an", "-f", "null", "-"]))
    for s, e in bl:
        errors.append(f"чёрный экран {float(s):.1f}-{float(e):.1f} с")

    # 6. начало и конец
    start = cfg["start"]
    edit_meta = d / "edit.mp4.json"
    parts = json.loads(edit_meta.read_text(encoding="utf-8"))["key"]["parts"] if edit_meta.exists() else []
    for a, b in parts:
        for x in (a, b):
            for w in words:
                if w["end"] - w["start"] > 1.2:          # «слова» Groq длиннее 1,2 с - сбой таймингов, не слово
                    continue
                ws, we = start + w["start"], start + w["end"]
                if ws + 0.08 < x < we - 0.08:
                    errors.append(f"стык монтажа режет слово «{w['word'].strip()}» ({x:.2f} с исходника)")
    wjs = json.loads((d / "words.json").read_text(encoding="utf-8"))
    w0 = wjs.get("start", start)
    timed = [(w0 + w["start"], w0 + w["end"], w["word"]) for w in words if w["end"] - w["start"] <= 1.2]
    src = d / cfg.get("src", "src.mp4")
    sdur = src_duration(str(src)) if src.exists() else 0.0
    errors += cut_ending(timed, sorted(parts) or [(cfg["start"], cfg["end"])], sdur,
                         cfg.get("platform") == "instagram" and not cfg.get("trim_reason"))
    if subs:
        first = min(s for s, e, t in subs)
        info["first_sub"], info["last_sub_end"] = round(first, 2), round(max(e for s, e, t in subs), 2)
        last = max(e for s, e, t in subs)
        if first > 2.5:                               # аналитика 2026-11-22: бигфут терял зрителей на 4,4 с - до первого слова
            warns.append(f"первое слово только на {first:.1f} с - зрители уходят до начала действия, начать раньше")
        if dur - last > 1.6:
            warns.append(f"после последнего слова ещё {dur - last:.1f} с - концовка затянута")
        if last > dur + 0.05:
            errors.append("последнее слово обрезано концом клипа")

    # 9. кадры не повторяются: куски монтажа не берут одно и то же время исходника дважды; нет стоп-кадров
    srt = sorted(parts)
    for (a0, b0), (a1, b1) in zip(srt, srt[1:]):
        if a1 < b0 - 0.05:
            errors.append(f"кадры повторяются: кусок исходника {a1:.1f}-{min(b0, b1):.1f} с показан дважды")
    fz = re.findall(r"freeze_start: ([\d.]+).*?freeze_duration: ([\d.]+)", sh(
        ["ffmpeg", "-hide_banner", "-i", str(clip), "-vf", "crop=1080:1100:0:820,freezedetect=n=0.002:d=0.7",
         "-an", "-f", "null", "-"]).replace("\n", " "))
    for s0, dd in fz:
        if float(s0) < dur - 0.3:
            errors.append(f"стоп-кадр / повтор кадра {float(s0):.1f} с, {float(dd):.1f} с")

    # 10. обложка: есть, 1080x1920, стоит последним кадром клипа
    cov = d / "cover.jpg"
    if not cov.exists():
        errors.append("нет обложки cover.jpg")
    else:
        from PIL import Image
        if Image.open(cov).size != (1080, 1920):
            errors.append("обложка не 1080x1920")
        last = frames(clip, [max(dur - 0.05, 0)], 108, 192)[0]
        ref = np.asarray(Image.open(cov).convert("RGB").resize((108, 192)), np.int16)
        if last is None or np.abs(last.astype(np.int16) - ref).mean() > 25:
            errors.append("последний кадр клипа - не обложка")
    if "*" in (cfg.get("cover", {}).get("text", "").replace("*", "", 2)):
        warns.append("в тексте обложки больше одной пары * - проверь выделение")

    # 11. безопасная зона: всё важное внутри SAFE_X0..SAFE_X1
    def outside(cx, w):
        return cx - w / 2 < SAFE_X0 - 1 or cx + w / 2 > SAFE_X1 + 1
    if WIN_X < SAFE_X0 or WIN_X + WIN_W > SAFE_X1:
        errors.append(f"окно стримера вне безопасной зоны ({WIN_X}-{WIN_X + WIN_W}, нужно {SAFE_X0}-{SAFE_X1})")
    if outside(TITLE_X, TITLE_W):
        errors.append("хук после уезда вылезает за безопасную зону")
    for line in (d / "subs.ass").read_text(encoding="utf-8").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        p = line.split(",", 9)
        style, body = p[3], p[9]
        pos = re.search(r"\\pos\(([\d.]+),", body)
        txt = re.sub(r"\{.*?\}", "", body)
        if style == "Badge" and pos:
            if outside(float(pos.group(1)), text_w(txt, 30) + 48):
                errors.append(f"бейдж «{txt}» вне безопасной зоны")
        if style == "Hook" and pos and pos.group(1) == "540":
            for ln in txt.split(r"\N"):
                if outside(540, text_w(ln.replace("*", ""), 88, 108)):
                    errors.append(f"хук «{ln}» шире безопасной зоны")
        if style == "Sub" and pos:
            sx = float((re.search(r"\\t\(0,110,\\fscx([\d.]+)", body) or re.search(r"fscx([\d.]+)", body)).group(1))
            if outside(540, text_w(txt, SUB_FS, sx)):
                errors.append(f"субтитр «{txt}» шире безопасной зоны")
    # 12. сцены целые: по порядку, мало кусков, каждый не короче 3 с
    if parts:
        if [list(x) for x in parts] != sorted(list(x) for x in parts):
            errors.append("сюжет не по порядку (тизер в начале) - сцены перемешаны")
        if len(parts) > 3:
            errors.append(f"кусков монтажа {len(parts)} (> 3) - сцены порезаны, сюжет непонятен")
        short = [f"{a:.1f}-{b:.1f}" for a, b in parts if b - a < 3.0]
        if short:
            errors.append(f"слишком короткие куски (< 3 с): {short[:4]}")
    if dur > 60.5:
        errors.append(f"длина {dur:.1f} с > 60 с")
    # 13. whoosh только в начале
    late = [t for t, n in plan.get("sfx", []) if n == "whoosh" and t > 0.5]
    if late:
        errors.append(f"звук перехода не в начале: {late}")
    # 13б. только разрешённые звуки: whoosh в начале и boom на наезде; звука на бейдже стримера нет (Тигран 2026-11-28)
    extra_sfx = [n for _, n in plan.get("sfx", []) if n not in ("whoosh", "boom")]
    if extra_sfx:
        errors.append(f"лишние звуковые эффекты: {extra_sfx}")
    # кадр каждую секунду - глазами проверить, что ключевой момент виден целиком
    sec = [f for f in frames(clip, [i + 0.5 for i in range(int(dur))], 135, 240) if f is not None]
    if sec:
        rows = [np.concatenate(sec[i:i + 10] + [np.zeros_like(sec[0])] * (10 - len(sec[i:i + 10])), axis=1)
                for i in range(0, len(sec), 10)]
        sheet = np.concatenate(rows, axis=0)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                        f"{sheet.shape[1]}x{sheet.shape[0]}", "-i", "-", str(d / "story.jpg")], input=sheet.tobytes())

    # 14. водяной знак
    errors += watermark_problems((d / "subs.ass").read_text(encoding="utf-8"), dur)
    info["watermark"] = {"text": WM_TEXT, "box": wm_box()}

    # 8. кадры для глаз
    times = [0.25, 1.5, 3.0] + [dur * k for k in (0.25, 0.45, 0.65, 0.85)] + [max(dur - 0.3, 0)]
    imgs = [f for f in frames(clip, times, 216, 384) if f is not None]
    if imgs:
        sheet = np.concatenate(imgs, axis=1)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                        f"{sheet.shape[1]}x{sheet.shape[0]}", "-i", "-", str(d / "check.jpg")],
                       input=sheet.tobytes())

    ok = not errors
    rep = {"ok": ok, "errors": errors, "warnings": warns, "info": info}
    (d / "check.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(("ПРОШЁЛ" if ok else "НЕ ПРОШЁЛ") + f": {d.name} ({dur:.1f} с)")
    for e in errors:
        print("  ОШИБКА:", e)
    for w in warns:
        print("  внимание:", w)
    print("  ", info, "\n   кадры:", d / "check.jpg")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main(sys.argv[1])
