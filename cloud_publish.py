"""Публикация смонтированного на сервере клипа (GitHub Actions publish.yml, репозиторий ghumash/lfv-autopilot).

Клип готов к выходу, когда в jobs/<папка>/ есть approved.txt (его ставит Claude после проверки кадров) и
caption.txt (подпись для Instagram/Facebook/TikTok), а в релизе «clips» - <папка>_full.mp4, <папка>.mp4 и обложки.
Скрипт для каждого такого клипа без published.json:
  1) грузит <папка>_full.mp4 на YouTube на ближайший свободный час 9-23 ET (fast_slot, не ждёт сетку 5 слотов;
     обложка - <папка>_yt.jpg);
  2) ставит тот же клип в очередь Instagram/Facebook (queue.json) на то же время, подпись -> captions/;
  3) дописывает videos.json (для аналитики) и jobs/<папка>/published.json.
Ровно, без рывков (Тигран 2026-11-28: «YouTube любит стабильность»): за запуск - не больше одного клипа, между загрузками
не меньше GAP, за сутки не больше DAY_CAP (суточный лимит канала ~10 - запас, чтобы не упираться и расписание не пустело).
Очередь - сначала самые свежие одобренные (больший номер папки). Выход - не раньше чем через LEAD (3 ч, HD успевает).
На суточном лимите загрузок YouTube тихо останавливается - следующий час будильник запустит снова.
Запуск: python cloud_publish.py (из корня репозитория, окружение как в publish.yml).
"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ig_publish
import yt_upload

REPO = Path(".").resolve()
WORK = REPO / "work"


def download(folder: str) -> Path:
    d = WORK / folder
    d.mkdir(parents=True, exist_ok=True)
    for name, target in ((f"{folder}_full.mp4", "clip.mp4"), (f"{folder}_yt.jpg", "cover_yt.jpg"), (f"{folder}.jpg", "cover.jpg")):
        if not (d / target).exists():
            subprocess.run(["gh", "release", "download", "clips", "-p", name, "-O", str(d / target)], check=True)
    for f in ("clip.json", "words.json"):
        if (REPO / "jobs" / folder / f).exists():
            (d / f).write_bytes((REPO / "jobs" / folder / f).read_bytes())
    return d


FAST_HOURS_ET = range(9, 24)          # свежая находка выходит в ближайший час с 9:00 до 23:00 по Нью-Йорку
DAY_CAP = 8                           # загрузок за 24 ч (канал упирается в ~10)
GAP = timedelta(hours=2, minutes=30)  # между загрузками: 8 в сутки ровно


def fast_slot(taken: dict) -> datetime:
    """Тигран 2026-11-25: актуальное - в тот же вечер, а не через 2 дня после очереди старых клипов.
    Ближайший целый час (не раньше чем через LEAD = 3 ч), в который не выходит другой ролик (±25 мин); ночью - с 9:00 ET.
    Сетка 5 слотов в день (yt_upload.SLOTS_ET) - только для клипов, сделанных на компьютере."""
    t = (datetime.now(timezone.utc) + yt_upload.LEAD).astimezone(yt_upload.ET)
    t = t.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    for _ in range(72):
        if t.hour in FAST_HOURS_ET and not any(abs((t - x).total_seconds()) < 1500 for x in taken):
            return t
        t += timedelta(hours=1)
    return yt_upload.free_slot(taken, datetime.now(timezone.utc) + timedelta(hours=1))


def already_uploaded(yt, title: str):
    """Ролик с этим названием уже среди 50 последних загрузок канала -> (id, время выхода), иначе None.
    Защита от дубля (2026-12-02, gta6_112_skyline): прошлый запуск загрузил ролик, но git push проиграл гонку и
    published.json не сохранился - следующий запуск загрузил тот же ролик второй раз."""
    ch = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
    up = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = yt.playlistItems().list(part="contentDetails", playlistId=up, maxResults=50).execute().get("items", [])
    ids = [i["contentDetails"]["videoId"] for i in items]
    for v in yt.videos().list(part="snippet,status", id=",".join(ids)).execute().get("items", []) if ids else []:
        if v["snippet"]["title"] == title:
            t = v["status"].get("publishAt") or v["snippet"]["publishedAt"]
            return v["id"], datetime.fromisoformat(t.replace("Z", "+00:00"))
    return None


def publish(yt, folder: str) -> bool:
    job = REPO / "jobs" / folder
    d = download(folder)
    found = already_uploaded(yt, yt_upload.meta(d)["title"])
    if found:
        vid, at = found
        print(f"{folder}: уже на YouTube ({vid}) - не гружу второй раз, только записываю итог")
    else:
        at = fast_slot(yt_upload.scheduled(yt))
        try:
            vid = yt_upload.upload(yt, d, at, False)
        except Exception as e:  # noqa: BLE001
            if "uploadLimitExceeded" in str(e):
                print("лимит загрузок YouTube - следующий запуск")
                return False
            raise
    at_et = at.astimezone(yt_upload.ET).strftime("%Y-%m-%d %H:%M")
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(d / "clip.mp4")], capture_output=True, text=True).stdout)
    q = json.loads((REPO / "queue.json").read_text(encoding="utf-8"))
    if not any(i["folder"] == folder for i in q):
        q.append({"folder": folder, "at": at_et})
        q.sort(key=lambda i: i["at"])
        (REPO / "queue.json").write_text(json.dumps(q, ensure_ascii=False, indent=1), encoding="utf-8")
    (REPO / "captions").mkdir(exist_ok=True)
    (REPO / "captions" / f"{folder}.txt").write_text((job / "caption.txt").read_text(encoding="utf-8"), encoding="utf-8")
    c = json.loads((job / "clip.json").read_text(encoding="utf-8"))
    meta = json.loads((REPO / "videos.json").read_text(encoding="utf-8")) if (REPO / "videos.json").exists() else {}
    meta[folder] = {"yt": vid, "streamer": c.get("streamer"), "hook": (c.get("hook") or "").replace("*", ""),
                    "duration_s": round(dur, 1), "source_url": c.get("source_url")}
    (REPO / "videos.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    (job / "published.json").write_text(json.dumps({"youtube": vid, "at_et": at_et, "title": c.get("title"),
                                                    "uploaded": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                                                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ok: {folder} -> youtube.com/shorts/{vid} и очередь Instagram/Facebook на {at_et} ET")
    return True


def main():
    ready = sorted((p.parent.name for p in (REPO / "jobs").glob("*/approved.txt")
                    if not (p.parent / "published.json").exists() and (p.parent / "caption.txt").exists()),
                   key=lambda f: int(f.split("_")[1]) if f.split("_")[1:2] and f.split("_")[1].isdigit() else 0, reverse=True)
    if not ready:
        print("нечего публиковать")
        return
    now = datetime.now(timezone.utc)
    done = []
    for pj in (REPO / "jobs").glob("*/published.json"):
        up = json.loads(pj.read_text(encoding="utf-8")).get("uploaded")
        if up:
            done.append(datetime.fromisoformat(up))
    day = [d for d in done if now - d < timedelta(hours=24)]
    if len(day) >= DAY_CAP:
        print(f"за сутки уже {len(day)} загрузок (потолок {DAY_CAP}) - ждём; в очереди {len(ready)}")
        return
    if done and now - max(done) < GAP:
        print(f"последняя загрузка {(now - max(done)).seconds // 60} мин назад (интервал {GAP}) - ждём; в очереди {len(ready)}")
        return
    yt = yt_upload.service(interactive=False)
    publish(yt, ready[0])
    print(f"в очереди осталось {len(ready) - 1}")


if __name__ == "__main__":
    sys.exit(main())
