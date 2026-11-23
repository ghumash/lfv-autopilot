"""Автопоиск находок для Live From Vice (сервер GitHub, scout.yml; на сервере лежит в render/).

Источники - scout/sources.json в репозитории ghumash/lfv-autopilot:
  instagram - Reels авторов (API Business Discovery через токен @livefromvice): только GTA, за 3 дня;
  kick / twitch - записи стримов (VOD) с GTA, в том числе идущий эфир Twitch: каждый запуск - только новая часть
  (не больше 8 ч с конца, seen.json помнит, до какой секунды разобрано): громкие моменты (find_moments.py),
  их расшифровка и кадры. Стримы - главный источник: режем свежее раньше других.
Не повторяемся: scout/seen.json (всё, что уже видели) + ссылки из videos.json и jobs/*/clip.json.
Для каждого нового кандидата - папка scout/<id>/:
  info.json (откуда, лайки, во сколько раз выше обычного у автора), transcript.txt (слова с секундами),
  sheet.jpg (кадр каждую секунду с подписью времени), grid.jpg (кадр с сеткой 100 px - координаты игры и вебки).
Исходник Reels - в релиз «jobs» как <id>.mp4 (рендер берёт его по "src_asset"). Решает Claude (scout_guide.md).
Запуск: python -X utf8 render/scout.py [--ig N] [--vod N]  (из корня репозитория; GH_TOKEN, LFV_IG_TOKEN, GROQ_API_KEY)
"""
import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ig_publish  # noqa: E402
from make_clip import groq_words  # noqa: E402

REPO = Path(".").resolve()
SCOUT = REPO / "scout"
WORK = REPO / "work" / "scout"
GTA = re.compile(r"gta|grand ?theft|vice ?city", re.I)
FRESH = timedelta(days=3)
VOD_FRESH = timedelta(days=2)
CHUNK = 8 * 3600                    # за раз разбираем не больше 8 ч эфира (последние)
MIN_NEW = 20 * 60                   # меньше 20 мин нового - ждём следующего запуска
FONT = ImageFont.truetype(str(HERE / "fonts" / "LuckiestGuy-Regular.ttf"), 28)


