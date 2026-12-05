"""Шортс из стрима в стиле Live From Vice (см. Документы/Стиль_канала.md): python -X utf8 make_clip.py <clip.json>

Раскладка 1080x1920: игра на весь экран, стример вырезан от фона (cutout_cam.py) и сидит в маленьком
стеклянном окошке с неоновой рамкой; в начале - фирменный эффект (assets/intro_fx.mov, make_intro_fx.py).
Шрифт канала один - Luckiest Guy (fonts/).

clip.json (пути - относительно папки clip.json):
{
  "src": "src.mp4", "start": 21, "end": 48.5,        # секунды в src
  "cam": [x, y, w, h],                                # вебка стримера в src 1920x1080
  "cam_full": [[16.0, 18.0]],                         # где стример на весь кадр источника (от начала клипа)
  "game_center_x": 960,                               # центр игры по X (что оставить при обрезке 9:16)
  "streamer": "Kai Cenat", "platform": "twitch",
  "clip_no": 1,
  "hook": "Kai failed GTA 5 because of *one traffic light*",   # *слово* - акцент
  "punches": [6.6],                                   # наезд на игру + вспышка
  "word_fixes": {"foods.": "fools.", "#55": "TimTheTatman,"},   # правки: по слову или по номеру слова
  "mute_music": "keep_sfx",                           # радио/музыка: keep_sfx (по умолчанию) | mute | false
  "teaser": [49.0, 56.5],                             # НЕ использовать: сюжет идёт по порядку (Тигран 2026-11-19)
  "cuts": [[32.4, 36.1]],                             # вырезать (сек src): чёрный экран, меню
  "tighten": false,                                   # джамп-каты пауз (по умолчанию выкл.: сцены не резать, Тигран 2026-11-19)
  "keep": [[10, 14]],                                 # не резать паузы здесь (сек от начала клипа)
  "cover": {"t": 1.0, "text": "*$527* GONE"},         # обложка: кадр (сек монтажа) и до 3 слов (*слово* - розовым)
  "trim_reason": "...",                               # рилс Instagram идёт целиком; start/end у рилса - только с причиной
  "out": "clip.mp4"
}
Субтитры по словам - Groq Whisper (GROQ_API_KEY), кэш words.json. Мат: звёздочки + пик.
"""
import json
import os
import re
import subprocess
import sys
import urllib.request
import uuid
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent
FONTS, ASSETS = ROOT / "fonts", ROOT / "assets"
FONT, FONT_FILE = "Luckiest Guy", FONTS / "LuckiestGuy-Regular.ttf"
# Python с demucs/onnxruntime: на компьютере - отдельный venv, на сервере GitHub (Linux) - LFV_DEMUCS_PY
DEMUCS_PY = Path(os.environ.get("LFV_DEMUCS_PY") or Path(os.environ.get("LOCALAPPDATA", "")) / "claude-venvs" / "demucs" / "Scripts" / "python.exe")

# Раскладка 1080x1920
W, H = 1080, 1920
# Безопасная зона по X: телефоны 19,5:9 растягивают Shorts/Reels по высоте и срезают ~97 px слева и справа
# (Тигран 2026-11-19: окно стримера обрезалось). Всё важное - внутри SAFE_X0..SAFE_X1, проверяет check_clip.py.
SAFE_X0, SAFE_X1 = 110, 970
WIN_X, WIN_Y, WIN_W, WIN_H, WIN_R = 130, 230, 420, 315, 32      # окошко стримера
TITLE_X, TITLE_Y, TITLE_W = 760, 390, 380                       # хук после ухода из центра - справа от окна
HOOK_BIG_Y = 900
SUB_Y, SUB_FS, SUB_SX = 1345, 130, 122         # субтитры как в референсе: заглавная ~73 px (замер), растяжка 122%
# Водяной знак (Тигран 2026-12-05: «как в семейном канале», только новые ролики - вышедшие не трогаем): ник канала,
# белый 70 %, мягкая тень, заглавные 26 px (ASS 35), по центру сразу под бейджем стримера (зазор 1,2 % высоты) -
# ниже кнопок верха телефона (13 %), выше колонки справа (55 %), не задевает окно, бейдж, хук и субтитры.
WM_TEXT, WM_FS, WM_OPACITY = "@LIVEFROMVICE", 35, 0.70
WM_Y = WIN_Y + WIN_H + 18 + 52 + round(H * 0.012)    # низ бейджа (WIN_Y + WIN_H + 18 + 52) + зазор
INTRO = 0.9                                    # когда пламя вступления уже почти ушло (эффект 1,05 с)

