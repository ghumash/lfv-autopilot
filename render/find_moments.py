"""Кандидаты в клипы по сигналам стрима: python -X utf8 find_moments.py <url или файл> [опции]

Сигналы (каждый - z-оценка по окну, потом сумма с весами):
  - громкость: всплески голоса/крика относительно фона стрима (ffmpeg → RMS по 0,5 с);
  - чат: скорость сообщений и «хайп»-слова (LUL, KEKW, 😂, W, no way...) - только YouTube с повтором чата
    (yt-dlp live_chat). Twitch-чат yt-dlp не отдаёт - тогда сигнал пропускается;
  - расшифровка (--transcript, json от скилла transcribe): реакции стримера (no way, bro, oh my god, смех).
Выход: moments.json - топ-N непересекающихся окон: start/end (сек), score, вклад сигналов,
кусок расшифровки, примеры чата и music - сколько раз в окне пометка [music]
(риск Content ID: игровое радио - глушить через mute_music.py). Дальше Claude смотрит кадры и решает, что резать.

Опции: --out moments.json  --top 12  --transcript transcript.json  --from 0 --to 0 (сек, 0 = весь)
       --workdir <папка для audio.*, live_chat.json> (по умолчанию - папка --out)
       --chat <файл .live_chat.json> - готовый чат (если скачан отдельно)
"""
import argparse
import html
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

SR, HOP = 4000, 0.5                      # частота анализа и шаг громкости, с
WIN, STEP = 30.0, 5.0                    # окно кандидата и шаг поиска, с
CHAT_LAG = 6.0                           # чат реагирует позже события
MIN_GAP = 45.0                           # между кандидатами
W_LOUD, W_CHAT, W_HYPE, W_TEXT = 1.0, 1.0, 0.7, 0.6

HYPE = re.compile(r"\b(lul|lol|lmao+|lmfao|kekw|omegalul|icant|💀|😂|🤣|w+|l+|no way|bro+|wtf|nah+|clip it|clip that|"
                  r"pog\w*|holy|ratio|crazy)\b|💀|😂|🤣", re.I)
REACT = re.compile(r"\b(no way|oh my god|oh my gosh|bro+|what+|nah+|yo+|let'?s go+|hell no|are you serious|"
                   r"(ha){2,}|wait|shut up|i'?m (dead|crying|tripping)|why|how)\b"
                   r"|\[(screaming|laughter|laughs|laughing|shouting|yelling)\]", re.I)
MUSIC = re.compile(r"\[music\]|♪", re.I)          # пометка субтитров YouTube: риск Content ID


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def fetch_audio(src: str, work: Path, t0: float, t1: float) -> tuple[Path, bool]:
    """Звук стрима. С --from/--to по ссылке качается только этот кусок (файл начинается с t0).
    Возвращает (путь, обрезан_ли_уже)."""
    if Path(src).exists():
        return Path(src), False
    name = f"audio_{int(t0)}-{int(t1)}" if (t0 or t1) else "audio"
    out = next((p for p in work.glob(f"{name}.*") if not p.name.endswith(".part")), None)
    if not out:
        print("скачиваю звук стрима...", file=sys.stderr)
        cmd = ["yt-dlp", "-q", "--no-warnings", "-f", "ba/worst", "-o", str(work / f"{name}.%(ext)s")]
        if t0 or t1:
            cmd += ["--download-sections", f"*{t0}-{t1 or 'inf'}"]
        run(cmd + [src])
        out = next(p for p in work.glob(f"{name}.*") if not p.name.endswith(".part"))
    return out, bool(t0 or t1)


def fetch_chat(src: str, work: Path) -> Path | None:
    if Path(src).exists() or "youtu" not in src:
        return None
    found = next(work.glob("*.live_chat.json"), None)
    if found:
        return found
    subprocess.run(["yt-dlp", "-q", "--no-warnings", "--skip-download", "--write-subs", "--sub-langs", "live_chat",
                    "-o", str(work / "chat.%(ext)s"), src])
    return next(work.glob("*.live_chat.json"), None)


