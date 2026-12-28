# MR Studio — 漫画绘制 · 暗房修图 · 多轨剪辑三合一独立桌面工坊

**MR Studio (`MR.exe`)** 是一款面向漫画创作、插画渲染、照片暗房精修与动态漫多轨视频剪辑的 **100% 独立 Windows 桌面应用**（支持一键中/英双语切换，零外部依赖，v3.0.0 通过 **89/89** 项全量端到端自动化验证）。

> **直接下载绿色便携版（推荐）**：前往本仓库右侧 **[Releases v3.0.0](https://github.com/Kongxr08/MR-Studio/releases/tag/v3.0.0)** 下载 [`MR-Portable-Win64-v3.0.0.tar.xz`](https://github.com/Kongxr08/MR-Studio/releases/download/v3.0.0/MR-Portable-Win64-v3.0.0.tar.xz)（约 45 MB，Windows 11 右键直接解压，Windows 10 可运行自带命令 `tar -xf MR-Portable-Win64-v3.0.0.tar.xz` 或使用 7-Zip/WinRAR 解压），解压后直接双击 **`MR-Studio\MR.exe`** 即可运行（已内置精简 Python 3.13、PyQt5/Qt5、原生 C 加速库 `mr_retouch_dsp_v7.dll` 与 FFmpeg，无需安装任何环境）。

---

## 核心功能亮点 (v3.0.0)

### 1. 🎨 漫画绘制与插画渲染 (`绘画 / Draw`)
* **📐 漫画透视尺 + `Shift` 直线辅助 (v3.0 新增)**：画布底部支持 **1点 / 2点透视尺**，画布上直接拖拽金色/天蓝色菱形灭点调整地平线与透视线，画笔落笔自动磁吸贴合透视线与垂直线；按住 **`Shift` + 拖拽** 随时拉出利落直线。
* **🎨 角色专属命名色卡 + 原生分层 `.psd` 互通 (v3.0 新增)**：色轮下方支持新建/切换/保存多套角色专属色板；内置纯 Python 零依赖分层 `.psd` 读写引擎（[`mr_app/psd_io.py`](mr_app/psd_io.py)），完整保留图层像素、中文图层名、混合模式与透明度，与 PS / CSP / Procreate 顺畅互通。
* **🔄 画布自由旋转 + 实时对称尺 + 局部选区**：支持 `-180° ~ +180°` 旋转（含按住 `R` + 左键拖拽旋转）、`┆ 垂直镜像` 与 `✦ 6瓣放射` 实时对称尺、矩形/自由套索选区 (`L`) 蚂蚁线、选区裁切绘制、反选 (`Ctrl+Shift+I`)、清空 (`Delete`) 与选区局部变形 (`Ctrl+T`)。
* **全套漫画画笔与完稿套件**：草稿铅笔、压感 G 笔、防白边油漆桶 + 套索铺色、45° 印刷网点笔、赛璐璐笔、柔喷枪、晕染笔、多图层混合模式/锁透明/剪贴蒙版/单独绘制、白底线稿提取透明层、竖排/横排台词气泡、300 DPI 集中线/速度线/分格框与置顶参考图吸色窗。

![MR Studio v3.0 2-Point Perspective Ruler, Character Palette & Layered PSD](docs/screenshots/mr_v3_draw_persp_pal_zh.png)

### 2. ✨ 原生 C 加速专业暗房修图 (`修图 / Retouch`)
底层由 `-O3` 原生 C 加速引擎 [`src/mr_retouch_dsp.c`](src/mr_retouch_dsp.c) (`mr_retouch_dsp_v7.dll`) 驱动：
* **💆 人像快捷精修套件 (v3.0 新增)**：`质感 (FX)` 页签内置 **`肤色均匀 / 去泛红`** 与 **`一键去油光（HSV 精准高光哑光柔肤）`**，以及 **`👁 眼神光提亮`** / **`🦷 牙齿美白`** / **`✨ 去油光/去眼袋`** 一键预设画笔（自动新建预调参数的非破坏手绘蒙版层，直接涂抹即出效果）。
* **🌈 镜头紫边/绿边消除 + 相机 RAW 原片导入 (v3.0 新增)**：原生 C 高反差边缘色差消除（去除逆光树叶与建筑紫/绿边不伤主体色）；支持打开/拖入 **`.DNG / .CR2 / .NEF / .ARW / .ORF / .RAF / .RW2`** 相机 RAW 文件（16-bit Bayer CFA `.DNG` 由原生 C `mr_demosaic_bayer16` 毫秒级解拜耳）。
* **🧱 多重局部蒙版栈 · 几何透视校正 · 杂物智能消除 · 导出画框工坊**：支持多蒙版叠加（手绘/线性/径向/亮度/吸管选色）、自由角度旋转拉直 + 水平/垂直透视纠偏 + 自动防黑边、`🪄 杂物消除笔`、三色轮、4 通道样条曲线、PS 9 档可选颜色、8 色 HSL、`.cube` 3D LUT、拍立得/徕卡白框、自定义水印与 `2×` Lanczos-3 HD 超清放大导出。

![MR Studio v3.0 Portrait Quick-Retouch, CA Defringe & 16-bit Camera RAW](docs/screenshots/mr_v3_retouch_portrait_zh.png)

### 3. 🎬 专业多轨视频剪辑与动态漫 (`剪辑 / Video`)
* **🎵 声波自动识别鼓点打点 + 手动卡点标记 (`M`) + 音频淡入淡出 (v3.0 新增)**：`A1/BGM` 栏支持 **`⚡ 自动打点`** 一键识别鼓点与 **`◆ 打点 (M)`** 手动标记，时间轴标尺与声波同步显示金色卡点菱形并自动触发磁吸对齐；支持单个视频片段与 BGM 独立 **`音频淡入/淡出 (s)`**，配合 `0.25×~4×` 变速与倒放流畅出片。
* **✨ `T1` 多段字幕 5 款花字样式模板 (v3.0 新增)**：支持经典白字黑边、动漫明黄黑边、赛博霓虹青光、电影暖金字幕、热血红边大字，实时监视器预览与 MP4 导出像素级一致。
* **🔊 音画同步预览 · 拖边修剪换序 · 三模块动态回写**：支持 `winmm.dll` 毫秒级音画同步预览、时间轴鼠标拖边修剪与 `V1` 拖拽换序、`V2` 画中画自定义起止关键帧、联动【修图】专属预设与 `.cube` 3D LUT、8 FPS 洋葱皮逐帧手绘特效、转场 (`xfade`)、SRT 导入导出、FFT 降噪与 EBU R128 响度均衡。

![MR Studio v3.0 Audio Beat Markers, Neon Styled Subtitles & 4-Track Timeline](docs/screenshots/mr_v3_video_beats_sub_zh.png)

---

## 目录结构

```text
MR-Studio/
├── src/
│   ├── MRHost.cs            # Windows x64 原生独立启动壳（C#）
│   └── mr_retouch_dsp.c     # 原生 C (-O3) 暗房调色、人像去油光、色差消除、16-bit Bayer RAW 解码与 2× 放大内核
├── mr_app/                  # PyQt5 应用核心（绘画/PSD/透视尺、修图工坊、多轨剪辑、中英双语 i18n）
├── assets/                  # MR 应用图标与启动图资源
├── docs/screenshots/        # 界面预览截图
├── build.bat                # 一键编译 mr_retouch_dsp_v7.dll 与 MR.exe
└── README.md
```

## 从源码构建 (Windows x64)

1. 准备包含 Python 3.13 + PyQt5 + Qt5 + FFmpeg 的 `runtime/` 运行环境（可直接从 [Releases](https://github.com/Kongxr08/MR-Studio/releases) 中的便携版获取）。
2. 安装 MSYS2 MinGW64 (`gcc`) 与 Windows 自带 `.NET Framework 4.0` (`csc.exe`)。
3. 运行 `build.bat` 即可生成 `mr_app\mr_retouch_dsp_v7.dll` 与 `MR.exe`。