# Палитра (ASS: &HAABBGGRR)
NIGHT, PINK, WHITE, BLACK = "0B0420", "FF4FB8", "FFFFFF", "000000"


def ass_c(hex_rgb: str, alpha: int = 0) -> str:
    r, g, b = hex_rgb[:2], hex_rgb[2:4], hex_rgb[4:]
    return f"&H{alpha:02X}{b}{g}{r}"


PROFANITY = re.compile(r"^(f+u+c*k+\w*|shit\w*|bitch\w*|n+i+g+\w*|motherf\w*|ass(hole)?|dick\w*|pussy|damn)$", re.I)
GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"


def run(cmd):
    subprocess.run(cmd, check=True)


# ---------- распознавание ----------
def groq_words(audio: Path) -> list[dict]:
    boundary = uuid.uuid4().hex
    fields = {"model": "whisper-large-v3-turbo", "response_format": "verbose_json",
              "timestamp_granularities[]": "word", "language": "en"}
    body = b"".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                    for k, v in fields.items())
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.flac"\r\n'
             "Content-Type: audio/flac\r\n\r\n").encode() + audio.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(GROQ_URL, data=body, headers={
        "Authorization": f"Bearer {os.environ['GROQ_API_KEY']}",
        "Content-Type": f"multipart/form-data; boundary={boundary}", "User-Agent": "clip-pipeline"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)["words"]


def mask(word: str) -> tuple[str, bool]:
    core = re.sub(r"[^\w']", "", word)
    if core and PROFANITY.match(core):
        return word.replace(core, core[0] + "*" * (len(core) - 1)), True
    return word, False


# ---------- ассеты (рисуются один раз) ----------
def make_assets():
    ASSETS.mkdir(exist_ok=True)
    if not (ASSETS / "win_bg.png").exists():
        # подложка окна: тень + тёмное стекло с градиентом Vice (стример стоит на ней вместо своей комнаты)
        bg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle((WIN_X, WIN_Y + 16, WIN_X + WIN_W, WIN_Y + WIN_H + 16), WIN_R,
                                             fill=(0, 0, 0, 150))
        bg = Image.alpha_composite(bg, sh.filter(ImageFilter.GaussianBlur(24)))
        glass = Image.new("RGBA", (WIN_W, WIN_H))
        d = ImageDraw.Draw(glass)
        for yy in range(WIN_H):                                  # ночь → фиолетовый → розовый снизу
            k = yy / WIN_H
            d.line([(0, yy), (WIN_W, yy)], fill=(int(30 + 120 * k ** 2), int(10 + 20 * k), int(70 + 60 * k), 225))
        m = Image.new("L", (WIN_W, WIN_H), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, WIN_W - 1, WIN_H - 1), WIN_R, fill=255)
        glass.putalpha(ImageChops.darker(m, glass.getchannel("A")))
        bg.alpha_composite(glass, (WIN_X, WIN_Y))
        bg.save(ASSETS / "win_bg.png")
    if not (ASSETS / "win_border.png").exists():
        # неоновая рамка окна со свечением
        border = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        box = (WIN_X - 2, WIN_Y - 2, WIN_X + WIN_W + 1, WIN_Y + WIN_H + 1)
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle(box, WIN_R + 2, outline=(0xFF, 0x4F, 0xB8, 200), width=10)
        border = Image.alpha_composite(border, glow.filter(ImageFilter.GaussianBlur(10)))
        ImageDraw.Draw(border).rounded_rectangle(box, WIN_R + 2, outline=(0xFF, 0x4F, 0xB8, 255), width=5)
        border.save(ASSETS / "win_border.png")
    if not (ASSETS / "intro_fx.mov").exists():
        run([sys.executable, "-X", "utf8", str(ROOT / "make_intro_fx.py")])
    sfx = {  # синтез ffmpeg: короткие, без лицензий
        "whoosh": "anoisesrc=d=0.45:c=pink:a=0.6,bandpass=f=1800:width_type=h:w=2400,volume=6,afade=t=in:d=0.25,afade=t=out:st=0.25:d=0.2",
        "boom": "sine=f=58:d=0.5,volume=6,afade=t=out:st=0.05:d=0.45",
    }
    for name, src in sfx.items():
        if not (ASSETS / f"{name}.wav").exists():
            run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-ac", "2", "-ar", "44100",
                 str(ASSETS / f"{name}.wav")])


# ---------- текст ----------
_SCALE = {}


