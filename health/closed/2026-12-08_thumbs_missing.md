# Сбой: обложки YouTube

В релизе clips нет <папка>_yt.jpg и <папка>.jpg - обложка не ставится:
- gta6_153_copsraid

Что сделать: залить обложки в релиз clips (в сессии: ig_cloud.py refresh или gh release upload).

## Решение
Тип а (разовое): gta6_153_copsraid.jpg и _yt.jpg лежат в релизе clips с 2026-12-07 06:14 UTC. В 14:07 UTC gh release download ответил «release not found» (сбой GitHub), в 15:06 UTC запуск нашёл файл (138 из 141, без «НЕТ ФАЙЛА»). Ничего не менял.
