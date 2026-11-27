# -*- coding: utf-8 -*-
"""生成测试用图片（模拟截图 / 文档 / 小字表格）"""
import os
from PIL import Image, ImageDraw, ImageFont

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")
os.makedirs(OUT, exist_ok=True)

F = "C:/Windows/Fonts/msyh.ttc"
FB = "C:/Windows/Fonts/msyhbd.ttc"
A = "C:/Windows/Fonts/arial.ttf"


def doc_text():
    img = Image.new("RGB", (1000, 620), "#FFFFFF")
    d = ImageDraw.Draw(img)
    d.text((56, 44), "项目验收报告", font=ImageFont.truetype(FB, 40), fill="#111111")
    d.text((56, 108), "编号：PRJ-2026-1125    日期：2026年11月25日", font=ImageFont.truetype(F, 20), fill="#444444")
    d.line([(56, 148), (944, 148)], fill="#DDDDDD", width=2)

    body = [
        "本次交付包含图片转文字工具的全部功能模块，已在 Windows 10 离线环境下完成验证。",
        "识别引擎采用本地 ONNX 模型，运行期间不产生任何网络请求，用户图片不会离开本机。",
        "测试结果：中文准确率 96.4%，英文准确率 98.1%，单页平均耗时 2.1 秒。",
    ]
    y = 178
    for i, line in enumerate(body, 1):
        d.text((56, y), f"{i}. {line}", font=ImageFont.truetype(F, 22), fill="#1A1A1A")
        y += 48

    d.text((56, 360), "关键指标", font=ImageFont.truetype(FB, 24), fill="#111111")
    rows = [("模块", "状态", "备注"), ("图像预处理", "通过", "支持 RGBA 转白底"),
            ("文字检测", "通过", "PP-OCRv3 det"), ("文字识别", "通过", "支持中英混排")]
    y = 400
    for r_i, row in enumerate(rows):
        for c_i, cell in enumerate(row):
            x = 56 + c_i * 300
            d.rectangle([x, y, x + 296, y + 40], outline="#CCCCCC")
            d.text((x + 12, y + 8), cell, font=ImageFont.truetype(F if r_i else FB, 18), fill="#222222")
        y += 40
    return img


def small_text():
    img = Image.new("RGB", (620, 260), "#FDFDFD")
    d = ImageDraw.Draw(img)
    d.text((30, 24), "小字号测试 Small Text 100%", font=ImageFont.truetype(F, 15), fill="#333333")
    lines = ["订单号：SO-20261125-0042", "客户：上海某某科技有限公司",
             "金额：¥ 12,480.00（含税）", "联系：service@example.com / 021-8888-6666"]
    y = 60
    for line in lines:
        d.text((30, y), line, font=ImageFont.truetype(F, 14), fill="#555555")
        y += 34
    return img


def photo_like():
    """带渐变背景与居中文字的"截图"效果"""
    img = Image.new("RGB", (760, 420), "#FFFFFF")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 760, 88], fill="#2F6FED")
    d.text((36, 26), "离线 OCR · 功能说明", font=ImageFont.truetype(FB, 30), fill="#FFFFFF")
    body = ["完全本地运算，无需联网；", "支持批量导入、剪贴板粘贴与拖拽；",
            "结果可编辑、一键复制或导出 TXT。"]
    y = 130
    for line in body:
        d.text((36, y), "· " + line, font=ImageFont.truetype(F, 22), fill="#1D2129")
        y += 46
    d.text((36, 300), "Version 1.0.0    Build 20261125", font=ImageFont.truetype(A, 18), fill="#8A8F99")
    return img


if __name__ == "__main__":
    doc_text().save(os.path.join(OUT, "报告截图.png"))
    small_text().save(os.path.join(OUT, "小字测试.png"))
    photo_like().save(os.path.join(OUT, "功能说明.jpg"), quality=88)
    print("samples ->", OUT, os.listdir(OUT))