def text_w(text: str, fs: float, sx: float = 100) -> float:
    """Ширина строки в пикселях кадра при размере ASS fs (libass: fs = ascent+descent) и растяжке sx %."""
    if not _SCALE:
        a, d = ImageFont.truetype(str(FONT_FILE), 100).getmetrics()
        _SCALE["k"] = 100 / (a + d)
    return ImageFont.truetype(str(FONT_FILE), max(1, round(fs * _SCALE["k"]))).getlength(text) * sx / 100


def wm_box() -> list[int]:
    """Рамка водяного знака [x0, y0, x1, y1] в пикселях кадра."""
    w = text_w(WM_TEXT, WM_FS)
    return [round(W / 2 - w / 2), WM_Y, round(W / 2 + w / 2), WM_Y + WM_FS]


def wm_tags() -> str:
    """ASS: по центру сверху на WM_Y; прозрачная обводка нужна, чтобы blur размыл только тень, не буквы."""
    a = lambda o: f"&H{round(255 * (1 - o)):02X}&"
    return (rf"\an8\pos({W // 2},{WM_Y})\1a{a(WM_OPACITY)}\bord2\3a&HFF&"
            rf"\xshad2\yshad3\4a{a(WM_OPACITY * 170 / 255)}\blur3")


def wrap(text: str, fs: float, max_w: float) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        cand = f"{cur} {word}".strip()
        if cur and text_w(cand.replace("*", ""), fs) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = cand
    return lines + [cur] if cur else lines


def accent(text: str, color: str, base: str) -> str:
    """*слово* → акцентный цвет (может переходить через перенос строки)."""
    esc = text.replace("{", "(").replace("}", ")")
    return re.sub(r"\*(.+?)\*", lambda m: f"{{\\c{ass_c(color)}}}{m.group(1)}{{\\c{ass_c(base)}}}", esc)


def rrect(w: float, h: float, r: float) -> str:
    """ASS-рисунок прямоугольника со скруглением (начало - левый верх)."""
    w, h, r = round(w), round(h), round(r)
    return (f"m {r} 0 l {w - r} 0 b {w} 0 {w} 0 {w} {r} l {w} {h - r} b {w} {h} {w} {h} {w - r} {h} "
            f"l {r} {h} b 0 {h} 0 {h} 0 {h - r} l 0 {r} b 0 0 0 0 {r} 0")


