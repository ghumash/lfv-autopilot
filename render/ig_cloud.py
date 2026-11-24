"""Облачная очередь Instagram: репозиторий ghumash/lfv-autopilot (закрытый), GitHub Actions выкладывает Reels
по расписанию - компьютер Тиграна для этого не нужен.

  python ig_cloud.py push <папка> --at "YYYY-MM-DD HH:MM"   # видео -> релиз «clips», подпись и время -> очередь
  python ig_cloud.py status                                 # очередь в облаке
  python ig_cloud.py refresh                                # перезалить видео и обложки невышедших
  python ig_cloud.py render <папка>                       # монтаж клипа на сервере GitHub
  python ig_cloud.py sync                                   # обновить ig_publish.py и сценарий в репозитории
Локальная копия репозитория - %LOCALAPPDATA%/claude-tools/lfv-autopilot. Вход - GitHub CLI (`gh auth login`).
"""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import ig_publish

REPO = "ghumash/lfv-autopilot"
RELEASE = "clips"
HERE = Path(__file__).parent
ROOT = HERE.parent
CLONE = Path(os.environ.get("LOCALAPPDATA", ".")) / "claude-tools" / "lfv-autopilot"
GH = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"


def run(*cmd, cwd=None) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8").stdout


def clone() -> Path:
    if (CLONE / ".git").exists():
        run("git", "pull", "--rebase", "-q", cwd=CLONE)
    else:
        CLONE.parent.mkdir(parents=True, exist_ok=True)
        run(GH, "repo", "clone", REPO, str(CLONE))
    return CLONE


def queue() -> list:
    f = clone() / "queue.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def save(q: list, message: str):
    q.sort(key=lambda i: i["at"])
    (CLONE / "queue.json").write_text(json.dumps(q, ensure_ascii=False, indent=1), encoding="utf-8")
    run("git", "add", "-A", cwd=CLONE)
    if run("git", "status", "--porcelain", cwd=CLONE).strip():
        run("git", "commit", "-q", "-m", message, cwd=CLONE)
        for attempt in range(5):                              # облако (робот, будильник) тоже пишет в репозиторий
            try:
                run("git", "pull", "--rebase", "-q", cwd=CLONE)
                run("git", "push", "-q", cwd=CLONE)
                break
            except subprocess.CalledProcessError:
                subprocess.run(["git", "rebase", "--abort"], cwd=CLONE, capture_output=True)
                if attempt == 4:
                    raise
                time.sleep(5)
                # облако успело изменить очередь: берём его версию и заново применяем свою правку
                run("git", "fetch", "-q", cwd=CLONE)
                run("git", "reset", "-q", "--hard", "origin/main", cwd=CLONE)
                fresh = json.loads((CLONE / "queue.json").read_text(encoding="utf-8"))
                mine = {i["folder"]: i for i in q}
                merged = [mine.pop(i["folder"], i) if not (i.get("url") or i.get("fb")) else {**mine.pop(i["folder"], {}), **i}
                          for i in fresh] + list(mine.values())
                merged.sort(key=lambda i: i["at"])
                (CLONE / "queue.json").write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
                run("git", "add", "-A", cwd=CLONE)
                run("git", "commit", "-q", "-m", message, cwd=CLONE)


def videos_meta() -> dict:
    """videos.json для облачной аналитики: папка клипа -> id YouTube, стример, хук, длина."""
    import analytics
    return {f: {"yt": vid, **analytics.clip_meta(f)} for vid, f in analytics.yt_folders().items()}


SYNC_STATE = HERE / "cloud" / "sync_state.json"   # отпечатки файлов на момент прошлой синхронизации


def sync_pairs() -> list[tuple[Path, Path]]:
    """(файл на компьютере, файл в облаке). Облачный Claude (разбор, доктор) правит облачную копию - она приезжает сюда."""
    render = CLONE / "render"
    pairs = [(HERE / f, CLONE / f) for f in ("ig_publish.py", "yt_upload.py", "analytics.py", "cloud_publish.py")]
    pairs += [(f, CLONE / ".github" / "workflows" / f.name) for f in sorted((HERE / "cloud").glob("*.yml"))]
    pairs += [(HERE / f, render / f) for f in ("make_clip.py", "check_clip.py", "cutout_cam.py", "mute_music.py",
                                               "make_cover.py", "make_intro_fx.py", "ig_cloud.py", "ig_publish.py",
                                               "scout.py", "find_moments.py", "vertical_to_wide.py")]
    pairs += [(HERE / "cloud" / "render_requirements.txt", render / "requirements.txt"),
              (HERE / "cloud" / "scout_guide.md", CLONE / "docs" / "scout_guide.md"),
              (HERE / "cloud" / "scout_sources.json", CLONE / "scout" / "sources.json")]
    pairs += [(ROOT / "Документы" / f, CLONE / "docs" / f) for f in ("Формат_клипа.md", "Стиль_канала.md")]
    return pairs


