# MR Studio — 漫画绘制 · 暗房修图 · 多轨剪辑三合一独立桌面工坊

**MR Studio (`MR.exe`)** 是一款面向漫画创作、插画渲染、照片暗房精修与动态漫多轨视频剪辑的 **100% 独立 Windows 桌面应用**（支持一键中/英双语切换，零外部依赖，v6.0.0 通过 **109/109** 项全量端到端自动化验证）。

> **直接下载绿色便携版（推荐）**：前往本仓库右侧 **[Releases v6.0.0](https://github.com/Kongxr08/MR-Studio/releases/tag/v6.0.0)** 下载 [`MR-Portable-Win64-v6.0.0.tar.xz`](https://github.com/Kongxr08/MR-Studio/releases/download/v6.0.0/MR-Portable-Win64-v6.0.0.tar.xz)（约 49 MB，Windows 11 右键直接解压，Windows 10 可运行自带命令 `tar -xf MR-Portable-Win64-v6.0.0.tar.xz` 或使用 7-Zip/WinRAR 解压），解压后直接双击 **`MR-Studio\MR.exe`** 即可运行（已内置精简 Python 3.13、PyQt5/Qt5、16 线程并行原生 C 加速库 `mr_retouch_dsp_v8.dll` 与 FFmpeg，无需安装任何环境）。

---

## 🌟 v6.0.0 创作效率天花板与成片质感升级亮点

* **🪄 绘画智能魔棒选区 (`W`) + 选区扩边/缩边 (`+2px / -2px`)**：原生 C 扫描线洪泛 + 有向半边无接缝轮廓追踪（300 万像素画布 `<2.5ms` 生成零内缝蚂蚁线），支持跨图层识别闭合线稿框并内置 `+1px` 防白边扩边（再按 `W` 切换全图层/仅当前层，`Shift` 连续加选），底部栏支持任意选区一键扩边/缩边。
* **💬 可二次编辑的「非破坏矢量气泡字 (`T`)」+ 系统全字体选择**：台词气泡与排版参数完整持久化保存于 `.mrp` 分层工程（图层列表自动显示 `💬` 标记），使用 `气泡字 (T)` 工具再次点击已有气泡即可随时无损改字、换尾巴朝向、切换呐喊爆炸框/思考云朵框，并支持调用系统已安装的任意中英日字体。
* **🎨 `Ctrl+U` 图层实时色相 / 饱和度 / 明度 / 单色着色**：16 线程原生 C 直接处理预乘透明图层，60 FPS 实时预览改色（自动贴合当前选区，勾选 **单色着色 Colorize** 一键将黑线稿染为任意彩色线稿）。
* **✨ 修图原生 C 多核「梦幻柔光发光 (`Bloom / Pro-Mist`)」与「胶片高光红晕 (`Halation`)」**：`质感 (FX)` 页签新增二次元插画辉光/人像黑柔空气感柔光，以及 Kodak Vision3 风格高反差边缘暖红橙胶片散射光晕。
* **🎬 剪辑「同画毛玻璃模糊背景填充」+ 🎙️「人声智能闪避配乐 (`Auto-Ducking`)」**：竖版漫画导入 `16:9` 横屏（或横屏导 `9:16` 竖屏）一键启用同画面高斯毛玻璃柔光底（监视器实时预览与导出 MP4 同步生效，完整兼容推拉摇移运镜）；支持 FFmpeg `sidechaincompress` 人声智能闪避 BGM，有人声时自动柔和压低配乐。

![MR Studio v6.0 Magic Wand, Expand/Shrink, Re-Editable Vector Speech Bubble & Live Ctrl+U](docs/screenshots/mr_v6_draw_wand_hsl_zh.png)

![MR Studio v6.0 Video Frosted-Glass Blur Aspect Backdrop & BGM Voice Auto-Ducking](docs/screenshots/mr_v6_video_blur_duck_zh.png)

---

## 🚀 v5.0.0 日常肌肉记忆工作流与社媒切图升级亮点

* **📋 系统剪贴板全模块互通 (`Ctrl+C / Ctrl+Shift+C / Ctrl+X / Ctrl+V`)**：绘画支持选区/图层复制、合并复制、剪切与原位精准粘贴（支持从浏览器/截图工具/资源管理器直接粘贴图片建层）；修图与剪辑同步支持一键复制成图/当前帧或粘贴剪贴板图片直接进暗房/时间轴。
* **📂 全模块文件直拖导入 (`Drag & Drop`)**：将 `.mrp/.psd`、多张图片/相机 RAW、视频、音频、`.srt` 字幕、`.cube` 3D LUT 或 `.mrv` 工程直接拖入窗口，自动智能建层或路由至对应轨道。
* **🔄 绘画 `Ctrl+T` 360° 自由旋转手柄 + 原生 C 4 通道画布液化笔 (`Q`) + 图层拖拽换序**：变形框顶部新增青色 360° 自由旋转控制杆与实时角度角标；左侧新增 `液化笔 (Q)`（原生 C 四通道预乘双线性插值，直接在透明线稿/上色层丝滑推脸型与轮廓，零黑边）；图层列表支持鼠标上下拖动卡片直接调整层级。
* **🎬 剪辑监视器鼠标直接拖拽 & 缩放画中画与字幕**：预览模式下直接在监视器画面点击拖拽任意 `V2` 画中画贴纸或 `T1`/片段字幕位置，拖动贴纸右下角控制点或滚轮即可实时缩放，预览与导出 MP4 100% 同步。
* **📱 社媒/条漫画布预设 + 九宫格 / 四宫格 / 条漫长图智能切图导出**：`新建画布` 新增小红书 `3:4 (1620×2160)`、条漫 `Webtoon (1080×3840)`、方形 `1:1 (2000×2000)` 及自定义宽高；顶栏 `导出成图 | ▾` 新增智能切图工坊（实时虚线网格与编号预览，一键批量输出九宫格/四宫格/条漫分页切片）。

![MR Studio v5.0 Ctrl+T 360° Free Rotation, In-Canvas C Liquify & Slicer Menu](docs/screenshots/mr_v5_draw_tx_rot_zh.png)

---

## ⚡ v4.0.0 多核性能提速与顺手度打磨亮点

* **🚀 原生 C v8 多核并行加速（零外部依赖 Win32 线程池）**：接入 Windows 原生 `PTP_WORK` 工作窃取线程池（自动按 CPU 核心调度最高 16 线程并行，无需外部 `libgomp.dll`），4K 修图滑杆刷新、三色轮/`.cube` 3D LUT、双边磨皮与 `2×` Lanczos-3 超清放大提速 **4×～8×**。
* **🧠 绘画单图层 COW 零拷贝增量撤销**：普通画笔/橡皮/铺色落笔仅深拷贝当前活动图层，其余未动图层采用 Qt5 写时复制引用共享（0 字节额外像素开销），大画布连续勾线零顿挫、撤销内存占用直降 **80%+**。
* **🖌️ 修图手绘蒙版 60 FPS 局部脏矩形 + 剪辑异步防抖抽帧/预混音轨**：手绘蒙版仅转换当前一笔最小包围盒（ROI）并 16ms 节流合并预览；剪辑快速拖红针自动丢弃过期中间帧，后台静默预混预览音轨，点 `▶ 播放` **0 延迟即点即响**。
* **✨ 全工作区顺手度升级**：全模块 50+ 滑杆支持**双击一键归零**；顶栏新增 **`?` / `F1` 双语快捷键与手势速查卡**；绘画支持**长按 `E` 临时橡皮（松手自动弹回原画笔）**与实时画布状态角标；新增**未保存修改关闭保护提醒**。

![MR Studio v4.0 F1 Shortcuts & Pro Gestures Card](docs/screenshots/mr_v4_shortcuts_zh.png)

---

## 核心模块功能概览

### 1. 🎨 漫画绘制与插画渲染 (`绘画 / Draw`)
* **📐 漫画透视尺 + `Shift` 直线辅助**：支持 **1点 / 2点透视尺**（画布直接拖拽金/蓝菱形灭点，画笔落笔自动磁吸贴合透视线与垂直线）及 `Shift` 直线辅助。
* **🎨 角色专属命名色卡 + 原生分层 `.psd` 互通**：多套命名角色色板持久化保存；纯 Python 零依赖分层 `.psd` 读写引擎（[`mr_app/psd_io.py`](mr_app/psd_io.py)），完整保留图层像素、中文图层名、混合模式与透明度，与 PS / CSP / Procreate 顺畅互通。
* **🔄 画布自由旋转 + 实时对称尺 + 局部选区**：支持 `-180° ~ +180°` 旋转（含 `R` + 左键拖拽旋转）、`┆ 垂直镜像` 与 `✦ 6瓣放射` 实时对称尺、矩形/自由套索选区 (`L`) 蚂蚁线、选区裁切绘制、反选 (`Ctrl+Shift+I`)、清空 (`Delete`) 与选区局部变形 (`Ctrl+T`)。
* **全套漫画画笔与完稿套件**：草稿铅笔、压感 G 笔、防白边油漆桶 + 套索铺色、45° 印刷网点笔、赛璐璐笔、柔喷枪、晕染笔、长按 `E` 临时橡皮、多图层混合模式/锁透明/剪贴蒙版/单独绘制、白底线稿提取透明层、竖排/横排台词气泡、300 DPI 集中线/速度线/分格框与置顶参考图吸色窗。

![MR Studio 2-Point Perspective Ruler, Character Palette & Layered PSD](docs/screenshots/mr_v3_draw_persp_pal_zh.png)

### 2. ✨ 原生 C 多核加速暗房修图 (`修图 / Retouch`)
底层由 `-O3` 多核并行原生 C 引擎 [`src/mr_retouch_dsp.c`](src/mr_retouch_dsp.c) (`mr_retouch_dsp_v8.dll`) 驱动：
* **💆 人像快捷精修套件**：内置 **`肤色均匀 / 去泛红`** 与 **`一键去油光（HSV 精准高光哑光柔肤）`**，以及 **`👁 眼神光提亮`** / **`🦷 牙齿美白`** / **`✨ 去油光/去眼袋`** 一键预设画笔。
* **🌈 镜头紫边/绿边消除 + 相机 RAW 原片导入**：原生 C 高反差边缘色差消除；支持打开/拖入 **`.DNG / .CR2 / .NEF / .ARW / .ORF / .RAF / .RW2`** 相机 RAW 文件（16-bit Bayer CFA `.DNG` 原生 C 毫秒级解拜耳）。
* **🧱 多重局部蒙版栈 · 几何透视校正 · 杂物智能消除 · 导出画框工坊**：支持多蒙版叠加（60 FPS 手绘画笔/线性/径向/亮度/吸管选色）、自由角度旋转拉直 + 水平/垂直透视纠偏 + 自动防黑边、`🪄 杂物消除笔`、三色轮、4 通道样条曲线、PS 9 档可选颜色、8 色 HSL、`.cube` 3D LUT、拍立得/徕卡白框、自定义水印与 `2×` Lanczos-3 HD 超清放大导出。

![MR Studio Portrait Quick-Retouch, CA Defringe & 16-bit Camera RAW](docs/screenshots/mr_v3_retouch_portrait_zh.png)

### 3. 🎬 专业多轨视频剪辑与动态漫 (`剪辑 / Video`)
* **🎵 声波自动识别鼓点打点 + 手动卡点标记 (`M`) + 音频淡入淡出**：支持 **`⚡ 自动打点`** 一键识别鼓点与 **`◆ 打点 (M)`** 手动标记（时间轴磁吸对齐）；支持单个视频片段与 BGM 独立 **`音频淡入/淡出 (s)`**，配合 `0.25×~4×` 变速与倒放流畅出片。
* **✨ `T1` 多段字幕 5 款花字样式模板**：支持经典白字黑边、动漫明黄黑边、赛博霓虹青光、电影暖金字幕、热血红边大字，实时监视器预览与 MP4 导出像素级一致。
* **🔊 0 延迟音画同步预览 · 异步防抖抽帧 · 三模块动态回写**：后台静默预混 `winmm.dll` 音画同步预览、异步防抖拖红针、鼠标拖边修剪与 `V1` 拖拽换序、`V2` 画中画自定义起止关键帧、联动【修图】专属预设与 `.cube` 3D LUT、8 FPS 洋葱皮逐帧手绘特效、转场 (`xfade`)、SRT 导入导出、FFT 降噪与 EBU R128 响度均衡。

![MR Studio Audio Beat Markers, Neon Styled Subtitles & 4-Track Timeline](docs/screenshots/mr_v3_video_beats_sub_zh.png)

---

## 目录结构

```text
MR-Studio/
├── src/
│   ├── MRHost.cs            # Windows x64 原生独立启动壳（C#）
│   └── mr_retouch_dsp.c     # 原生 C (-O3 + Win32 Threadpool) 多核暗房调色、RAW 解码与 2× 放大内核
├── mr_app/                  # PyQt5 应用核心（COW 图层引擎、PSD、修图工坊、多轨剪辑、中英双语 i18n）
├── assets/                  # MR 应用图标与启动图资源
├── docs/screenshots/        # 界面预览截图
├── build.bat                # 一键编译 mr_retouch_dsp_v8.dll 与 MR.exe
└── README.md
```

## 从源码构建 (Windows x64)

1. 准备包含 Python 3.13 + PyQt5 + Qt5 + FFmpeg 的 `runtime/` 运行环境（可直接从 [Releases](https://github.com/Kongxr08/MR-Studio/releases) 中的便携版获取）。
2. 安装 MSYS2 MinGW64 (`gcc`) 与 Windows 自带 `.NET Framework 4.0` (`csc.exe`)。
3. 运行 `build.bat` 即可生成 `mr_app\mr_retouch_dsp_v8.dll` 与 `MR.exe`。