def ass_time(t: float) -> str:
    t = max(t, 0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


BLUR_IN = "\\blur18\\fscx108\\fscy108\\alpha&HFF&\\t(0,300,0.6,\\blur0\\fscx100\\fscy100\\alpha&H00&)"


def build_ass(cfg: dict, words: list[dict], dur: float) -> tuple[str, list[tuple[float, str]]]:
    """Возвращает ASS и список звуков [(время, имя)]."""
    sfx: list[tuple[float, str]] = []
    out = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 2",
           "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
           "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
           "Alignment, MarginL, MarginR, MarginV, Encoding"]
    styles = {  # имя: (размер, цвет, обводка, тень, растяжка X)
        "Sub": (SUB_FS, WHITE, 7, 4, SUB_SX), "Hook": (88, WHITE, 7, 4, 108),
        "Badge": (30, NIGHT, 0, 0, 100), "Shape": (20, WHITE, 0, 0, 100), "WM": (WM_FS, WHITE, 0, 0, 100)}
    for name, (size, col, bord, shad, sx) in styles.items():
        out.append(f"Style: {name},{FONT},{size},{ass_c(col)},{ass_c(col)},{ass_c(BLACK)},{ass_c(BLACK, 0x70)},"
                   f"0,0,0,0,{sx},100,0,0,1,{bord},{shad},5,0,0,0,1")
    out += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]

    def ev(s, e, style, text, layer=0):
        out.append(f"Dialogue: {layer},{ass_time(s)},{ass_time(e)},{style},,0,0,0,,{text}")

    # Бейдж стримера: белая пилюля под окошком
    label = f"{cfg['streamer'].upper()} · {cfg.get('platform', 'twitch').upper()}"
    bw, bh = text_w(label, 30) + 48, 52
    bx, by = WIN_X + bw / 2, WIN_Y + WIN_H + 18 + bh / 2
    ev(INTRO, dur, "Shape", f"{{\\an5\\pos({bx:.0f},{by:.0f}){BLUR_IN}\\p1}}{rrect(bw, bh, bh / 2)}", 4)
    ev(INTRO, dur, "Badge", f"{{\\an5\\pos({bx:.0f},{by + 2:.0f}){BLUR_IN}}}{label}", 5)
    ev(0, dur, "WM", "{" + wm_tags() + "}" + WM_TEXT, 1)            # водяной знак - весь ролик (обложка в конце закрывает)
    # без звука на появлении бейджа стримера (Тигран 2026-11-28: «звуковой эффект нужно убрать»)

    # Хук: крупно по центру, потом уменьшается и уезжает вправо от окошка
    hook_lines = wrap(cfg["hook"], 88 * 1.08, SAFE_X1 - SAFE_X0 - 40)
    hook = accent("\\N".join(hook_lines), PINK, WHITE)
    t_move = cfg.get("hook_hold", 2.6)
    k = min(0.55, TITLE_W / max(text_w(line.replace("*", ""), 88, 108) for line in hook_lines))
    ev(0.15, t_move, "Hook", f"{{\\pos(540,{HOOK_BIG_Y}){BLUR_IN}}}{hook}", 6)
    ev(t_move, dur, "Hook", f"{{\\move(540,{HOOK_BIG_Y},{TITLE_X},{TITLE_Y},0,420)"
                            f"\\t(0,420,0.5,\\fscx{108 * k:.0f}\\fscy{100 * k:.0f}\\bord4)}}{hook}", 6)
    sfx.append((0.0, "whoosh"))           # звук перехода - только в начале (Тигран 2026-11-19)

    # Субтитры как в референсе: по одному слову, белые с чёрной обводкой, слово «выскакивает».
    # На экране всегда одно слово; пока хук крупно в центре - субтитров нет.
    subs_from = t_move + 0.42
    clean = lambda x: mask(x["word"].strip())[0].replace("{", "(").replace("}", ")").upper()
    ws = sorted((w for w in words if w["end"] > subs_from and clean(w).strip(".,!?")), key=lambda w: w["start"])
    for i, w in enumerate(ws):
        s = max(w["start"], subs_from)
        e = min(w["end"] + 0.25, ws[i + 1]["start"]) if i + 1 < len(ws) else w["end"] + 0.4
        e = min(e, dur - 0.02, s + 1.2)            # слово не висит дольше 1,2 с (сбой таймингов Groq)
        if e - s < 0.05:
            continue
        txt = clean(w).rstrip(",.")
        big = 1.25 if w.get("loud") else 1.0                                   # выкрик - крупнее и розовым
        sx = SUB_SX * big * min(1.0, (SAFE_X1 - SAFE_X0 - 40) / max(1.0, text_w(txt, SUB_FS, SUB_SX * big)))   # длинное - ужать
        col = f"\\c{ass_c(PINK)}" if w.get("loud") else ""
        ev(s, e, "Sub", f"{{\\pos(540,{SUB_Y}){col}\\fscx{sx * 1.12:.0f}\\fscy{112 * big:.0f}"
                        f"\\t(0,110,\\fscx{sx:.0f}\\fscy{100 * big:.0f})}}{txt}", 2)

    for p in cfg.get("punches", []):
        sfx.append((p, "boom"))
    return "\n".join(out), sfx


# ---------- кэшируемые шаги (venv demucs) ----------
def cached(name: str, key: dict, build) -> str:
    meta = Path(f"{name}.json")
    if Path(name).exists() and meta.exists() and json.loads(meta.read_text(encoding="utf-8")).get("key") == key:
        return name
    report = build()
    meta.write_text(json.dumps({"key": key, **(report or {})}, ensure_ascii=False, indent=1), encoding="utf-8")
    return name


def clean_audio(cfg: dict, start: float, end: float, mode: str) -> str:
    """Звук куска без музыки (mute_music.py): clean.wav, отчёт - clean.wav.json."""
    def build():
        run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-to", str(end), "-i", cfg["src"],
             "-vn", "-ac", "2", "-ar", "44100", "seg.wav"])
        run([str(DEMUCS_PY), "-X", "utf8", str(ROOT / "mute_music.py"), "seg.wav", "clean.wav",
             "--report", "music_report.json", "--mode", mode])
        Path("seg.wav").unlink()
        rep = json.loads(Path("music_report.json").read_text(encoding="utf-8"))
        Path("music_report.json").unlink()
        if rep.get("risky_vocals"):
            print("ВНИМАНИЕ: похоже, в клипе песня с вокалом - Content ID может сработать, лучше сдвинуть границы")
        return {"music_seconds": rep["music_seconds"], "risky_vocals": rep["risky_vocals"]}
    return cached("clean.wav", {"start": start, "end": end, "mode": mode, "edl": cfg.get("_edl")}, build)


