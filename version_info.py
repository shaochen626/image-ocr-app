# -*- coding: utf-8 -*-
"""生成 Windows exe 版本信息"""

TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(1, 2, 0, 0),
    prodvers=(1, 2, 0, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('080404b0', [
        StringStruct('CompanyName', 'shaochen626'),
        StringStruct('FileDescription', '图片转文字 · 本地/在线 OCR'),
        StringStruct('FileVersion', '1.2.0.0'),
        StringStruct('InternalName', 'ImageOCR'),
        StringStruct('OriginalFilename', '图片转文字.exe'),
        StringStruct('ProductName', '图片转文字'),
        StringStruct('ProductVersion', '1.2.0.0'),
        StringStruct('LegalCopyright', 'github.com/shaochen626'),
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def write_version_file(path):
    with open(path, "w", encoding="utf-8") as f:
        f.write(TEMPLATE)
    return path