def run(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def load(p: Path, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def save(p: Path, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def known_sources() -> set[str]:
    """Ссылки, по которым клип уже есть (опубликован или в работе)."""
    s = set()
    for v in load(REPO / "videos.json", {}).values():
        s.update(filter(None, [v.get("source_url")]))
    for c in REPO.glob("jobs/*/clip.json"):
        j = load(c, {})
        s.update(filter(None, [j.get("source_url"), j.get("src_url")]))
    return s


def duration(f: Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                                capture_output=True, text=True).stdout or 0)


def frames(video: Path, out: Path, times: list[float], label0: float = 0.0, cols: int = 6, w: int = 240):
    """Лист кадров: кадр в каждый момент times (сек файла), подпись - время + label0 (время в VOD)."""
    tiles = []
    tmp = out.with_suffix(".tmp.jpg")
    for t in times:
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                            "-vf", f"scale={w}:-2", str(tmp)])
        if r.returncode or not tmp.exists():
            continue
        im = Image.open(tmp).convert("RGB")
        d = ImageDraw.Draw(im)
        d.text((6, 4), f"{t + label0:.0f}s", font=FONT, fill="white", stroke_width=3, stroke_fill="black")
        tiles.append(im)
        tmp.unlink()
    if not tiles:
        return
    tw, th = tiles[0].size
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * th), "black")
    for i, im in enumerate(tiles):
        sheet.paste(im.resize((tw, th)), ((i % cols) * tw, (i // cols) * th))
    sheet.save(out, quality=82)


def grid(video: Path, out: Path, t: float, size: tuple[int, int] | None = None):
    """Кадр с сеткой 100 px и подписями координат (по нему Claude задаёт cam/game). size - привести к размеру."""
    tmp = out.with_suffix(".tmp.png")
    run("ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1", tmp)
    im = Image.open(tmp).convert("RGB")
    tmp.unlink()
    if size:
        im = im.resize(size)
    d = ImageDraw.Draw(im)
    small = ImageFont.truetype(str(HERE / "fonts" / "LuckiestGuy-Regular.ttf"), 22)
    for x in range(0, im.width, 100):
        d.line([(x, 0), (x, im.height)], fill=(255, 79, 184), width=1)
        d.text((x + 3, 3), str(x), font=small, fill="yellow", stroke_width=2, stroke_fill="black")
    for y in range(0, im.height, 100):
        d.line([(0, y), (im.width, y)], fill=(255, 79, 184), width=1)
        d.text((3, y + 3), str(y), font=small, fill="yellow", stroke_width=2, stroke_fill="black")
    im.save(out, quality=85)


def transcript(audio_src: Path, out: Path, offset: float = 0.0, t0: float = 0.0, t1: float = 0.0) -> str:
    """Слова через Groq -> строки «[сек] текст» (сек + offset - время в VOD)."""
    flac = WORK / "a.flac"
    cut = ["-ss", f"{t0}", "-to", f"{t1}"] if t1 else []
    run("ffmpeg", "-v", "error", "-y", *cut, "-i", audio_src, "-vn", "-ac", "1", "-ar", "16000", flac)
    try:
        words = groq_words(flac)
    except Exception as e:  # noqa: BLE001 - без расшифровки кандидат всё равно смотрится по кадрам
        print(f"  расшифровка не вышла: {e}")
        words = []
    lines, cur, start = [], [], None
    for w in words:
        start = w["start"] if start is None else start
        cur.append(w["word"].strip())
        if len(cur) >= 12 or w["word"].rstrip().endswith((".", "?", "!")):
            lines.append(f"[{start + offset:.1f}] {' '.join(cur)}")
            cur, start = [], None
    if cur:
        lines.append(f"[{start + offset:.1f}] {' '.join(cur)}")
    text = "\n".join(lines) or "(речи нет или расшифровка не вышла)"
    out.write_text(text, encoding="utf-8")
    return text


def upload_asset(path: Path):
    run("gh", "release", "upload", "jobs", path, "--clobber")


# ---------- Instagram ----------
def ig_candidates(handles: list[str], seen: dict, known: set[str]) -> list[dict]:
    now = datetime.now(timezone.utc)
    out = []
    for h in handles:
        try:
            r = ig_publish.call("GET", ig_publish.IG_USER, fields=(
                f"business_discovery.username({h}){{followers_count,media.limit(25)"
                "{id,media_product_type,like_count,comments_count,timestamp,permalink,caption,media_url}}"))
        except BaseException as e:  # noqa: BLE001 - один автор не должен ронять весь поиск
            print(f"instagram {h}: {e}")
            continue
        media = [m for m in r["business_discovery"]["media"]["data"] if m.get("media_product_type") == "REELS"]
        likes = [m.get("like_count") or 0 for m in media]
        med = max(statistics.median(likes) if likes else 1, 1)
        for m in media:
            code = m["permalink"].rstrip("/").split("/")[-1]
            cid = f"ig_{code}"
            ts = datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00"))
            if (cid in seen or now - ts > FRESH or not GTA.search(m.get("caption") or "")
                    or not m.get("media_url") or any(code in k for k in known)):
                continue
            out.append({"id": cid, "kind": "reel", "handle": h, "url": m["permalink"], "media_url": m["media_url"],
                        "caption": (m.get("caption") or "")[:500], "likes": m.get("like_count") or 0,
                        "comments": m.get("comments_count") or 0, "posted": m["timestamp"],
                        "vs_usual": round((m.get("like_count") or 0) / med, 2),
                        "followers": r["business_discovery"].get("followers_count")})
    return sorted(out, key=lambda c: c["vs_usual"], reverse=True)


def prep_reel(c: dict) -> dict:
    d = SCOUT / c["id"]
    d.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    video = WORK / f"{c['id']}.mp4"
    urllib.request.urlretrieve(c.pop("media_url"), video)
    dur = duration(video)
    p = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                   "stream=width,height", "-of", "json", str(video)],
                                  capture_output=True, text=True).stdout)["streams"][0]
    c.update(duration_s=round(dur, 1), size=[p["width"], p["height"]], src_asset=f"{c['id']}.mp4")
    transcript(video, d / "transcript.txt", t1=min(dur, 180))
    step = max(1.0, dur / 48)
    frames(video, d / "sheet.jpg", [i * step for i in range(int(dur / step))], cols=8, w=180)
    grid(video, d / "grid.jpg", min(dur / 3, dur - 0.5))
    upload_asset(video)
    return c


# ---------- стримы (Kick / Twitch) ----------
def vod_part(base: str, hours: float, seen: dict) -> tuple[float, float] | None:
    """Какой кусок эфира разбирать: от разобранного (или последние 8 ч) до конца; None - нового мало."""
    dur = hours * 3600
    until = seen.get(base, {}).get("until", 0) if isinstance(seen.get(base), dict) else 0
    t0 = max(until, dur - CHUNK, 0)
    return (round(t0), round(dur)) if dur - t0 >= MIN_NEW else None


