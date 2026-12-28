"""Готовые ролики в релизах GitHub: «clips», а когда он полон - «clips-2», «clips-3»...

GitHub держит не больше 1000 файлов в одном релизе. 2026-12-25 «clips» заполнился, каждый монтаж падал на загрузке
(HTTP 422), канал стоял 4 дня. Готовые ролики не удаляем (Тигран 2026-11-30), поэтому место добавляет новый релиз.

    python clips_store.py upload <файлы>        # из корня репозитория, нужен gh (GH_TOKEN в Actions)
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

BASE = "clips"
LIMIT = 1000                          # файлов в одном релизе (лимит GitHub)
GH = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"


def gh(*a, repo: str | None = None) -> str:
    return subprocess.run([GH, *a, *(["-R", repo] if repo else [])], capture_output=True, text=True,
                          encoding="utf-8", check=True).stdout


def tags(repo: str | None = None) -> list[str]:
    """Релизы готовых роликов, новые первыми: свежая версия файла важнее старой."""
    found = [r["tagName"] for r in json.loads(gh("release", "list", "--limit", "100", "--json", "tagName", repo=repo))]
    return sorted((t for t in found if re.fullmatch(rf"{BASE}(-\d+)?", t)), key=number, reverse=True)


def number(tag: str) -> int:
    return int(tag.rsplit("-", 1)[1]) if "-" in tag else 1


def names(tag: str, repo: str | None = None) -> set[str]:
    return {a["name"] for a in json.loads(gh("release", "view", tag, "--json", "assets", repo=repo))["assets"]}


def tag_of(name: str, repo: str | None = None) -> str | None:
    """Релиз, где лежит файл, или None."""
    return next((t for t in tags(repo) if name in names(t, repo)), None)


def upload(files: list[str], repo: str | None = None) -> str:
    """Файлы одного ролика - вместе в самый новый релиз, а не помещаются - в следующий. Возвращает релиз."""
    new, have = {Path(f).name for f in files}, tags(repo)
    tag = have[0] if have else BASE
    if not have or len(names(tag, repo) | new) > LIMIT:
        tag = f"{BASE}-{number(tag) + 1}" if have else BASE
        gh("release", "create", tag, "--title", tag, "--notes", "Готовые ролики", "--latest=false", repo=repo)
        print(f"новый релиз готовых роликов: {tag}")
    gh("release", "upload", tag, *files, "--clobber", repo=repo)
    return tag


def download(name: str, out, repo: str | None = None) -> bool:
    """Скачать файл из того релиза, где он есть; False - нет нигде."""
    for tag in tags(repo):
        try:
            gh("release", "download", tag, "-p", name, "-O", str(out), "--clobber", repo=repo)
            return True
        except subprocess.CalledProcessError:
            continue
    return False


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "upload":
        sys.exit(__doc__)
    try:
        print("ok:", upload(sys.argv[2:]))
    except subprocess.CalledProcessError as e:
        sys.exit(f"{e}\n{e.stderr}")