def loudness(audio: Path, t0: float, t1: float) -> np.ndarray:
    """RMS в дБ на каждые HOP секунд (индекс 0 = t0)."""
    cmd = ["ffmpeg", "-v", "error"] + (["-ss", str(t0)] if t0 else []) + (["-to", str(t1)] if t1 else []) + \
          ["-i", str(audio), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    pcm = np.frombuffer(run(cmd, capture_output=True).stdout, dtype=np.float32)
    n = int(SR * HOP)
    frames = pcm[: len(pcm) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-6)


def parse_chat(path: Path) -> list[tuple[float, str]]:
    msgs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            obj = json.loads(line)
            act = obj["replayChatItemAction"]
            t = int(obj.get("videoOffsetTimeMsec", act.get("videoOffsetTimeMsec"))) / 1000
            if t < 0:                       # сообщения до начала трансляции
                continue
            item = act["actions"][0]["addChatItemAction"]["item"]["liveChatTextMessageRenderer"]
            text = "".join(r.get("text", r.get("emoji", {}).get("shortcuts", [""])[0]) for r in item["message"]["runs"])
            msgs.append((t, text))
        except (KeyError, IndexError, ValueError):
            continue
    return msgs


def zscore(x: np.ndarray) -> np.ndarray:
    if x.size == 0 or x.std() < 1e-9:
        return np.zeros_like(x, dtype=float)
    return (x - np.median(x)) / (x.std() + 1e-9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--out", default="moments.json")
    ap.add_argument("--top", type=int, default=12)
    ap.add_argument("--transcript")
    ap.add_argument("--from", dest="t0", type=float, default=0)
    ap.add_argument("--to", dest="t1", type=float, default=0)
    ap.add_argument("--workdir")
    ap.add_argument("--chat")
    a = ap.parse_args()

    out = Path(a.out).resolve()
    work = Path(a.workdir).resolve() if a.workdir else out.parent
    work.mkdir(parents=True, exist_ok=True)

    audio, cut = fetch_audio(a.src, work, a.t0, a.t1)
    db = loudness(audio, 0, 0) if cut else loudness(audio, a.t0, a.t1)
    dur = len(db) * HOP
    starts = np.arange(0, max(dur - WIN, 0) + 1e-9, STEP)

    # громкость: насколько громкие пики окна выше типичного уровня стрима
    k = int(WIN / HOP)
    loud = np.array([np.percentile(db[int(s / HOP): int(s / HOP) + k], 95) for s in starts])

    # чат
    chat_file = Path(a.chat) if a.chat else fetch_chat(a.src, work)
    chat = parse_chat(chat_file) if chat_file else []
    chat = [(t - a.t0 - CHAT_LAG, m) for t, m in chat if (a.t0 <= t - CHAT_LAG) and (not a.t1 or t - CHAT_LAG < a.t1)]
    ct = np.array([t for t, _ in chat])
    hype_t = np.array([t for t, m in chat if HYPE.search(m)])
    rate = np.array([((ct >= s) & (ct < s + WIN)).sum() for s in starts]) if chat else np.zeros(len(starts))
    hype = np.array([((hype_t >= s) & (hype_t < s + WIN)).sum() for s in starts]) if chat else np.zeros(len(starts))

    # расшифровка
    segs = []
    if a.transcript:
        data = json.loads(Path(a.transcript).read_text(encoding="utf-8"))
        segs = [(s["start"] - a.t0, s["end"] - a.t0, html.unescape(s["text"]).replace(">> ", "")) for s in (data.get("segments", data) if isinstance(data, dict) else data)]
    react = np.array([sum(len(REACT.findall(txt)) for s0, _, txt in segs if s <= s0 < s + WIN) for s in starts]) \
        if segs else np.zeros(len(starts))

    parts = {"loud": W_LOUD * zscore(loud), "chat": W_CHAT * zscore(rate.astype(float)),
             "hype": W_HYPE * zscore(hype.astype(float)), "text": W_TEXT * zscore(react.astype(float))}
    score = sum(parts.values())

    picked = []
    for i in np.argsort(-score):
        s = float(starts[i])
        if all(abs(s - p["start_rel"]) >= MIN_GAP for p in picked):
            picked.append({"start_rel": s, "i": int(i)})
        if len(picked) >= a.top:
            break

    moments = []
    for p in sorted(picked, key=lambda p: -score[p["i"]]):
        s, i = p["start_rel"], p["i"]
        abs_s = a.t0 + s
        moments.append({
            "start": round(abs_s, 1), "end": round(abs_s + WIN, 1),
            "at": f"{int(abs_s // 3600)}:{int(abs_s % 3600 // 60):02d}:{int(abs_s % 60):02d}",
            "score": round(float(score[i]), 2),
            "signals": {k: round(float(v[i]), 2) for k, v in parts.items()},
            "chat_msgs": int(rate[i]), "chat_sample": [m for t, m in chat if s <= t < s + WIN][:8],
            "music": sum(len(MUSIC.findall(txt)) for s0, _, txt in segs if s <= s0 < s + WIN),
            "transcript": " ".join(txt for s0, _, txt in segs if s - 5 <= s0 < s + WIN)[:400],
        })
    result = {"src": a.src, "duration": round(dur, 1), "chat": bool(chat), "transcript": bool(segs), "moments": moments}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ok: {out} - {len(moments)} кандидатов, чат: {'да' if chat else 'нет'}, "
          f"расшифровка: {'да' if segs else 'нет'}, длина {dur / 60:.0f} мин")
    for m in moments[:5]:
        print(f"  {m['at']}  score {m['score']:+.2f}  {m['signals']}")


if __name__ == "__main__":
    main()
