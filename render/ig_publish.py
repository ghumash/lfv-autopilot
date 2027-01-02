"""Выкладка клипа в Instagram Reels (@livefromvice) и Reels страницы Facebook «Live From Vice» через Instagram Graph API (вход через Facebook, системный пользователь).

Запуск (Python из venv %LOCALAPPDATA%/claude-venvs/yt - там requests не нужен, всё на urllib):
  python ig_publish.py check                       # токен и аккаунт
  python ig_publish.py up <папка клипа> [--dry]   # выложить clip.mp4 сейчас, подпись из Документы/instagram/<папка>.txt
  python ig_publish.py queue                       # очередь queue.json: выкладывает то, у чего наступило время (ET)
  python ig_publish.py wait                        # для сторожа instagram.yml: секунды до следующей попытки, -1 - очередь пуста
Сбой ролика (ProcessingFailedError и т.п.) не держит очередь: ролик откладывается с паузой 0.5-12 ч (`ig_retry_at`),
после MAX_FAILS сбоев - в сторону (`ig_skipped`, Доктор сообщит); вернуть в очередь - убрать `ig_skipped` и `ig_fails`.
Общий сбой (токен, лимит запросов Meta, сеть) ролику не засчитывается. Для Facebook то же с приставкой `fb_`.
Instagram API не умеет откладывать публикацию - время держит очередь; `queue` запускает облако (GitHub Actions,
ghumash/lfv-autopilot), локально не запускать - будут дубли. Файл грузится напрямую (resumable upload на rupload.facebook.com); третья попытка - по публичной ссылке на релиз.
Токен - бессрочный токен системного пользователя «LFV Publisher Bot» (бизнес-портфолио Tigran Ghumashyan):
переменная LFV_IG_TOKEN или файл ~/.config/lfv/ig_token.txt (вне git; копия - в Доступы.md).
"""
import argparse
import json
import os
import re
import struct
import sys
import time
import uuid
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import clips_store

IG_USER = "17841429263285122"                      # @livefromvice
API = "https://graph.facebook.com/v21.0"
ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).parent.parent
# В облаке (GitHub Actions, репозиторий ghumash/lfv-autopilot) пути задают переменные окружения:
# LFV_QUEUE - очередь, LFV_CAPTIONS - подписи, LFV_VIDEOS - папка видео <папка>.mp4, LFV_RELEASE - релиз с видео.
QUEUE = Path(os.environ.get("LFV_QUEUE") or "queue.json")
CAPTIONS = Path(os.environ.get("LFV_CAPTIONS") or ROOT / "Документы" / "instagram")
TOKEN_FILE = Path.home() / ".config" / "lfv" / "ig_token.txt"


def token() -> str:
    t = os.environ.get("LFV_IG_TOKEN") or (TOKEN_FILE.read_text(encoding="utf-8").strip() if TOKEN_FILE.exists() else "")
    if not t:
        sys.exit(f"нет токена: LFV_IG_TOKEN или {TOKEN_FILE}")
    return t


def call(method: str, path: str, _token: str | None = None, **params) -> dict:
    params["access_token"] = _token or token()
    data = urllib.parse.urlencode(params).encode()
    url = f"{API}/{path}"
    req = urllib.request.Request(url + ("?" + data.decode() if method == "GET" else ""),
                                 data=None if method == "GET" else data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"API {path}: {e.code} {e.read().decode(errors='replace')[:400]}")


def caption(folder: str) -> str:
    f = CAPTIONS / f"{folder}.txt"
    if f.exists():
        return f.read_text(encoding="utf-8").strip()
    c = json.loads((ROOT / "clips" / folder / "clip.json").read_text(encoding="utf-8"))
    title = c["title"].replace("#GTA6", "").strip()
    return (f"{title}\n\nFollow for daily GTA 6 finds 🎮\n\nCredit: {c['streamer']}\n\n"
            "#gta6 #gtavi #gta6clips #gaming #streamer")


def mp4_duration(clip: Path) -> float:
    """Длина mp4 из заголовка mvhd (без ffprobe: на сервере выкладки ffmpeg не ставим)."""
    data = clip.read_bytes()
    i = data.find(b"mvhd") + 4
    if data[i] == 1:                                      # версия 1: 64-битные времена
        scale, dur = struct.unpack(">IQ", data[i + 20:i + 32])
    else:
        scale, dur = struct.unpack(">II", data[i + 12:i + 20])
    return dur / scale


def cover_offset(clip: Path) -> int:
    """Миллисекунда обложки: make_clip.py ставит cover.jpg в последние 0,1 с клипа - берём кадр за 50 мс до конца."""
    return max(0, int(mp4_duration(clip) * 1000) - 50)


