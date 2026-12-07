# Сбой: обложки YouTube

В релизе clips нет <папка>_yt.jpg и <папка>.jpg - обложка не ставится:
- gta6_104_hardbank

Что сделать: залить обложки в релиз clips (в сессии: ig_cloud.py refresh или gh release upload).

## Решение
Тип а (разовое): gta6_104_hardbank.jpg и _yt.jpg лежат в релизе clips с 2026-11-30, в 08:05 UTC не скачались (gh release download). Следующий запуск в 09:05 UTC файл нашёл (128 из 131, без «НЕТ ФАЙЛА»). Ничего не менял.