def cam_cutout(cfg: dict, start: float, end: float) -> str:
    """Стример без фона под размер окошка (cutout_cam.py): cam_cut.mov."""
    full = ",".join(f"{s}-{e}" for s, e in cfg.get("cam_full", []))
    key = {"start": start, "end": end, "cam": cfg["cam"], "full": full, "size": [WIN_W, WIN_H], "r": WIN_R,
           "edl": cfg.get("_edl")}

    def build():
        run([str(DEMUCS_PY), "-X", "utf8", str(ROOT / "cutout_cam.py"), cfg["src"], "cam_cut.mov",
             "--start", str(start), "--end", str(end), "--cam", ",".join(map(str, cfg["cam"])),
             "--size", f"{WIN_W}x{WIN_H}", "--full", full, "--radius", str(WIN_R)])
    return cached("cam_cut.mov", key, build)


# ---------- монтаж: тизер, джамп-каты, громкие слова ----------
GAP, PAD = 0.45, 0.10            # пауза без речи длиннее GAP вырезается (с запасом PAD у слов)
END_PAD = 0.05                   # после последнего слова клипа
SENT_END = (".", "!", "?", "…")


def src_duration(path: str) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                capture_output=True, text=True).stdout.strip() or 0)


def finish_phrase(words: list[tuple[float, float, str]], b: float, limit: float) -> float:
    """Конец клипа - только после целого слова и законченной фразы (Тигран 2026-12-05, «Барби» gta6_130: конец
    встал внутри «now.», слово выкинуто, звук оборвался). words - (начало, конец, текст) в секундах исходника.
    Тянем конец, пока слово перекрывает его или сразу за ним (≤ 0,15 с) идёт следующее; фраза без точки - пока
    следующее слово ближе 0,6 с. Дальше конца исходника (limit) не тянем."""
    ws = sorted(words)
    while b < limit:
        done = [w for w in ws if w[1] <= b + 0.03]
        open_ = bool(done) and not done[-1][2].strip().rstrip("\"')»").endswith(SENT_END)
        nxt = next((w for w in ws if w[1] > b + 0.03), None)
        if not nxt or nxt[0] > b + (0.6 if open_ else 0.15):
            break
        b = min(nxt[1] + END_PAD, limit)
    return b
LOUD_EVENT_DB = 6.0              # ...если в ней нет громкого игрового события (пик > медианы на 6 дБ)


def loudness_db(path: str, t0: float, t1: float, hop: float = 0.1) -> np.ndarray:
    pcm = np.frombuffer(subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(t0), "-to", str(t1), "-i", path, "-ac", "1", "-ar", "8000",
         "-f", "f32le", "-"], capture_output=True, check=True).stdout, dtype=np.float32)
    n = int(8000 * hop)
    fr = pcm[: len(pcm) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-6)


def lufs(path: Path) -> float:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", out)
    return float(m[-1]) if m else -20.0


def fix_loudness(clip: Path, target=-14.0):
    """Однопроходный loudnorm на коротком клипе недобирает (видели -15,6) и пропускает пики (видели -0,1 дБ):
    доводим громкость точно и режем пики лимитером до -2 дБ (AAC добавляет ~0,5 дБ)."""
    out = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(clip), "-af", "ebur128=peak=true", "-f", "null", "-"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", out)
    tp = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", out)
    gap = target - (float(i[-1]) if i else target)
    if abs(gap) < 0.5 and tp and float(tp[-1]) <= -1.0:
        return
    tmp = clip.with_suffix(".loud.mp4")
    run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-c:v", "copy", "-af",
         f"volume={gap:.2f}dB,alimiter=limit=0.79:level=false", "-c:a", "aac", "-b:a", "192k",
         "-movflags", "+faststart", str(tmp)])
    tmp.replace(clip)


def subtract(spans, cuts):
    out = []
    for a, b in spans:
        parts = [(a, b)]
        for c0, c1 in sorted(cuts):
            parts = [p for x0, x1 in parts for p in ((x0, min(x1, c0)), (max(x0, c1), x1)) if p[1] - p[0] > 0.15]
        out += parts
    return out


