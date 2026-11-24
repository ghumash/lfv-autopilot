"""Сбор аналитики Live From Vice: YouTube (Analytics API) + Instagram (Graph API insights) по каждому клипу.

  python analytics.py            # снимок на сегодня -> Документы/Аналитика/данные/<дата>.json + Сводка.md
Каждый день запускается в облаке (GitHub Actions `analytics`, репозиторий ghumash/lfv-autopilot); выводы - еженедельный
разбор облачного Claude (скиллы yt-audit, yt-retention, ig-audit), см. Документы/Аналитика/README.md.
Python - venv %LOCALAPPDATA%/claude-venvs/yt (google-api-python-client).
"""
import json
import os
import re
import statistics
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

import ig_publish
import yt_upload

ROOT = Path(__file__).parent.parent
# В облаке (GitHub Actions, ghumash/lfv-autopilot): LFV_ANALYTICS_OUT - куда писать, LFV_META - videos.json
# (папка клипа -> id YouTube, стример, хук, длина; пишет ig_cloud.py), LFV_QUEUE - очередь Instagram.
OUT = Path(os.environ.get("LFV_ANALYTICS_OUT") or ROOT / "Документы" / "Аналитика")
META = json.loads(Path(os.environ["LFV_META"]).read_text(encoding="utf-8")) if os.environ.get("LFV_META") else None
START = "2026-11-18"                                   # канал создан
YT_METRICS = "views,engagedViews,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,comments,shares,subscribersGained"
IG_METRICS = "reach,views,likes,comments,saved,shares,total_interactions,ig_reels_avg_watch_time,ig_reels_video_view_total_time"


def clip_meta(folder: str) -> dict:
    if META is not None:
        m = META.get(folder, {})
        return {k: m.get(k) for k in ("streamer", "hook", "duration_s")}
    f = ROOT / "clips" / folder / "clip.json"
    if not f.exists():
        return {}
    c = json.loads(f.read_text(encoding="utf-8"))
    dur = None
    mp4 = f.with_name("clip.mp4")
    if mp4.exists():
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(mp4)],
                             capture_output=True, text=True).stdout.strip()
        dur = round(float(out), 1) if out else None
    return {"streamer": c.get("streamer"), "hook": (c.get("hook") or "").replace("*", ""), "duration_s": dur}


def yt_folders() -> dict:
    """video id -> папка клипа, из Публикации.md (ссылки youtube.com/shorts/<id>) или videos.json в облаке."""
    if META is not None:
        return {m["yt"]: f for f, m in META.items() if m.get("yt")}
    m = {}
    for line in (ROOT / "Документы" / "Публикации.md").read_text(encoding="utf-8").splitlines():
        f, v = re.search(r"`clips/([^/`]+)/`", line), re.findall(r"shorts/([\w-]{11})", line)
        if f and v:
            m[v[-1]] = f.group(1)                  # последняя ссылка - наш ролик (первая бывает исходником)
    return m


def youtube() -> list:
    yt_upload.service(interactive=False)             # проверка входа и канала
    creds = Credentials.from_authorized_user_file(str(yt_upload.TOKEN))
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    ya = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)
    today = date.today().isoformat()
    folders = yt_folders()
    try:
        r = ya.reports().query(ids="channel==MINE", startDate=START, endDate=today, metrics=YT_METRICS,
                               dimensions="video", sort="-views", maxResults=200).execute()
    except Exception:                                 # engagedViews есть не везде - без него
        r = ya.reports().query(ids="channel==MINE", startDate=START, endDate=today,
                               metrics=YT_METRICS.replace("engagedViews,", ""), dimensions="video",
                               sort="-views", maxResults=200).execute()
    cols = [c["name"] for c in r["columnHeaders"]]
    rows = {row[0]: dict(zip(cols, row)) for row in r.get("rows", [])}
    ids = list(folders)
    info = {}
    for i in range(0, len(ids), 50):                   # публичные счётчики и статус - Data API
        for v in yt.videos().list(part="snippet,statistics,status", id=",".join(ids[i:i + 50])).execute()["items"]:
            info[v["id"]] = v
    out = []
    for vid, folder in folders.items():
        v = info.get(vid)
        if not v:
            continue
        published = v["status"].get("publishAt") or v["snippet"]["publishedAt"]
        if v["status"]["privacyStatus"] != "public":
            continue                                   # ещё не вышел
        a = rows.get(vid, {})
        item = {"platform": "youtube", "folder": folder, "id": vid, "title": v["snippet"]["title"],
                "published": published, "views_public": int(v["statistics"].get("viewCount", 0)),
                **{k: a[k] for k in cols if k != "video" and k in a}, **clip_meta(folder)}
        try:                                           # кривая удержания (есть, когда просмотров достаточно)
            ret = ya.reports().query(ids="channel==MINE", startDate=START, endDate=today,
                                     metrics="audienceWatchRatio,relativeRetentionPerformance",
                                     dimensions="elapsedVideoTimeRatio", filters=f"video=={vid}").execute()
            pts = ret.get("rows") or []
            if pts:
                item["retention"] = [[round(p[0], 2), round(p[1], 3)] for p in pts]
                item["retention_relative"] = round(statistics.mean(p[2] for p in pts), 3)
        except Exception:
            pass
        out.append(item)
    return out


