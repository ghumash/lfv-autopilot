"""Вертикальный ролик стримера (Reels/Shorts: вебка сверху, игра снизу) → обычный кадр 1920x1080 для make_clip.py.

Игра растягивается по высоте 1080 и встаёт по центру (make_clip берёт центр 608 px), вебка - в левый верхний
угол шириной 480. Надписи и водяные знаки чужого монтажа в кадр игры не попадают, если game - только игра.
Запуск: python -X utf8 vertical_to_wide.py raw.mp4 src.mp4 --game x,y,w,h --cam x,y,w,h [--clean x,y,w,h[@t0-t1] ...]
--clean - чужая надпись или значок внутри игры: ffmpeg delogo замазывает прямоугольник (координаты исходника),
@t0-t1 - только в эти секунды. Большие надписи - сначала не брать в --game или вырезать кусок (cuts); если надпись
посреди игры - --hide x,y,w,h[@t0-t1]: прямоугольник сильно размывается, текст не читается (Тигран 2026-11-25:
ролик с чужой надписью не пропускать, а прятать надпись).
Печатает "cam": [...] для clip.json.
"""
import argparse
import subprocess

CAM_W = 480


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--game", required=True, help="x,y,w,h игры в исходнике")
    ap.add_argument("--cam", required=True, help="x,y,w,h вебки в исходнике")
    ap.add_argument("--clean", action="append", default=[], help="x,y,w,h[@t0-t1] - замазать чужую надпись/значок")
    ap.add_argument("--hide", action="append", default=[], help="x,y,w,h[@t0-t1] - размыть крупную чужую надпись")
    a = ap.parse_args()
    gx, gy, gw, gh = map(int, a.game.split(","))
    cx, cy, cw, ch = map(int, a.cam.split(","))
    cam_h = round(CAM_W * ch / cw) // 2 * 2

    def box_span(c):
        box, _, span = c.partition("@")
        return [int(v) // 2 * 2 for v in box.split(",")], (f":enable='between(t,{span.replace('-', ',')})'" if span else "")

    clean = ""
    for c in a.clean:
        (x, y, w, h), en = box_span(c)
        clean += f"delogo=x={x}:y={y}:w={w}:h={h}{en},"
    hide, src = "", "[0:v]"
    for i, c in enumerate(a.hide):                  # кусок кадра -> сильное размытие -> обратно на место
        (x, y, w, h), en = box_span(c)
        r = max(2, min(20, min(w, h) // 5))         # радиус размытия ограничен размером прямоугольника
        hide += (f"{src}split[h{i}a][h{i}b];[h{i}b]crop={w}:{h}:{x}:{y},boxblur={r}:4:{max(1, r // 2)}:4[h{i}c];"
                 f"[h{i}a][h{i}c]overlay={x}:{y}{en}[h{i}];")
        src = f"[h{i}]"
    vf = (f"{hide}{src}{clean}split[g][c];"
          f"[g]crop={gw}:{gh}:{gx}:{gy},scale=-2:1080:flags=lanczos[game];"
          f"[c]crop={cw}:{ch}:{cx}:{cy},scale={CAM_W}:{cam_h}:flags=lanczos[cam];"
          f"color=black:s=1920x1080[bg];[bg][game]overlay=(W-w)/2:0:shortest=1[b];[b][cam]overlay=0:0,setsar=1[v]")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a.src, "-filter_complex", vf, "-map", "[v]", "-map", "0:a",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-c:a", "aac", "-b:a", "192k", a.out],
                   check=True)
    print(f'"cam": [0, 0, {CAM_W}, {cam_h}]')


if __name__ == "__main__":
    main()