def plan_edit(cfg: dict, words: list[dict]):
    """Тизер (сек src) и сегменты тела (сек src): без cuts и без пауз без речи и без игровых событий."""
    start, end = cfg["start"], cfg["end"]
    cuts = [tuple(c) for c in cfg.get("cuts", [])]
    if cfg.get("tighten", False) and words:
        db = loudness_db(cfg["src"], start, end)
        med = float(np.median(db))
        keep = [(start + a, start + b) for a, b in cfg.get("keep", [])]
        ordered = sorted(words, key=lambda w: w["start"])
        pts = [(start, start)] + [(start + w["start"], start + w["end"]) for w in ordered] + [(end, end)]
        for (_, e0), (s1, _) in zip(pts, pts[1:]):
            g0, g1 = e0 + PAD, s1 - PAD
            if g1 - g0 < GAP or any(k0 < g1 and g0 < k1 for k0, k1 in keep):
                continue
            seg = db[int((g0 - start) / 0.1): int((g1 - start) / 0.1)]
            if len(seg) and np.percentile(seg, 90) < med + LOUD_EVENT_DB:
                cuts.append((g0, g1))
    spans = [(start + w["start"], start + w["end"]) for w in words if w["end"] - w["start"] <= 1.2]

    def inside(x):
        return next(((ws, we) for ws, we in spans if ws + 0.03 < x < we - 0.03), None)

    teaser = None
    if cfg.get("teaser"):                      # тизер - с целыми словами на краях
        ta, tb = cfg["teaser"]
        ta = (inside(ta) or (ta + 0.03, 0))[0] - 0.03
        tb = (inside(tb) or (0, tb - 0.04))[1] + 0.04
        teaser = (ta, tb)
        cuts.append(teaser)                    # кадры не повторяются: тизер не дублируется в истории
    segs = []
    limit = cfg.get("_src_dur") or end
    timed = [(start + w["start"], start + w["end"], w["word"]) for w in words if w["end"] - w["start"] <= 1.2]
    for a, b in subtract([(start, end)], cuts):
        while (w := inside(a)):
            a = w[1] + 0.02                    # обрезок слова в начале куска - выкинуть (и перекрытые копии)
        if b >= end - 0.01:
            b = finish_phrase(timed, b, max(limit, end))   # конец клипа - фраза до конца, не полслова
        while b > a and b < max(limit, end) - 0.01 and (w := inside(b)):
            b = w[0] - 0.02                    # обрезок слова в конце куска - выкинуть (на конце исходника слово кончилось)
        if b - a > 0.15:
            segs.append((a, b))
    return teaser, segs


def build_edit(cfg: dict, words: list[dict], teaser, segs):
    """Собирает edit.mp4 (тизер + тело) и переводит слова, наезды, cam_full во время монтажа."""
    start = cfg["start"]
    parts = ([teaser] if teaser else []) + segs
    sig = [[round(a, 2), round(b, 2)] for a, b in parts]

    def build():
        fc, cat = [], ""
        for i, (a, b) in enumerate(parts):
            d = b - a
            fc.append(f"[0:v]trim={a:.3f}:{b:.3f},setpts=PTS-STARTPTS[v{i}]")
            fc.append(f"[0:a]atrim={a:.3f}:{b:.3f},asetpts=PTS-STARTPTS,"
                      f"afade=t=in:d=0.01,afade=t=out:st={max(d - 0.01, 0):.3f}:d=0.01[a{i}]")
            cat += f"[v{i}][a{i}]"
        fc.append(f"{cat}concat=n={len(parts)}:v=1:a=1[v][a]")
        run(["ffmpeg", "-v", "error", "-y", "-i", cfg["src"], "-filter_complex", ";".join(fc), "-map", "[v]",
             "-map", "[a]", "-c:v", "libx264", "-preset", "fast", "-crf", "14", "-r", "60", "-c:a", "aac",
             "-b:a", "256k", "edit.mp4"])
    cached("edit.mp4", {"src": cfg["src"], "parts": sig}, build)

    t_off = teaser[1] - teaser[0] if teaser else 0.0
    new_cuts = ([(0.0, t_off)] if teaser else [])
    acc = t_off
    for a, b in segs:
        new_cuts.append((acc, acc + b - a))
        acc += b - a

    def remap(t_rel: float) -> float:
        """Время от начала клипа (до монтажа) → время монтажа."""
        t, pos = start + t_rel, t_off
        for a, b in segs:
            if t < a:
                return pos
            if t <= b:
                return pos + t - a
            pos += b - a
        return pos

    new_words = []
    if teaser:
        new_words += [{**w, "start": start + w["start"] - teaser[0], "end": start + w["end"] - teaser[0]}
                      for w in words if teaser[0] <= start + w["start"] and start + w["end"] <= teaser[1]]
    for w in words:
        s = start + w["start"]
        if any(a <= s <= b for a, b in segs):
            ns = remap(w["start"])
            new_words.append({**w, "start": ns, "end": ns + (w["end"] - w["start"])})
    out = {**cfg, "src": "edit.mp4", "start": 0.0, "end": round(acc, 3), "_edl": sig, "_cuts_new": new_cuts,
           "punches": [remap(p) for p in cfg.get("punches", [])],
           "cam_full": [[remap(a), remap(b)] for a, b in cfg.get("cam_full", []) if remap(b) - remap(a) > 0.1]}
    return out, new_words


