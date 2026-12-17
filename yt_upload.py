"""Загрузка клипа на YouTube (Live From Vice) через YouTube Data API v3 с отложенной публикацией.

Запуск (Python из venv %LOCALAPPDATA%/claude-venvs/yt):
  python yt_upload.py auth                          # один раз: вход Google, Тигран жмёт «Разрешить»
  python yt_upload.py slots                         # занятые и свободные слоты на 3 дня вперёд
  python yt_upload.py up <папка клипа> [--at "2026-11-22 14:00"] [--dry]
     --at - время по Нью-Йорку; без --at - ближайший свободный слот из SLOTS_ET.
  python yt_upload.py thumbs                        # поставить новые обложки (cover.jpg) всем роликам, лимит ~10 в сутки
  python yt_upload.py queue                         # очередь upload_queue.json: грузит, пока YouTube пускает
     (Claude запускает сразу после монтажа; на лимите YouTube остаток ждёт следующего запуска); строку в Публикации.md
     обновляет сам, тот же клип ставит в облачную очередь Instagram/Facebook (ig_cloud.py).
Название, описание, хэштеги - из clip.json (title, streamer, platform, source_url) по шаблону Настройки_канала.md.
Файл - clip.mp4 в полном качестве (у API нет предела 10 МБ, как у браузерной загрузки).
Ключ OAuth - ~/.config/lfv/client_secret.json (проект Google Cloud lfv-uploader, только LFV; или LFV_CLIENT_SECRET), токен - ~/.config/lfv/yt_token.json (вне git).
Видео грузится как private с publishAt: в это время YouTube сам открывает доступ. Не для детей, ИИ - нет, категория Gaming.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

CHANNEL_ID = "UCV5_Z5nNHWE362ScK1nQceg"
SCOPES = [                                      # полный доступ к каналу (Тигран 2026-11-22)
    "https://www.googleapis.com/auth/youtube",                       # управление: заголовки, обложки, плейлисты, удаление
    "https://www.googleapis.com/auth/youtube.force-ssl",             # комментарии, субтитры
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",         # удержание, просмотры
    "https://www.googleapis.com/auth/yt-analytics-monetary.readonly",  # доход
]
ET = ZoneInfo("America/New_York")
SLOTS_ET = ["11:00", "14:00", "16:00", "19:00", "22:00"]          # Настройки_канала.md, 5 в день
LEAD = timedelta(hours=3)   # грузим минимум за 3 ч до выхода: YouTube успевает обработать HD (Тигран 2026-11-27)
TOKEN = Path.home() / ".config" / "lfv" / "yt_token.json"
TAGS = ["GTA 6", "GTA VI", "GTA 6 clips", "GTA 6 funny moments", "streamer clips", "Grand Theft Auto 6"]
LINKS = {"twitch": "twitch.tv/{}", "kick": "kick.com/{}", "tiktok": "tiktok.com/@{}", "youtube": "{}", "instagram": "{}"}


def client_secret() -> str:
    p = os.environ.get("LFV_CLIENT_SECRET") or str(Path.home() / ".config" / "lfv" / "client_secret.json")
    if not Path(p).exists():
        sys.exit(f"нет ключа OAuth {p}")
    return p


def service(interactive: bool = True):
    granted = set(json.loads(TOKEN.read_text(encoding="utf-8")).get("scopes") or []) if TOKEN.exists() else set()
    creds = Credentials.from_authorized_user_file(str(TOKEN)) if granted >= set(SCOPES) else None  # прав мало - вход заново
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    if not creds or not creds.valid:
        if not interactive:  # без человека (очередь, облако): браузер некому открыть - не виснуть, а сказать
            sys.exit("нужен вход в YouTube: python yt_upload.py auth (Тигран жмёт «Разрешить»)")
        creds = InstalledAppFlow.from_client_secrets_file(client_secret(), SCOPES).run_local_server(
            port=0, prompt="consent", login_hint="livefromvice@gmail.com",
            open_browser=not os.environ.get("LFV_NO_BROWSER"))  # LFV_NO_BROWSER=1 - только напечатать ссылку входа
    TOKEN.parent.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    me = yt.channels().list(part="id,snippet", mine=True).execute()["items"]
    if not me or me[0]["id"] != CHANNEL_ID:
        sys.exit(f"вошли не в тот канал: {me and me[0]['snippet']['title']} - нужен Live From Vice ({CHANNEL_ID})")
    return yt


def scheduled(yt) -> dict:
    """{время UTC: название} всех ещё не вышедших отложенных роликов канала."""
    uploads = "UU" + CHANNEL_ID[2:]
    ids, token = [], None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50, pageToken=token).execute()
        ids += [i["contentDetails"]["videoId"] for i in r["items"]]
        token = r.get("nextPageToken")
        if not token or len(ids) >= 200:
            break
    out = {}
    for i in range(0, len(ids), 50):
        for v in yt.videos().list(part="status,snippet", id=",".join(ids[i:i + 50])).execute()["items"]:
            at = v["status"].get("publishAt")
            if at:
                out[datetime.fromisoformat(at.replace("Z", "+00:00"))] = v["snippet"]["title"]
    return out


def free_slot(taken: dict, after: datetime) -> datetime:
    day = after.astimezone(ET).date()
    for d in range(30):
        for s in SLOTS_ET:
            h, m = map(int, s.split(":"))
            t = datetime(day.year, day.month, day.day, h, m, tzinfo=ET) + timedelta(days=d)
            if t > after and not any(abs((t - x).total_seconds()) < 600 for x in taken):
                return t
    sys.exit("свободного слота на 30 дней нет")


def meta(folder: Path) -> dict:
    c = json.loads((folder / "clip.json").read_text(encoding="utf-8"))
    name, plat = c["streamer"], c.get("platform", "twitch")
    link = c.get("source_url") or LINKS.get(plat, "{}").format(name.lower().replace(" ", ""))
    who = "Streamer" if plat in ("twitch", "kick") else "Creator"
    tag = "".join(ch for ch in name.title() if ch.isalnum())
    title = c["title"] if "#GTA6" in c["title"] else f"{c['title'][:94].rstrip()} #GTA6"
    desc = (f"{who}: {name} - {link.replace('https://', '').replace('www.', '')}\n"
            f"Clip from their GTA 6 {'stream' if who == 'Streamer' else 'gameplay'}. Full credit to the {who.lower()}.\n\n"
            "Live From Vice - the best GTA 6 streamer moments. New Shorts every day, subscribe!\n\n"
            f"#GTA6 #GTAVI #{tag} #GTA6Clips #Shorts")
    return {"title": title[:100], "description": desc, "tags": TAGS + [name]}


def upload(yt, folder: Path, at: datetime, dry: bool) -> str:
    m = meta(folder)
    body = {"snippet": {**m, "categoryId": "20", "defaultLanguage": "en", "defaultAudioLanguage": "en"},
            "status": {"privacyStatus": "private", "publishAt": at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "selfDeclaredMadeForKids": False, "containsSyntheticMedia": False, "embeddable": True,
                       "license": "youtube"}}
    print(json.dumps({"file": str(folder / "clip.mp4"), **body}, ensure_ascii=False, indent=1))
    if dry:
        return ""
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(str(folder / "clip.mp4"), chunksize=8 << 20, resumable=True))
    resp = None
    while resp is None:
        st, resp = req.next_chunk()
        if st:
            print(f"  {int(st.progress() * 100)}%", flush=True)
    # обложку сразу не ставим: до конца обработки YouTube ставит только горизонтальную, вертикальной в ленте и сетке
    # Shorts нет (2026-12-11: 30 роликов без неё). Ставит cloud_publish.covers() каждый час, когда обработка закончена.
    return resp["id"]


class LimitReached(Exception):
    """Суточный лимит своих обложек YouTube (~10) - дальше не пытаться до завтра."""


THUMBS = Path(__file__).with_name("thumbs_done.json")     # какие обложки (id: хеш cover.jpg) уже стоят на YouTube


def put_cover(yt, vid: str, cover: Path, force: bool = False) -> bool:
    """Своя обложка ролику, вертикальная для Shorts тоже (лента и сетка Shorts в приложении). True - вертикальная стоит.
    С 2026-11-03 thumbnails.set ставит и вертикальную (snippet.thumbnails.shortsAspectRatio, картинка sardefault.jpg),
    но только после обработки видео: поставленная раньше - только горизонтальная (так у семейного канала 2026-12-03 и
    у LFV 2026-12-11). Видео ещё обрабатывается - False, ничего не ставим, следующий запуск догонит."""
    def state():
        v = yt.videos().list(part="snippet,status,processingDetails", id=vid).execute().get("items", [])
        return v[0] if v else None
    v = state()
    proc = (v or {}).get("processingDetails", {}).get("processingStatus")
    up = (v or {}).get("status", {}).get("uploadStatus")
    if not v or (proc != "succeeded" and up != "processed"):   # 4K60 доделывается часами, а ролик уже готов (processed)
        print(f"  {vid}: обработка {proc}, загрузка {up} - обложку позже")
        return False
    if force or "shortsAspectRatio" not in v["snippet"].get("thumbnails", {}):
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(cover), mimetype="image/jpeg")).execute()
        v = state()
    return bool(v) and "shortsAspectRatio" in v["snippet"].get("thumbnails", {})


def set_thumb(yt, vid: str, folder: Path) -> bool:
    """Своя обложка (cover_yt.jpg / cover.jpg): видна в поиске, на странице канала, в подписках и в ленте Shorts.
    Отмечается в thumbs_done.json только когда стоит и вертикальная. Лимит YouTube ~10 в сутки (429) - LimitReached."""
    import hashlib
    import ig_publish
    cover = (next((folder / n for n in ("cover_yt.jpg", "cover.jpg") if (folder / n).exists()), None)
             or ig_publish.cover_path(folder.name, yt=True))                  # облако: из релиза
    if not cover:
        return False
    mark = hashlib.sha1(cover.read_bytes()).hexdigest()[:12]
    done = json.loads(THUMBS.read_text(encoding="utf-8")) if THUMBS.exists() else {}
    if done.get(vid) == mark:
        return True
    try:
        ok = put_cover(yt, vid, cover, force=vid in done)                       # в done другая отметка - обложку меняли
    except Exception as e:  # noqa: BLE001 - лимит обложек: доставит следующий запуск
        print(f"  обложка не встала ({folder.name}): {str(e)[:80]}")
        if "429" in str(e) or "uploadRateLimitExceeded" in str(e) or "RateLimit" in str(e):
            raise LimitReached() from e
        return False
    if not ok:
        print(f"  обложка {folder.name}: YouTube ещё обрабатывает видео - позже")
        return False
    done[vid] = mark
    THUMBS.write_text(json.dumps(done, indent=1), encoding="utf-8")
    return True


QUEUE = Path(__file__).with_name("upload_queue.json")
PUBS = Path(__file__).parent.parent / "Документы" / "Публикации.md"


def mark_published(folder: str, vid: str, at: datetime):
    """Строка клипа в Публикации.md: время и ссылка + статус «запланирован»."""
    lines = PUBS.read_text(encoding="utf-8").splitlines()
    for i, l in enumerate(lines):
        if l.startswith("|") and f"`clips/{folder}/`" in l:
            cells = l.split("|")
            local = at.astimezone(ZoneInfo("Asia/Yerevan"))
            cells[-3] = f" {at.strftime('%d.%m %H:%M')} / {local.strftime('%d.%m %H:%M')} - youtube.com/shorts/{vid} (API) "
            cells[-2] = " 🔵 запланирован "
            lines[i] = "|".join(cells)
    PUBS.write_text("\n".join(lines) + "\n", encoding="utf-8")


def mirror_to_instagram(folder: str, at: datetime):
    """Тот же клип - в облачную очередь Instagram (GitHub, ig_cloud.py) на то же время ET: выход одновременно."""
    import ig_cloud
    try:
        ig_cloud.push(folder, at.astimezone(ET).strftime("%Y-%m-%d %H:%M"))
    except BaseException as e:  # noqa: BLE001 - Instagram не должен ломать загрузку на YouTube
        print(f"внимание: Instagram не поставлен ({folder}): {e} - `ig_cloud.py push {folder} --at ...` вручную")


def run_queue(yt):
    """Грузит по очереди upload_queue.json ([{folder, at?}]); на лимите YouTube - тихо выходит до следующего запуска."""
    q = json.loads(QUEUE.read_text(encoding="utf-8"))
    for item in q:
        if item.get("id"):
            continue
        taken = scheduled(yt)
        now = datetime.now(timezone.utc) + LEAD
        at = datetime.strptime(item["at"], "%Y-%m-%d %H:%M").replace(tzinfo=ET) if item.get("at") else None
        if not at or at < now or any(abs((at - x).total_seconds()) < 600 for x in taken):
            at = free_slot(taken, now)
        try:
            vid = upload(yt, Path(__file__).parent.parent / "clips" / item["folder"], at, False)
        except Exception as e:  # noqa: BLE001 - лимит или сеть: ждём следующего запуска
            if "uploadLimitExceeded" in str(e):
                print("лимит YouTube - жду следующего запуска")
                break
            raise
        item.update(id=vid, at=at.strftime("%Y-%m-%d %H:%M"))
        QUEUE.write_text(json.dumps(q, ensure_ascii=False, indent=1), encoding="utf-8")
        mark_published(item["folder"], vid, at)
        mirror_to_instagram(item["folder"], at)
        print(f"ok: {item['folder']} -> youtube.com/shorts/{vid} на {item['at']} ET")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["auth", "slots", "up", "queue", "thumbs"])
    ap.add_argument("folder", nargs="?")
    ap.add_argument("--at", help="время по Нью-Йорку, 'YYYY-MM-DD HH:MM'")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    yt = service(interactive=a.cmd != "queue")
    if a.cmd == "auth":
        print(f"ok: вход сохранён, канал {CHANNEL_ID}")
        return
    if a.cmd == "queue":
        run_queue(yt)
        return
    if a.cmd == "thumbs":                                 # доставить новые/изменённые обложки всем роликам
        import analytics
        import ig_publish
        res, missing = [], []
        try:
            for vid, f in analytics.yt_folders().items():
                folder = Path(__file__).parent.parent / "clips" / f
                if not any((folder / n).exists() for n in ("cover_yt.jpg", "cover.jpg"))\
                        and not ig_publish.cover_path(f, yt=True):
                    missing.append(f)                      # нет файла обложки - это сбой, а не «пропустить молча»
                    continue
                res.append(set_thumb(yt, vid, folder))
        except LimitReached:
            print("лимит обложек YouTube на сегодня - остальные завтра")
        print(f"обложки: {sum(res)} поставлены/стоят, проверено {len(res)} из {len(analytics.yt_folders())}")
        if missing:
            print("НЕТ ФАЙЛА ОБЛОЖКИ YouTube:", ", ".join(missing))
            health = os.environ.get("LFV_HEALTH_DIR")      # в облаке - запись для доктора (одна в день)
            if health:
                h = Path(health) / f"{datetime.now(timezone.utc):%Y-%m-%d}_thumbs_missing.md"
                h.parent.mkdir(parents=True, exist_ok=True)
                text = "# Сбой: обложки YouTube\n\nВ релизе clips нет <папка>_yt.jpg и <папка>.jpg - обложка не ставится:\n"
                text += "".join(f"- {m}\n" for m in missing)
                text += "\nЧто сделать: залить обложки в релиз clips (в сессии: ig_cloud.py refresh или gh release upload).\n"
                h.write_text(text, encoding="utf-8")
        return
    taken = scheduled(yt)
    now = datetime.now(timezone.utc) + LEAD
    if a.cmd == "slots":
        for t in sorted(taken):
            print(t.astimezone(ET).strftime("%d.%m %H:%M ET"), "-", taken[t])
        print("ближайший свободный:", free_slot(taken, now).strftime("%d.%m %H:%M ET"))
        return
    folder = Path(a.folder).resolve()
    at = datetime.strptime(a.at, "%Y-%m-%d %H:%M").replace(tzinfo=ET) if a.at else free_slot(taken, now)
    vid = upload(yt, folder, at, a.dry)
    if vid:
        mirror_to_instagram(folder.name, at)
        print(json.dumps({"ok": True, "id": vid, "url": f"https://youtube.com/shorts/{vid}",
                          "publish_et": at.strftime("%d.%m %H:%M")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
