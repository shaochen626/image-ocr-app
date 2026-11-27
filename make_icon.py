# -*- coding: utf-8 -*-
"""生成应用图标 assets/app.ico"""
import os
from PIL import Image, ImageDraw, ImageFont

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "app.ico")
os.makedirs(os.path.dirname(OUT), exist_ok=True)

S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 渐变蓝色圆角方块
top, bottom = (72, 138, 255), (40, 92, 214)
for y in range(S):
    t = y / (S - 1)
    color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
    d.line([(0, y), (S, y)], fill=color)

mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=255)
img.putalpha(mask)

font = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", int(S * 0.60))
text = "文"
bbox = d.textbbox((0, 0), text, font=font)
w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
d.text(((S - w) / 2 - bbox[0], (S - h) / 2 - bbox[1] - S * 0.02),
       text, font=font, fill=(255, 255, 255, 255))

sizes = [(s, s) for s in (16, 24, 32, 48, 64, 128, 256)]
img.save(OUT, format="ICO", sizes=sizes)
print("saved", OUT, os.path.getsize(OUT), "bytes")