def cover_path(folder: str, yt: bool = False) -> Path | None:
    """Обложка клипа: локально - clips/<папка>/cover.jpg (cover_yt.jpg - для YouTube), в облаке - <папка>[_yt].jpg из релиза."""
    videos = os.environ.get("LFV_VIDEOS")
    if not videos:
        p = ROOT / "clips" / folder / ("cover_yt.jpg" if yt else "cover.jpg")
        return p if p.exists() else None
    p = Path(videos) / f"{folder}{'_yt' if yt else ''}.jpg"
    if not p.exists() and os.environ.get("LFV_RELEASE"):
        clips_store.download(p.name, p)
    return p if p.exists() else None


def cover_url(folder: str) -> str | None:
    """Ссылка на обложку для Instagram (cover_url, важнее thumb_offset): в облаке - файл <папка>.jpg в публичном релизе.
    Кадр по thumb_offset Instagram иногда берёт на 0,1-0,3 с раньше, мимо обложки в конце клипа: 8 из 207 Reels
    8-16.12 вышли с кадром из видео (2026-12-18). Локально ссылки нет - остаётся только thumb_offset."""
    return release_url(f"{folder}.jpg") if cover_path(folder) else None


def release_url(name: str) -> str | None:
    """Публичная ссылка на файл в релизе облачного репозитория (локально - None)."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    tag = clips_store.tag_of(name) if repo and os.environ.get("LFV_RELEASE") else None
    return f"https://github.com/{repo}/releases/download/{tag}/{name}" if tag else None


def fb_thumbnail(video_id: str, folder: str, page: str):
    """Своя обложка у Reels страницы Facebook (POST /{video}/thumbnails)."""
    cover = cover_path(folder)
    if not cover:
        return
    b = uuid.uuid4().hex
    crlf = "\r\n"
    body = (f"--{b}{crlf}Content-Disposition: form-data; name=\"access_token\"{crlf}{crlf}{page}{crlf}"
            f"--{b}{crlf}Content-Disposition: form-data; name=\"is_preferred\"{crlf}{crlf}true{crlf}"
            f"--{b}{crlf}Content-Disposition: form-data; name=\"source\"; filename=\"cover.jpg\"{crlf}"
            f"Content-Type: image/jpeg{crlf}{crlf}").encode() + cover.read_bytes() + f"{crlf}--{b}--{crlf}".encode()
    req = urllib.request.Request(f"{API}/{video_id}/thumbnails", data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    try:
        urllib.request.urlopen(req, timeout=120).read()
    except urllib.error.HTTPError as e:                     # обложка - не повод ронять публикацию
        print("  facebook обложка не встала:", e.code, e.read().decode(errors="replace")[:150])


def clip_path(folder: str) -> Path:
    videos = os.environ.get("LFV_VIDEOS")
    if not videos:
        return ROOT / "clips" / folder / "clip.mp4"
    p = Path(videos) / f"{folder}.mp4"
    if not p.exists() and os.environ.get("LFV_RELEASE"):       # облако: видео лежит в релизе репозитория
        if not clips_store.download(p.name, p):
            raise FileNotFoundError(f"{p.name}: нет в релизах clips")
    return p


def upload(folder: str, dry: bool, no_publish: bool = False) -> str:
    cap = caption(folder)
    if not dry and not no_publish:                          # уже вышел (отметка в очереди потерялась) - не дублировать
        for m in call("GET", f"{IG_USER}/media", fields="caption,permalink", limit="50").get("data", []):
            if (m.get("caption") or "").strip() == cap:
                print("  instagram: уже есть, не дублирую")
                return m.get("permalink") or m["id"]
    clip = clip_path(folder)
    # кадр обложки - всегда по файлу, который уходит в Instagram: длина копии для соцсетей отличается от clip.mp4,
    # и старое thumb_ms из очереди промахивалось мимо обложки (Тигран 2026-11-23: «зачем вышел ролик без обложки»)
    thumb = cover_offset(clip)
    cover = cover_url(folder)
    print(json.dumps({"file": str(clip), "caption": cap, "thumb_offset_ms": thumb, "cover_url": cover},
                     ensure_ascii=False, indent=1))
    if dry:
        return ""
    video_url = release_url(f"{folder}.mp4")
    for attempt in range(3):          # Instagram иногда отвечает ProcessingFailedError (bear, frog) - новый контейнер
        # последняя попытка - по публичной ссылке, Instagram качает сам: 2026-12-18 длинные ролики (48-60 с, 36-45 МБ)
        # прямой загрузкой получали ProcessingFailedError раз за разом, короткие проходили
        by_url = attempt == 2 and video_url
        c = call("POST", f"{IG_USER}/media", media_type="REELS", caption=cap, share_to_feed="true",
                 thumb_offset=str(thumb), **({"video_url": video_url} if by_url else {"upload_type": "resumable"}),
                 **({"cover_url": cover} if cover else {}))
        cid = c["id"]
        if by_url:
            print("  загрузка по ссылке:", video_url)
            break
        uri = c["uri"]
        req = urllib.request.Request(uri, data=clip.read_bytes(), method="POST", headers={
            "Authorization": f"OAuth {token()}", "offset": "0", "file_size": str(clip.stat().st_size)})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                print("  загружено:", r.read().decode()[:200])
            break
        except urllib.error.HTTPError as e:               # текст ошибки Instagram - в лог, иначе не понять причину
            err = f"загрузка файла: {e.code} {e.read().decode(errors='replace')[:300]}"
            print(f"  попытка {attempt + 1}: {err}")
            if attempt == 2:
                raise RuntimeError(err) from e
            time.sleep(30)
    for _ in range(60):                                   # обработка видео у Instagram до ~5 мин
        st = call("GET", cid, fields="status_code,status")
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") == "ERROR":
            sys.exit(f"Instagram не принял видео: {st}")
        time.sleep(5)
    if no_publish:
        print(json.dumps({"ok": True, "container": cid, "status": "FINISHED, не опубликовано (--no-publish)"}))
        return ""
    pub = call("POST", f"{IG_USER}/media_publish", creation_id=cid)
    link = call("GET", pub["id"], fields="permalink").get("permalink", "")
    print(json.dumps({"ok": True, "id": pub["id"], "url": link}, ensure_ascii=False))
    return link or pub["id"]


PAGE_ID = "1532903209898895"                         # страница Facebook «Live From Vice»


def fb_upload(folder: str) -> str:
    """Тот же клип - Reels на странице Facebook (video_reels: start -> загрузка файла -> finish)."""
    page = call("GET", PAGE_ID, fields="access_token")["access_token"]
    cap = caption(folder)
    for v in call("GET", f"{PAGE_ID}/video_reels", _token=page, fields="description,permalink_url", limit="50").get("data", []):
        if (v.get("description") or "").strip() == cap:     # уже вышел (отметка в очереди потерялась) - не дублировать
            print("  facebook: уже есть, не дублирую")
            link = v.get("permalink_url") or v["id"]
            return link if link.startswith("http") else f"https://www.facebook.com{link}"
    clip = clip_path(folder)
    s = call("POST", f"{PAGE_ID}/video_reels", _token=page, upload_phase="start")
    req = urllib.request.Request(s["upload_url"], data=clip.read_bytes(), method="POST", headers={
        "Authorization": f"OAuth {page}", "offset": "0", "file_size": str(clip.stat().st_size)})
    with urllib.request.urlopen(req, timeout=600) as r:
        print("  facebook загружено:", r.read().decode()[:200])
    call("POST", f"{PAGE_ID}/video_reels", _token=page, upload_phase="finish", video_id=s["video_id"],
         video_state="PUBLISHED", description=caption(folder))
    st = {}
    for _ in range(60):                                   # обработка у Facebook до ~5 мин; сразу после finish ролик ещё «не существует»
        time.sleep(5)
        try:
            st = call("GET", s["video_id"], _token=page, fields="status,permalink_url")
        except SystemExit:
            continue
        phase = st.get("status", {}).get("video_status")
        if phase in ("ready", "published") or st.get("status", {}).get("publishing_phase", {}).get("status") == "complete":
            break
        if phase == "error":
            sys.exit(f"Facebook не принял видео: {st}")
    fb_thumbnail(s["video_id"], folder, page)
    link = st.get("permalink_url") or s["video_id"]
    link = link if link.startswith("http") else f"https://www.facebook.com{link}"
    print(json.dumps({"ok": True, "facebook": link}, ensure_ascii=False))
    return link


MAX_FAILS = 8                                        # ~2 суток попыток с растущей паузой, дальше ролик - в сторону
# не вина ролика: токен (190), лимиты запросов Meta (4, 17, 32, 613, 80001/80002), HTTP 429, нет токена
GLOBAL_ERR = re.compile(r'"code":\s*(?:190|4|17|32|613|80001|80002)\b|:\s429\s|нет токена')
UTC_FMT = "%Y-%m-%d %H:%M UTC"


def backoff(fails: int) -> timedelta:
    """Пауза перед повтором ролика: 30 мин, 1 ч, 2 ч ... не больше 12 ч."""
    return timedelta(minutes=min(30 * 2 ** (fails - 1), 12 * 60))


GAP = timedelta(minutes=30)                          # между Reels: догоняем отставание по одному, не пачкой
HOURS = range(9, 24)                                 # ET, те же часы, что у слотов канала


def can_post(q: list, now: datetime) -> bool:
    """Темп: только 9-23 ET и не чаще GAP после прошлого Reels."""
    last = max((datetime.strptime(i["posted"], UTC_FMT).replace(tzinfo=timezone.utc) for i in q if i.get("posted")), default=None)
    return now.astimezone(ET).hour in HOURS and (last is None or now - last >= GAP)


def next_wait(q: list, now: datetime) -> int:
    """Секунды до следующей попытки (шаг 1 мин), -1 - ждать нечего. Нужен запуску-сторожу в instagram.yml: расписание
    GitHub срабатывает раз в 4-8 ч вместо 30 мин, при одном ролике за запуск очередь копилась (2026-12-30..2027-01-02)."""
    ready = []
    for i in q:
        for key, pre in (("url", "ig"), ("fb", "fb")):
            if i.get(key) or i.get(f"{pre}_skipped"):
                continue
            at = datetime.strptime(i["at"], "%Y-%m-%d %H:%M").replace(tzinfo=ET)
            retry = i.get(f"{pre}_retry_at")
            ready.append(max(at, datetime.strptime(retry, UTC_FMT).replace(tzinfo=timezone.utc)) if retry else at)
    if not ready:
        return -1
    t = max(now, min(ready))
    while not can_post(q, t):
        t += timedelta(minutes=1)
    return int((t - now).total_seconds())


def run_queue(now: datetime | None = None):
    """Каждый запуск - не больше одной попытки на площадку (Instagram, Facebook), только то, чему пришло время.
    Сбой ролика не держит очередь: он откладывается (backoff), безнадёжный - в сторону, следующий идёт своим ходом."""
    q = json.loads(QUEUE.read_text(encoding="utf-8"))
    now = now or datetime.now(timezone.utc)
    for key, pre, post in (("url", "ig", upload), ("fb", "fb", fb_upload)):
        for item in q:
            at = datetime.strptime(item["at"], "%Y-%m-%d %H:%M").replace(tzinfo=ET)
            retry = item.get(f"{pre}_retry_at")
            if item.get(key) or item.get(f"{pre}_skipped") or at > now or \
                    (retry and datetime.strptime(retry, UTC_FMT).replace(tzinfo=timezone.utc) > now):
                continue
            try:                                         # сбой одной площадки не останавливает другую
                item[key] = post(item["folder"], False) if key == "url" else post(item["folder"])
                if key == "url":
                    item["posted"] = now.strftime(UTC_FMT)
                for k in ("fails", "retry_at", "error"):
                    item.pop(f"{pre}_{k}", None)
            except (SystemExit, Exception) as e:  # noqa: BLE001 - разбор ниже
                msg = str(e)[:300]
                net = isinstance(e, urllib.error.URLError) and not isinstance(e, urllib.error.HTTPError)
                if net or GLOBAL_ERR.search(msg):
                    print(f"  {pre} {item['folder']}: общий сбой, ролику не засчитан ({msg[:150]}) - повторю в следующий раз")
                else:
                    n = item[f"{pre}_fails"] = item.get(f"{pre}_fails", 0) + 1
                    item[f"{pre}_error"] = msg[:200]
                    item.pop(f"{pre}_retry_at", None)
                    if n >= MAX_FAILS:
                        item[f"{pre}_skipped"] = now.strftime(UTC_FMT)
                        print(f"  {pre} {item['folder']}: {n} сбоев подряд - убираю в сторону ({msg[:150]})")
                    else:
                        item[f"{pre}_retry_at"] = (now + backoff(n)).strftime(UTC_FMT)
                        print(f"  {pre} {item['folder']}: сбой {n}/{MAX_FAILS} ({msg[:150]}) - повтор после {item[f'{pre}_retry_at']}")
            QUEUE.write_text(json.dumps(q, ensure_ascii=False, indent=1), encoding="utf-8")
            break


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "up", "queue", "wait"])
    ap.add_argument("folder", nargs="?")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--no-publish", action="store_true", help="загрузить и дождаться обработки, но не публиковать (тест)")
    a = ap.parse_args()
    if a.cmd == "check":
        print(call("GET", IG_USER, fields="username,name,followers_count,media_count"))
    elif a.cmd == "up":
        upload(a.folder, a.dry, a.no_publish)
    else:
        q, now = json.loads(QUEUE.read_text(encoding="utf-8")), datetime.now(timezone.utc)
        if a.cmd == "wait":
            print(next_wait(q, now))
        elif can_post(q, now):
            run_queue(now)
        else:
            print(f"не сейчас: только 9-23 ET и не чаще раза в {GAP}")


if __name__ == "__main__":
    main()
