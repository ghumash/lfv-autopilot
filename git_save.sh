#!/usr/bin/env bash
# Отправляет готовый коммит в main. Выкладка и аналитика идут в одну минуту и обе пишут thumbs_done.json:
# при таком конфликте записи двух сторон объединяются (2026-12-18 сбой publish потерял запись о ролике).
for i in 1 2 3 4 5; do
  if git pull --rebase -q; then git push && exit 0
  elif [ "$(git diff --name-only --diff-filter=U)" = "thumbs_done.json" ]; then
    python3 - <<'PY'
import json, subprocess
side = lambda n: json.loads(subprocess.run(["git", "show", f":{n}:thumbs_done.json"], capture_output=True, text=True).stdout or "{}")
done = side(2); done.update(side(3))
open("thumbs_done.json", "w", encoding="utf-8").write(json.dumps(done, indent=1))
PY
    git add thumbs_done.json && GIT_EDITOR=true git rebase --continue && git push && exit 0
  else
    git rebase --abort
  fi
  sleep 5
done
exit 1