def sync_two_way():
    """Каждый файл - в ту сторону, где он менялся с прошлой синхронизации. Менялся с обеих сторон - не трогаем, говорим."""
    import hashlib
    sha = lambda p: hashlib.sha1(p.read_bytes()).hexdigest() if p.exists() else None  # noqa: E731
    state = json.loads(SYNC_STATE.read_text(encoding="utf-8")) if SYNC_STATE.exists() else {}
    conflicts = []
    for local, cloud in sync_pairs():
        key = cloud.relative_to(CLONE).as_posix()
        l, c, s = sha(local), sha(cloud), state.get(key)
        if l == c:
            pass
        elif c is None or c == s or (s is None and l is not None):     # облако не меняли -> отсюда туда
            cloud.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(local, cloud)
        elif l == s or l is None:                                       # здесь не меняли -> из облака сюда
            shutil.copy2(cloud, local)
            print(f"из облака: {key} -> {local.relative_to(ROOT)}")
        else:
            conflicts.append(key)
            continue
        state[key] = sha(local)
    SYNC_STATE.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    if conflicts:
        print("ВНИМАНИЕ: изменены и здесь, и в облаке - свести вручную:", ", ".join(conflicts))


def pull_reports():
    """Отчёты облака -> Документы/Аналитика (только оттуда сюда): сводка, снимки по дням, разборы по понедельникам."""
    an = ROOT / "Документы" / "Аналитика"
    for src, dst in ((CLONE / "analytics" / "Сводка.md", an / "Сводка.md"),):
        if src.exists():
            shutil.copy2(src, dst)
    for folder, target in ((CLONE / "analytics" / "данные", an / "данные"), (CLONE / "reviews", an / "Разборы")):
        target.mkdir(parents=True, exist_ok=True)
        for f in folder.glob("*"):
            if not (target / f.name).exists() or f.read_bytes() != (target / f.name).read_bytes():
                shutil.copy2(f, target / f.name)


def sync_code():
    """Код, правила и сценарии Actions - в обе стороны (sync_two_way), плюс шрифты, звуки, videos.json, подписи."""
    if not (CLONE / "thumbs_done.json").exists() and (HERE / "thumbs_done.json").exists():
        shutil.copy2(HERE / "thumbs_done.json", CLONE / "thumbs_done.json")   # дальше ведёт облако
    sync_two_way()
    pull_reports()
    render = CLONE / "render"
    (render / "fonts").mkdir(parents=True, exist_ok=True)
    (render / "assets").mkdir(parents=True, exist_ok=True)
    for f in (HERE / "fonts").glob("*"):
        shutil.copy2(f, render / "fonts" / f.name)
    for f in ("whoosh.wav", "pop.wav", "boom.wav", "intro_src.mov", "win_bg.png", "win_border.png"):
        if (HERE / "assets" / f).exists():
            shutil.copy2(HERE / "assets" / f, render / "assets" / f)
    vj = CLONE / "videos.json"                                # дописываем, не затираем: облако само добавляет новые
    meta = json.loads(vj.read_text(encoding="utf-8")) if vj.exists() else {}
    for f, m in videos_meta().items():
        meta[f] = {**meta.get(f, {}), **m}
    vj.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    (CLONE / "captions").mkdir(exist_ok=True)                 # подпись каждого ролика очереди - иначе облако падает
    q = json.loads((CLONE / "queue.json").read_text(encoding="utf-8")) if (CLONE / "queue.json").exists() else []
    for i in q:
        cap = ig_publish.CAPTIONS / f"{i['folder']}.txt"
        if cap.exists():
            shutil.copy2(cap, CLONE / "captions" / cap.name)


