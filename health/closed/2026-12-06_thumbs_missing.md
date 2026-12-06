# Сбой: обложки YouTube

В релизе clips нет <папка>_yt.jpg и <папка>.jpg - обложка не ставится:
- gta6_129_lucialwatch

Что сделать: залить обложки в релиз clips (в сессии: ig_cloud.py refresh или gh release upload).

## Решение
Тип а (разовое): gta6_129_lucialwatch.jpg и _yt.jpg лежат в релизе clips с 2026-12-04 03:44 UTC - не скачались в момент запуска (gh release download). Следующий запуск thumbs поставит обложку. Ничего не менял.
