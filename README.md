# MR Studio — 漫画绘制 · 暗房修图 · 多轨剪辑三合一独立桌面工坊

**MR Studio (`MR.exe`)** 是一款面向漫画创作、插画渲染、照片暗房精修与动态漫多轨视频剪辑的 **100% 独立 Windows 桌面应用**（支持一键中/英双语切换，零外部依赖）。

> **直接下载绿色便携版（推荐）**：前往本仓库右侧 **[Releases v1.0.0](https://github.com/Kongxr08/MR-Studio/releases/tag/v1.0.0)** 下载 [`MR-Portable-Win64.tar.xz`](https://github.com/Kongxr08/MR-Studio/releases/download/v1.0.0/MR-Portable-Win64.tar.xz)（44.7 MB，Windows 11 右键直接解压，Windows 10 可运行自带命令 `tar -xf MR-Portable-Win64.tar.xz` 或使用 7-Zip/WinRAR 解压），解压后直接双击 **`MR-Studio\MR.exe`** 即可运行（已内置精简 Python 3.13、PyQt5/Qt5、原生 C 加速库与 FFmpeg，无需安装任何环境）。

---

## 核心功能亮点

### 1. 🎨 漫画绘制与插画渲染 (`绘画 / Draw`)
* **全套漫画与渲染画笔**：草稿铅笔、锋利压感 G 笔、防白边智能油漆桶 + 套索闭合铺色、45° 印刷网点笔、赛璐璐硬边笔、柔喷枪、晕染笔、吸管与自由变形 (`Ctrl+T`)。
* **专业多图层控制**：独立添加/复制/重命名/删除图层、混合模式（`Normal / Multiply / Screen / Overlay / Add Glow`）、锁透明 (`Alpha Lock`)、剪贴蒙版 (`Clip Alpha`)、单独绘制 (`Solo`)、向下合并/合成到新层/全部合并，完整支持 `.mrp` 分层工程保存与无损导出。
* **漫画完稿套件**：一键白底线稿提取透明层、台词气泡框与传统竖排/横排文字、300 DPI 集中线/速度线/渐变网点纸/标准分格框、悬浮置顶参考图吸色窗、后台静默防崩溃自动保存。

![MR Studio Manga Drawing Suite](docs/screenshots/mr_manga_suite_zh.png)

### 2. ✨ 原生 C 加速专业暗房修图 (`修图 / Retouch`)
底层由 `-O3` 原生 C 加速引擎 [`src/mr_retouch_dsp.c`](src/mr_retouch_dsp.c) 驱动：
* **全局光影与直方图暗房**：实时 RGB/明度直方图、`✨ 自动光影` 一键直方图曝光与白平衡校准、3 组实时 `A / B / C` 方案快照切换、`1:1` 像素级双击缩放、高光过曝红斜纹 & 死黑暗部蓝区溢出警告。
* **电影级调色与曲线**：4 通道单调三次样条曲线 (`RGB/R/G/B`)、DaVinci 风格三段式色彩分级三色轮（阴影/中间调/高光）、Photoshop 9 档可选颜色 (`CMYK`)、8 色系独立 HSL、标准 `.cube` 3D LUT 导入与烘焙导出、自定义预设库与后台多线程批量套用导出。
* **5 模式智能局部蒙版 & 局部塑形**：支持 **`🖌 手绘画笔蒙版`**（涂抹/橡皮/清空/画笔大小）、线性渐变镜、径向聚光灯、亮度范围蒙版与吸管选色蒙版（带实时红区预览），内置局部曝光/对比/饱和/冷暖/色相/**局部清晰/纯明度抗光晕局部锐化/局部光学虚化 Bokeh**；左侧配备祛痘消除、仿制图章、液化推拉/大眼/瘦脸/还原、减淡加深与裁剪构图。
* **智能抠图 & `2×` 超清放大导出**：原生 C 智能主体抠图与立绘贴纸白边；导出支持勾选 **`2× 高清放大导出`**（抗振铃可分离 Lanczos-3 + 边缘微细节重建）。

![MR Studio Darkroom Brush Mask & Quick Tools](docs/screenshots/mr_retouch_brushmask_zh.png)

![MR Studio 3-Way Color Grading Wheels & PS Selective Color](docs/screenshots/mr_retouch_grading_zh.png)

### 3. 🎬 专业多轨视频剪辑与动态漫 (`剪辑 / Video`)
* **三模块无缝串联联动**：绘画成图/独立图层/抠图贴纸一键送入剪辑或修图；在剪辑监视器内可直接手绘、液化修图、定格帧精画，或一键发起【剪辑 ⇄ 绘画/修图】动态回写联动。
* **多轨 NLE 与动态漫特效**：V1 主视频轨 + V2 画中画/立绘关键帧动画轨（滑入/弹入/说话轻跳/震屏/悬浮）+ A1 真实声波轨 + BGM 配乐；支持 **8 FPS 洋葱皮逐帧手绘特效**、转场 (`xfade`)、动态漫运镜、SRT 字幕导入导出、FFT 降噪与 EBU R128 响度均衡、后台非阻塞 MP4/GIF 渲染与无损极速截取 (`-c copy`)。

---

## 目录结构

```text
MR-Studio/
├── src/
│   ├── MRHost.cs            # Windows x64 原生独立启动壳（C#）
│   └── mr_retouch_dsp.c     # 原生 C (-O3) 暗房调色、局部蒙版、抗光晕锐化与 Lanczos-3 2× 放大内核
├── mr_app/                  # PyQt5 应用核心（绘画引擎、修图工坊、多轨剪辑、中英双语 i18n）
├── assets/                  # MR 应用图标与启动图资源
├── docs/screenshots/        # 界面预览截图
├── build.bat                # 一键编译 mr_retouch_dsp_v5.dll 与 MR.exe
└── README.md
```

## 从源码构建 (Windows x64)

1. 准备包含 Python 3.13 + PyQt5 + Qt5 + FFmpeg 的 `runtime/` 运行环境（可直接从 [Releases](https://github.com/Kongxr08/MR-Studio/releases) 中的便携版获取）。
2. 安装 MSYS2 MinGW64 (`gcc`) 与 Windows 自带 `.NET Framework 4.0` (`csc.exe`)。
3. 运行 `build.bat` 即可生成 `mr_app\mr_retouch_dsp_v5.dll` 与 `MR.exe`。