def instagram() -> tuple:
    acc = ig_publish.call("GET", ig_publish.IG_USER, fields="followers_count,media_count")
    if os.environ.get("LFV_QUEUE"):
        q = json.loads(Path(os.environ["LFV_QUEUE"]).read_text(encoding="utf-8"))
    else:
        import ig_cloud                                # очередь Instagram живёт в облаке (GitHub)
        q = ig_cloud.queue()
    by_url = {i["url"].rstrip("/"): i["folder"] for i in q if i.get("url")}
    media = ig_publish.call("GET", f"{ig_publish.IG_USER}/media",
                            fields="id,permalink,timestamp,media_product_type,like_count,comments_count", limit="100")
    out = []
    for m in media.get("data", []):
        item = {"platform": "instagram", "folder": by_url.get(m["permalink"].rstrip("/")), "id": m["id"],
                "url": m["permalink"], "published": m["timestamp"]}
        try:
            ins = ig_publish.call("GET", f"{m['id']}/insights", metric=IG_METRICS)
            item.update({d["name"]: d["values"][0]["value"] for d in ins.get("data", [])})
        except SystemExit as e:                        # ig_publish.call выходит при ошибке API - не валим весь сбор
            item["insights_error"] = str(e)[:200]
        if item["folder"]:
            item.update(clip_meta(item["folder"]))
        out.append(item)
    return acc, out


def summary(snap: dict) -> str:
    lines = [f"# Сводка аналитики - {snap['date']}", "",
             "Собирает `pipeline/analytics.py` (облако, раз в день). Выводы - `Выводы.md`.", ""]
    yt = sorted(snap["youtube"], key=lambda x: -x["views_public"])
    if yt:
        med = statistics.median([x["views_public"] for x in yt]) or 1
        lines += ["## YouTube", "", "| Клип | Стример | Длина, с | Просмотры | ×медиана | Досмотр, %* | Ср. время, с* | Лайки* | Репосты* | Подписки* |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for x in yt:
            lines.append(f"| {x['folder']} | {x.get('streamer') or ''} | {x.get('duration_s') or ''} | {x['views_public']} | "
                         f"{x['views_public'] / med:.1f} | {x.get('averageViewPercentage', '')} | {x.get('averageViewDuration', '')} | "
                         f"{x.get('likes', '')} | {x.get('shares', '')} | {x.get('subscribersGained', '')} |")
    lines += ["", "*Из YouTube Analytics - отстаёт на 1-2 дня; просмотры - публичный счётчик."]
    ig = snap["instagram"]
    lines += ["", f"## Instagram (подписчиков: {snap['instagram_account'].get('followers_count')})", ""]
    if ig:
        lines += ["| Клип | Охват | Просмотры | Ср. просмотр, с | Лайки | Сохранения | Пересылки |", "|---|---|---|---|---|---|---|"]
        for x in sorted(ig, key=lambda x: -(x.get("views") or 0)):
            avg = x.get("ig_reels_avg_watch_time")
            lines.append(f"| {x.get('folder') or x['url']} | {x.get('reach', '')} | {x.get('views', '')} | "
                         f"{round(avg / 1000, 1) if avg else ''} | {x.get('likes', '')} | {x.get('saved', '')} | {x.get('shares', '')} |")
    return "\n".join(lines) + "\n"


def accounts() -> dict:
    """Итоги каналов для ежедневного отчёта: подписчики и просмотры YouTube, подписчики страницы Facebook и её Reels."""
    creds = Credentials.from_authorized_user_file(str(yt_upload.TOKEN))
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    st = yt.channels().list(part="statistics", id=yt_upload.CHANNEL_ID).execute()["items"][0]["statistics"]
    out = {"youtube": {k: int(st.get(k, 0)) for k in ("subscriberCount", "viewCount", "videoCount")}}
    try:
        page = ig_publish.call("GET", ig_publish.PAGE_ID, fields="access_token,fan_count,followers_count")
        reels = ig_publish.call("GET", f"{ig_publish.PAGE_ID}/video_reels", _token=page["access_token"],
                                fields="id,created_time,permalink_url,views,likes.summary(true).limit(0)",
                                limit="100").get("data", [])
        out["facebook"] = {"followers_count": page.get("followers_count"), "fan_count": page.get("fan_count"),
                           "reels": [{"id": r["id"], "url": "https://www.facebook.com" + (r.get("permalink_url") or ""),
                                      "published": r.get("created_time"), "views": r.get("views"),
                                      "likes": (r.get("likes") or {}).get("summary", {}).get("total_count")}
                                     for r in reels]}
    except SystemExit as e:                            # Facebook не должен ронять сбор
        out["facebook"] = {"error": str(e)[:200]}
    return out


def main():
    snap = {"date": date.today().isoformat(), "collected": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    snap["accounts"] = accounts()
    snap["youtube"] = youtube()
    snap["instagram_account"], snap["instagram"] = instagram()
    (OUT / "данные").mkdir(parents=True, exist_ok=True)
    (OUT / "данные" / f"{snap['date']}.json").write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "Сводка.md").write_text(summary(snap), encoding="utf-8")
    print(f"ok: YouTube {len(snap['youtube'])} клипов, Instagram {len(snap['instagram'])} Reels -> {OUT / 'Сводка.md'}")


if __name__ == "__main__":
    main()