def mark_loud_words(words: list[dict]):
    """Выкрикнутые слова (громче большинства) - в субтитрах крупнее и розовым."""
    if not words:
        return
    db = loudness_db("edit.mp4", 0, max(w["end"] for w in words) + 0.5, hop=0.05)
    lv = [float(np.max(db[int(w["start"] / 0.05): max(int(w["end"] / 0.05), int(w["start"] / 0.05) + 1)]))
          if int(w["start"] / 0.05) < len(db) else -99 for w in words]
    thr = max(np.percentile(lv, 80), np.median(lv) + 4)
    for w, v in zip(words, lv):
        w["loud"] = v >= thr


# ---------- сборка ----------
def main(cfg_path: str):
    cfg_file = Path(cfg_path).resolve()
    os.chdir(cfg_file.parent)
    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    cfg["_src_dur"] = src_duration(cfg["src"])
    if cfg.get("platform") == "instagram" and not cfg.get("trim_reason") and             (cfg["start"], cfg["end"]) != (0.0, round(cfg["_src_dur"], 3)):
        cfg["start"], cfg["end"] = 0.0, round(cfg["_src_dur"], 3)   # рилс - целиком (Тигран 2026-12-05), иначе trim_reason
        cfg_file.write_text(json.dumps({k: v for k, v in cfg.items() if k != "_src_dur"}, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    start, end = cfg["start"], cfg["end"]
    dur = end - start
    make_assets()

    words_file = Path("words.json")
    cache = json.loads(words_file.read_text(encoding="utf-8")) if words_file.exists() else {}
    if (cache.get("start"), cache.get("end")) != (start, end):
        audio = Path("seg.flac")
        run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-to", str(end), "-i", cfg["src"],
             "-ac", "1", "-ar", "16000", str(audio)])
        cache = {"start": start, "end": end, "words": groq_words(audio)}
        words_file.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        audio.unlink()
    fixes = cfg.get("word_fixes", {})          # "слово": "замена" или "#N": "замена" (N - номер слова в words.json)
    words = [{**w, "word": fixes.get(f"#{i}", fixes.get(w["word"].strip(), w["word"]))}
             for i, w in enumerate(cache["words"])]

    # Монтаж: тизер (кульминация в начало) + тело без пауз и вырезанных кусков → edit.mp4
    teaser, segs = plan_edit(cfg, words)
    cfg, words = build_edit(cfg, words, teaser, segs)
    start, end = 0.0, cfg["end"]
    dur = end
    mark_loud_words(words)
    Path("plan.json").write_text(json.dumps({k: cfg[k] for k in ("end", "punches", "cam_full", "_edl")},
                                            ensure_ascii=False, indent=1), encoding="utf-8")

    ass, sfx = build_ass(cfg, words, dur)
    plan = json.loads(Path("plan.json").read_text(encoding="utf-8"))
    plan["sfx"] = sorted(sfx)
    Path("plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    Path("subs.ass").write_text(ass, encoding="utf-8")
    cam = cam_cutout(cfg, start, end)

    # Обложка в стиле канала (cover.jpg) - по кадру кульминации; её же ставим в последние 0,1 с клипа,
    # чтобы выбрать в «кадре из видео», пока у канала нет загрузки своих обложек
    cov = cfg.get("cover", {})
    cover_t = cov.get("t", (teaser[1] - teaser[0]) / 2 if teaser else dur / 2)
    cover_text = cov.get("text") or " ".join(cfg["hook"].replace("*", "").split()[:3]).upper()
    sys.path.insert(0, str(ROOT))
    from make_cover import make_cover
    make_cover(".", cover_t, cover_text, game_center_x=cfg.get("game_center_x", 960),
               face=cov.get("face", "center"), face_scale=cov.get("face_scale", 1.0))

    # Видео: игра 9:16 на весь экран (+наезд на punch) → подложка окна → стример → рамка → текст → эффект
    gw = round(1080 * W / H) // 2 * 2                       # ширина куска игры в исходнике (608 из 1920)
    gx = min(max(cfg.get("game_center_x", 960) - gw // 2, 0), 1920 - gw)
    punches = cfg.get("punches", [])
    on = "+".join(f"between(t,{p:.2f},{p + 0.6:.2f})" for p in punches) or "0"
    flash = "+".join(f"between(t,{p:.2f},{p + 0.08:.2f})" for p in punches) or "0"
    a = lambda name: os.path.relpath(ASSETS / name, Path.cwd()).replace("\\", "/")
    fonts_dir = os.path.relpath(FONTS, Path.cwd()).replace("\\", "/")
    # джамп-каты: на каждом стыке кадр чередует 100% / 106% - ритм без «дыхания»
    zoomed = "+".join(f"between(t,{s:.3f},{e:.3f})" for i, (s, e) in enumerate(cfg["_cuts_new"]) if i % 2) or "0"
    # неподвижная картинка игры (меню, пауза) - медленный наезд, чтобы кадры не повторялись
    fz = re.findall(r"freeze_start: ([\d.]+).*?freeze_duration: ([\d.]+)", subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", "edit.mp4", "-vf", f"crop={gw}:1080:{gx}:0,freezedetect=n=0.003:d=0.4",
         "-an", "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr, re.S)
    kb = "+".join(f"0.10*clip((t-{float(a):.3f})/{max(float(d), 0.1):.3f},0,1)*between(t,{float(a):.3f},"
                  f"{float(a) + float(d):.3f})" for a, d in fz) or "0"
    vf = (f"[0:v]crop={gw}:1080:{gx}:0,scale={W}:{H},"
          f"scale=w='{W}*(1+0.06*({zoomed})+0.08*({on})+{kb})':h=-2:eval=frame,crop={W}:{H},"
          f"drawbox=c=white@0.5:t=fill:enable='{flash}'[game];"
          f"[game][2:v]overlay=0:0[g1];"
          f"[1:v]setpts=PTS-STARTPTS,format=rgba[cam];[g1][cam]overlay={WIN_X}:{WIN_Y}:eof_action=repeat[g2];"
          f"[g2][3:v]overlay=0:0,ass=subs.ass:fontsdir={fonts_dir}[g3];"
          f"[4:v]scale={W}:{H},setpts=PTS-STARTPTS[fx];[g3][fx]overlay=0:0:eof_action=pass[g4];"
          f"[g4][{{COVER}}:v]overlay=0:0:enable='gte(t,{max(dur - 0.1, 0):.3f})',format=yuv420p[v]")

    # Музыка (игровое радио) - глушим против Content ID: Demucs оставляет голос, музыку убирает
    music_mode = cfg.get("mute_music", "keep_sfx")
    extra, voice = [], "[0:a]"
    if music_mode:
        extra, voice = ["-i", clean_audio(cfg, start, end, music_mode)], "[5:a]"

    # Звук: мат - тишина + пик; SFX; громкость под Shorts
    bad = [(wd["start"], wd["end"]) for wd in words if mask(wd["word"].strip())[1]]
    cond = "+".join(f"between(t,{s:.2f},{e:.2f})" for s, e in bad) or "0"
    sfx_inputs, af = [], [f"{voice}volume=volume='if({cond},0,1)':eval=frame[m]",
                         f"sine=f=1000:d={dur},volume=volume='if({cond},0.12,0)':eval=frame[bp]"]
    mix = ["[m]", "[bp]"]
    gain = {"whoosh": 0.35, "boom": 0.6}            # звука «pop» нет совсем (Тигран 2026-11-28/30)
    for i, (t, name) in enumerate(sfx):
        idx = 5 + len(extra) // 2 + i
        sfx_inputs += ["-i", a(f"{name}.wav")]
        ms = int(t * 1000)
        af.append(f"[{idx}:a]adelay={ms}|{ms},volume={gain[name]}[s{i}]")
        mix.append(f"[s{i}]")
    cover_idx = 5 + len(extra) // 2 + len(sfx)
    vf = vf.replace("{COVER}", str(cover_idx))
    sfx_inputs += ["-loop", "1", "-i", "cover.jpg"]
    af.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,"
              f"loudnorm=I=-14:TP=-1.5:LRA=11[aout]")

    run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-to", str(end), "-i", cfg["src"],
         "-i", cam, "-loop", "1", "-i", a("win_bg.png"), "-loop", "1", "-i", a("win_border.png"),
         "-i", a("intro_fx.mov"), *extra, *sfx_inputs,
         "-filter_complex", vf + ";" + ";".join(af), "-map", "[v]", "-map", "[aout]", "-t", f"{dur:.3f}",
         "-c:v", "libx264", "-preset", "faster", "-crf", "20", "-r", "60",
         "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", cfg["out"]])   # 48 кГц: Instagram не играет 96 кГц (loudnorm повышает частоту)
    fix_loudness(Path(cfg["out"]))
    print("ok:", Path(cfg["out"]).resolve(), f"{dur:.1f}s, слов {len(words)}, запикано {len(bad)}, звуков {len(sfx)}")
    # обязательная перепроверка (правило Тиграна): отчёт check.json + кадры check.jpg
    subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "check_clip.py"), str(Path.cwd())])


if __name__ == "__main__":
    main(sys.argv[1])
