"""Уборка черновиков в релизе GitHub (Тигран 2026-11-30: «чтобы мусор не забил хранилище; готовые ролики не удалять»).

    python release_cleanup.py <тег релиза> [--dry]      # из корня репозитория, нужен gh (GH_TOKEN в Actions)

Черновик = исходник находки/монтажа в релизе <тег>. Готовые ролики (релиз «clips») не трогаем никогда.
Исходник оставляем, пока на него ссылается задание jobs/<папка>/*.json (src_asset, vf_asset, <папка>_src.mp4), которое
ещё не вышло и не отклонено - его могут перемонтировать. Удаляем:
  - ни одно задание не ссылается и старше UNUSED_DAYS (находку не взяли);
  - задание отклонено (rejected.txt) и старше REJECTED_DAYS;
  - задание вышло (published.json) и исходник старше PUBLISHED_DAYS.
"""
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

UNUSED_DAYS, REJECTED_DAYS, PUBLISHED_DAYS = 3, 3, 10
REF = re.compile(r'"(?:src_asset|vf_asset)"\s*:\s*"([^"]+)"')


def gh(*a) -> str:
    return subprocess.run(["gh", *a], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def refs() -> dict[str, str]:
    """Имя файла -> состояние задания, которое на него ссылается: active | rejected | published."""
    rank = {"published": 0, "rejected": 1, "active": 2}          # активное задание важнее всего
    out = {}
    for job in Path("jobs").iterdir():
        if not job.is_dir():
            continue
        state = "published" if (job / "published.json").exists() else "rejected" if (job / "rejected.txt").exists() else "active"
        names = {f"{job.name}_src.mp4"}
        for f in job.glob("*.json"):
            names |= set(REF.findall(f.read_text(encoding="utf-8", errors="ignore")))
        for n in names:
            if rank[state] > rank.get(out.get(n), -1):
                out[n] = state
    return out


def main(tag: str, dry: bool):
    if tag != "jobs":                                   # готовые ролики (релиз «clips») не трогаем никогда
        sys.exit(f"уборка только релиза jobs, не {tag}")
    repo = json.loads(gh("repo", "view", "--json", "nameWithOwner"))["nameWithOwner"]
    assets = json.loads(gh("api", f"repos/{repo}/releases/tags/{tag}", "-q", ".assets"))
    used, now = refs(), datetime.now(timezone.utc)
    limit = {None: UNUSED_DAYS, "rejected": REJECTED_DAYS, "published": PUBLISHED_DAYS}
    drop, keep_mb = [], 0.0
    for a in assets:
        age = (now - datetime.fromisoformat(a["created_at"].replace("Z", "+00:00"))).days
        state = used.get(a["name"])
        if state != "active" and age >= limit[state]:
            drop.append(a)
        else:
            keep_mb += a["size"] / 2**20
    free = sum(a["size"] for a in drop) / 2**30
    print(f"{repo} «{tag}»: файлов {len(assets)}, удалить {len(drop)} ({free:.2f} ГБ), остаётся {keep_mb / 1024:.2f} ГБ"
          + (" [проба]" if dry else ""))
    for a in drop:
        if not dry:
            gh("api", "-X", "DELETE", f"repos/{repo}/releases/assets/{a['id']}")
    return len(drop), free


if __name__ == "__main__":
    main(sys.argv[1], "--dry" in sys.argv)
