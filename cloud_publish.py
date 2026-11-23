"""Публикация смонтированного на сервере клипа (GitHub Actions publish.yml, репозиторий ghumash/lfv-autopilot).

Клип готов к выходу, когда в jobs/<папка>/ есть approved.txt (его ставит Claude после проверки кадров) и
caption.txt (подпись для Instagram/Facebook/TikTok), а в релизе «clips» - <папка>_full.mp4, <папка>.mp4 и обложки.
Скрипт для каждого такого клипа без published.json:
  1) грузит <папка>_full.mp4 на YouTube в ближайший свободный слот (обложка - <папка>_yt.jpg);
  2) ставит тот же клип в очередь Instagram/Facebook (queue.json) на то же время, подпись -> captions/;
  3) дописывает videos.json (для аналитики) и jobs/<папка>/published.json.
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


def publish(yt, folder: str) -> bool:
    job = REPO / "jobs" / folder
    d = download(folder)
    taken = yt_upload.scheduled(yt)
    at = yt_upload.free_slot(taken, datetime.now(timezone.utc) + timedelta(hours=1))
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
        q.append({"folder": folder, "at": at_et, "thumb_ms": max(0, int(dur * 1000) - 150)})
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
    ready = sorted(p.parent.name for p in (REPO / "jobs").glob("*/approved.txt")
                   if not (p.parent / "published.json").exists() and (p.parent / "caption.txt").exists())
    if not ready:
        print("нечего публиковать")
        return
    yt = yt_upload.service(interactive=False)
    for folder in ready:
        if not publish(yt, folder):
            break


if __name__ == "__main__":
    sys.exit(main())