def social_copy(clip: Path, out: Path):
    """Копия для Instagram/Facebook/TikTok по их спецификации: H.264 High 4.1, 30 к/с, ключевой кадр раз в 2 с,
    звук AAC 48 кГц (96 кГц Instagram показывает картинкой со звуком - Тигран 2026-11-22)."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-c:v", "libx264", "-profile:v", "high", "-level", "4.1",
                    "-pix_fmt", "yuv420p", "-r", "30", "-g", "60", "-keyint_min", "60", "-sc_threshold", "0",
                    "-b:v", "6M", "-maxrate", "8M", "-bufsize", "12M", "-c:a", "aac", "-ar", "48000", "-ac", "2",
                    "-b:a", "160k", "-movflags", "+faststart", str(out)], check=True)


def push(folder: str, at: str, q: list | None = None, commit: bool = True) -> list:
    q = queue() if q is None else q
    if any(i["folder"] == folder for i in q):
        print(f"уже в очереди: {folder}")
        return q
    clip = ROOT / "clips" / folder / "clip.mp4"
    cap = ig_publish.CAPTIONS / f"{folder}.txt"
    if not cap.exists():
        raise SystemExit(f"нет подписи {cap} - сначала ig-caption")
    with tempfile.TemporaryDirectory() as tmp:          # в релизе файл называется <папка>.mp4
        named = Path(tmp) / f"{folder}.mp4"
        social_copy(clip, named)
        cover = Path(tmp) / f"{folder}.jpg"                 # обложка - для Facebook (POST /thumbnails)
        shutil.copy2(clip.with_name("cover.jpg"), cover)
        files = [str(named), str(cover)]
        if clip.with_name("cover_yt.jpg").exists():          # обложка для YouTube (рамка дальше от краёв)
            shutil.copy2(clip.with_name("cover_yt.jpg"), Path(tmp) / f"{folder}_yt.jpg")
            files.append(str(Path(tmp) / f"{folder}_yt.jpg"))
        run(GH, "release", "upload", RELEASE, *files, "--clobber", "-R", REPO)
    (CLONE / "captions").mkdir(exist_ok=True)
    shutil.copy2(cap, CLONE / "captions" / cap.name)
    q.append({"folder": folder, "at": at})
    if commit:
        sync_code()
        save(q, f"queue: {folder} {at}")
    print(f"ok: {folder} -> облако, выход {at} ET")
    return q


def submit_render(folder: str):
    """Отправить клип в облачный монтаж: исходник -> релиз «jobs», план (clip.json, words.json) -> jobs/<папка>/."""
    d = ROOT / "clips" / folder
    clone()
    if subprocess.run([GH, "release", "view", "jobs", "-R", REPO], capture_output=True).returncode:
        run(GH, "release", "create", "jobs", "-R", REPO, "--title", "jobs", "--notes", "Исходники для монтажа на сервере")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"{folder}_src.mp4"
        shutil.copy2(d / "src.mp4", src)
        run(GH, "release", "upload", "jobs", str(src), "--clobber", "-R", REPO)
    job = CLONE / "jobs" / folder
    job.mkdir(parents=True, exist_ok=True)
    for f in ("clip.json", "words.json"):
        if (d / f).exists():
            shutil.copy2(d / f, job / f)
    run("git", "add", "-A", cwd=CLONE)
    run("git", "commit", "-q", "-m", f"render job: {folder}", cwd=CLONE)
    run("git", "pull", "--rebase", "-q", cwd=CLONE)
    run("git", "push", "-q", cwd=CLONE)
    print(f"ok: {folder} -> монтаж на сервере GitHub (Actions «render»)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["push", "status", "sync", "refresh", "render"])
    ap.add_argument("folder", nargs="?")
    ap.add_argument("--at", help="время ET 'YYYY-MM-DD HH:MM'")
    a = ap.parse_args()
    if a.cmd == "push":
        push(a.folder, a.at)
    elif a.cmd == "render":
        submit_render(a.folder)
    elif a.cmd == "refresh":                              # перезалить видео и обложки невышедших (после правки клипов)
        q = queue()
        for i in q:
            if i.get("url") and i.get("fb"):
                continue
            with tempfile.TemporaryDirectory() as tmp:
                clip = ROOT / "clips" / i["folder"] / "clip.mp4"
                named, cover = Path(tmp) / f"{i['folder']}.mp4", Path(tmp) / f"{i['folder']}.jpg"
                social_copy(clip, named)
                shutil.copy2(clip.with_name("cover.jpg"), cover)
                files = [str(named), str(cover)]
                if clip.with_name("cover_yt.jpg").exists():      # обложка YouTube - всегда вместе (иначе thumbs её не найдёт)
                    shutil.copy2(clip.with_name("cover_yt.jpg"), Path(tmp) / f"{i['folder']}_yt.jpg")
                    files.append(str(Path(tmp) / f"{i['folder']}_yt.jpg"))
                run(GH, "release", "upload", RELEASE, *files, "--clobber", "-R", REPO)
            print("ok:", i["folder"])
        sync_code()
        save(q, "refresh videos and covers")
    elif a.cmd == "sync":
        q = queue()
        sync_code()
        save(q, "sync code")
    else:
        for i in queue():
            print(i["at"], i["folder"], i.get("url", ""))


if __name__ == "__main__":
    main()