def vod_candidates(src: dict, seen: dict, known: set[str]) -> list[dict]:
    now = datetime.now(timezone.utc)
    out = []
    for ch in src.get("kick", []):
        try:
            req = urllib.request.Request(f"https://kick.com/api/v2/channels/{ch}/videos",
                                         headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            vids = json.load(urllib.request.urlopen(req, timeout=30))
        except Exception as e:  # noqa: BLE001
            print(f"kick {ch}: {e}")
            continue
        for v in vids:
            base = f"kick_{v['video']['uuid'][:8]}"
            ts = datetime.fromisoformat(v["created_at"]).replace(tzinfo=timezone.utc)
            gta = GTA.search(json.dumps(v.get("categories", [])) + v.get("session_title", ""))
            part = vod_part(base, (v.get("duration") or 0) / 3_600_000, seen)
            if not gta or now - ts > VOD_FRESH or not part or v["source"] in known:
                continue
            out.append({"id": f"{base}_{part[0] // 60}m", "base": base, "kind": "vod", "streamer": ch,
                        "platform": "kick", "title": v.get("session_title"), "t0": part[0], "t1": part[1],
                        "url": f"https://kick.com/{ch}/videos/{v['video']['uuid']}", "src_url": v["source"],
                        "posted": v["created_at"], "views": v.get("views")})
    for ch in src.get("twitch", []):
        r = subprocess.run(["yt-dlp", "--flat-playlist", "-J", "--playlist-end", "2",
                            f"https://www.twitch.tv/{ch}/videos?filter=archives&sort=time"], capture_output=True, text=True)
        if r.returncode:
            print(f"twitch {ch}: {r.stderr[-300:]}")
            continue
        for e in json.loads(r.stdout).get("entries", []):
            vid = e["id"].lstrip("v")
            base, url = f"tw_{vid}", f"https://www.twitch.tv/videos/{vid}"
            part = vod_part(base, (e.get("duration") or 0) / 3600, seen)
            if not GTA.search(e.get("title") or "") or not part:
                continue
            out.append({"id": f"{base}_{part[0] // 60}m", "base": base, "kind": "vod", "streamer": ch,
                        "platform": "twitch", "title": e.get("title"), "t0": part[0], "t1": part[1],
                        "url": url, "src_url": url})
            break                                    # у канала - только последний эфир с новым куском
    return out


def prep_vod(c: dict) -> dict:
    """Громкие окна новой части эфира -> по каждому: расшифровка и кадры (720p кусок с запасом 15 с)."""
    d = SCOUT / c["id"]
    w = WORK / c["id"]
    d.mkdir(parents=True, exist_ok=True)
    w.mkdir(parents=True, exist_ok=True)
    t0, t1 = c["t0"], c["t1"]
    run(sys.executable, "-X", "utf8", HERE / "find_moments.py", c["src_url"], "--out", w / "moments.json",
        "--top", "10", "--workdir", w, "--from", t0, "--to", t1)
    moments = load(w / "moments.json", [])
    moments = moments.get("moments", moments) if isinstance(moments, dict) else moments
    audio = next(p for p in w.glob("audio*") if not p.name.endswith(".part") and p.suffix != ".json")
    c["windows"] = []
    for i, m in enumerate(moments, 1):
        s0, e0 = max(0, m["start"] - 15), m["end"] + 15
        sec = w / f"w{i}.mp4"
        r = subprocess.run(["yt-dlp", "-q", "--no-warnings", "-f", "b[height<=720]/bv[height<=720]+ba/worst",
                            "--download-sections", f"*{s0:.0f}-{e0:.0f}", "-o", str(sec), c["src_url"]])
        if r.returncode or not sec.exists():
            continue
        text = transcript(audio, d / f"w{i}.txt", offset=s0, t0=s0 - t0, t1=e0 - t0)   # звук начинается с t0
        frames(sec, d / f"w{i}.jpg", [t for t in range(0, int(e0 - s0), 2)], label0=s0, cols=6, w=320)
        if not (d / "grid.jpg").exists():
            grid(sec, d / "grid.jpg", 5, size=(1920, 1080))
        c["windows"].append({"n": i, "start": round(s0, 1), "end": round(e0, 1), "score": m.get("score"),
                             "music": m.get("music"), "sheet": f"w{i}.jpg", "text": f"w{i}.txt",
                             "first_words": text[:160]})
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ig", type=int, default=4, help="сколько новых Reels подготовить за запуск")
    ap.add_argument("--vod", type=int, default=2, help="сколько эфиров (новых кусков) разобрать за запуск")
    a = ap.parse_args()
    src = load(SCOUT / "sources.json", {})
    seen = load(SCOUT / "seen.json", {})
    index = load(SCOUT / "index.json", {})
    known = known_sources()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    todo = ig_candidates(src.get("instagram", []), seen, known)[:a.ig] + vod_candidates(src, seen, known)[:a.vod]
    print(f"новых кандидатов: {len(todo)}")
    for c in todo:
        print(f"- {c['id']} {c.get('handle') or c.get('streamer')} {c['url']}")
        try:
            c = prep_reel(c) if c["kind"] == "reel" else prep_vod(c)
            c["status"] = "new"
        except Exception as e:  # noqa: BLE001
            print(f"  не вышло: {e}")
            c = {**{k: v for k, v in c.items() if k != "media_url"}, "status": "error", "error": str(e)[:300]}
        c["found"] = now
        save(SCOUT / c["id"] / "info.json", c)
        index[c["id"]] = {"status": c["status"], "found": now, "url": c["url"]}
        seen[c["id"]] = now
        if c.get("base"):                            # эфир: запомнить, до какой секунды разобран
            seen[c["base"]] = {"until": c["t1"], "at": now}
        shutil.rmtree(WORK / c["id"], ignore_errors=True)
        (WORK / f"{c['id']}.mp4").unlink(missing_ok=True)
    save(SCOUT / "seen.json", seen)
    save(SCOUT / "index.json", index)


if __name__ == "__main__":
    main()
