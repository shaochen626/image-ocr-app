# 图片转文字 · 离线版

> 这个项目是由 DeepSeek V4.1 Flash 生成的，如有问题可提交至 [Issue](https://github.com/shaochen626/image-ocr-app/issues)。
>
> 我们不对生成的内容负任何责任。
>
> Windows 上完全离线的图片 OCR 工具：不联网、不上传，双击即用。

![主界面](docs/界面预览.png)

## 下载

免安装版（Windows 10 / 11 64 位，解压即用）：

**[Releases · v1.1.0](https://github.com/shaochen626/image-ocr-app/releases/tag/v1.1.0)** · `ImageOCR_Offline_Win10_v1.1.0.zip`（104.6 MB）

## 特性

- **纯离线**：识别引擎与模型全部内置，运行期间不发起任何网络请求，图片不离开本机
- **零依赖**：打包为免安装 exe，目标电脑无需 Python、Office 或任何运行库
- **多种导入**：按钮多选、拖拽图片/文件夹、截图后 `Ctrl+V` 直接粘贴
- **批量识别**：多张图片一次处理，结果按文件名分段输出
- **可编辑结果**：右侧文本框可直接修改（`Ctrl+Z` 撤销）、一键复制、另存为 TXT
- **中英混排**：基于 PP-OCRv3 检测 + 方向分类 + 识别模型，中文简体 / 英文 / 数字

## 界面

| 设置（`Ctrl+,`） |
| --- |
| ![设置](docs/设置预览.png) |

设置里集中了两个识别选项：

- **高精度模式**：小图、模糊图先放大再识别，适合手机截图与小字号，速度稍慢
- **整理段落**：把被折行的句子接成完整段落，表格类图片建议关闭以保留逐行结果

## 技术栈

| 层 | 选型 |
| --- | --- |
| 界面 | Python 3.13 + Tkinter（ttk `clam` 主题，自绘配色） |
| OCR | RapidOCR + ONNXRuntime，PP-OCRv3 det / cls / rec，模型约 13 MB |
| 图像 | Pillow（方向矫正、透明底转白底、超大图缩放） |
| 打包 | PyInstaller onedir + 随包 VC++ 运行库 |

## 目录结构

```
image-ocr-app/
├─ app/
│  ├─ main.py              # 界面 + 识别逻辑 + 设置弹窗（约 1100 行）
│  └─ assets/app.ico       # 应用图标
├─ build.py                # 打包脚本（PyInstaller + 生成便携 zip）
├─ version_info.py         # exe 版本信息
├─ make_icon.py            # 生成图标
├─ make_samples.py         # 生成测试用样张
├─ samples/                # 示例图片
├─ docs/                   # 界面截图
└─ 使用说明.txt
```

## 从源码运行

```bash
python -m venv .venv
.venv\Scripts\activate
pip install rapidocr-onnxruntime pillow tkinterdnd2 pyinstaller
python app/main.py
```

> `tkinterdnd2` 只用于拖拽导入，缺失时会自动降级为「点击选择文件」，程序仍可运行。

## 打包

```bash
python build.py
# 产物：dist/图片转文字/图片转文字.exe
#      dist/图片转文字_离线版_Win10.zip
```

脚本会一并复制使用说明、打包 VC++ 运行库（`msvcp140` / `vcruntime140`），并生成便携压缩包。

## 实现要点

几个踩过的坑，供参考：

1. **RapidOCR 的模块加载**：它用 `importlib` 按顶层模块名（`ch_ppocr_v3_det` 等）动态加载子包，PyInstaller 静态分析发现不了。解决办法是打包时 `--collect-submodules=rapidocr_onnxruntime`，并在运行时把子包注册成 `sys.modules` 别名（见 `_prepare_ocr_runtime()`）。
2. **阅读顺序**：直接按检测框 y 坐标排序，表格会出现「通过」排到「图像预处理」前面。改为「行聚类 + 行内按 x 排序」后，表格恢复为正常的从左到右。
3. **整理段落不能只看行间距**：先按视觉行把被切断的片段接回，再判断跨行合并，同时要求上一行接近整行宽度、且当前行不是多单元格行，这样折行正文能合并而表格不被破坏。
4. **窗口不越界**：窗口位置按 `wm_maxsize` 的工作区计算并夹紧，避免还原后跑到屏幕外或压住任务栏。
5. **勾选框渲染**：ttk `clam` 主题的选中标记看起来像「叉」，改用原生 Tk 复选框保证「✓」清晰可辨。

## 兼容性

- Windows 10 / 11（64 位）
- 识别全程本地运算，可在断网、内网、隔离环境中使用
- 程序未做数字签名，首次运行可能触发 SmartScreen 提示，选择「更多信息 → 仍要运行」即可

## 已知限制

- 以印刷体为主，手写体、竖排文字效果有限
- 长边超过 4200 像素的图片会先等比缩小以控制内存占用

## 作者

[@shaochen626](https://github.com/shaochen626)
