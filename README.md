# MR Studio — 漫画绘制 · 暗房修图 · 多轨剪辑三合一独立桌面工坊

**MR Studio (`MR.exe`)** 是一款面向漫画创作、插画渲染、照片暗房精修与动态漫多轨视频剪辑的 **100% 独立 Windows 桌面应用**（支持一键中/英双语切换，零外部依赖，v2.0.0 通过 82/82 项全量端到端自动化验证）。

> **直接下载绿色便携版（推荐）**：前往本仓库右侧 **[Releases v2.0.0](https://github.com/Kongxr08/MR-Studio/releases/tag/v2.0.0)** 下载 [`MR-Portable-Win64-v2.0.0.tar.xz`](https://github.com/Kongxr08/MR-Studio/releases/download/v2.0.0/MR-Portable-Win64-v2.0.0.tar.xz)（约 45 MB，Windows 11 右键直接解压，Windows 10 可运行自带命令 `tar -xf MR-Portable-Win64-v2.0.0.tar.xz` 或使用 7-Zip/WinRAR 解压），解压后直接双击 **`MR-Studio\MR.exe`** 即可运行（已内置精简 Python 3.13、PyQt5/Qt5、原生 C 加速库 `mr_retouch_dsp_v6.dll` 与 FFmpeg，无需安装任何环境）。

---

## 核心功能亮点 (v2.0.0)

### 1. 🎨 漫画绘制与插画渲染 (`绘画 / Draw`)
* **全套漫画与渲染画笔**：草稿铅笔、锋利压感 G 笔、防白边智能油漆桶 + 套索闭合铺色、45° 印刷网点笔、赛璐璐硬边笔、柔喷枪、晕染笔、吸管与自由变形 (`Ctrl+T`)。
* **🔄 画布自由旋转 + 实时对称尺 (v2.0 新增)**：画布底部精简控制栏支持 **`-180° ~ +180°`** 自由旋转（滑杆 / `↺-15°` / `↻+15°` / `0° 回正` / 按住 **`R` + 鼠标左键拖拽旋转**）；内置 **`┆ 垂直镜像`** 与 **`✦ 6瓣放射`** 实时青色对称尺，全系画笔同步多轴绘制。
* **✂️ 局部选区工具 (v2.0 新增)**：支持 **矩形框选 / 自由套索 (`L`)** 与实时动态蚂蚁线；所有画笔、橡皮、油漆桶、套索铺色自动严格裁切在选区内；支持 **`反选 (Ctrl+Shift+I)`**、**`清空选区 (Delete/Backspace)`**、**`取消选区 (Ctrl+D)`** 与 **`选区局部变形 (Ctrl+T)`**。
* **专业多图层控制 & 漫画完稿套件**：独立图层增删改查、混合模式、锁透明 (`Alpha Lock`)、剪贴蒙版 (`Clip Alpha`)、单独绘制 (`Solo`)、合成到新层/全部合并、`.mrp` 分层工程保存；内置白底线稿提取透明层、台词气泡竖排/横排文字、300 DPI 集中线/速度线/渐变网点纸/标准分格框与悬浮置顶参考图吸色窗。

![MR Studio v2.0 Drawing Rotation, 6-Way Symmetry & Selection](docs/screenshots/mr_draw_sym_sel_zh.png)

### 2. ✨ 原生 C 加速专业暗房修图 (`修图 / Retouch`)
底层由 `-O3` 原生 C 加速引擎 [`src/mr_retouch_dsp.c`](src/mr_retouch_dsp.c) (`mr_retouch_dsp_v6.dll`) 驱动：
* **🧱 多重独立局部蒙版图层栈 (v2.0 新增)**：支持同时叠加多个独立蒙版（手绘画笔蒙版 / 线性渐变 / 径向聚光灯 / 亮度范围 / 吸管选色），每层独立保存自己的手绘蒙版与全套曝光、饱和、色相、局部清晰、纯明度抗光晕锐化、光学虚化 Bokeh 参数，支持独立开关与实时红区预览。
* **📐 自由角度旋转拉直 & 透视校正 + 🪄 智能杂物消除笔 (v2.0 新增)**：裁剪模式内置 `-45°~+45°` 旋转拉直、水平/垂直梯形透视纠偏与自动防黑边内缩；新增大面积 `🪄 杂物消除笔`（原生 C 多尺度洋葱皮 + 泊松光影平滑无痕修补）。
* **🖼️ 专业导出设置工坊 (v2.0 新增)**：支持 JPG/PNG/WebP、压缩质量、原图 / `2×` Lanczos-3 HD 超清放大 / 4K / 2048px 社媒尺寸、**极简拍立得/徕卡暗房白框 + 底部文字** 与 **自定义画师水印**。
* **全局光影与电影级调色**：实时 RGB/明度直方图、`✨ 自动光影`、`A / B / C` 方案快照、`1:1` 像素缩放与溢出警告、4 通道样条曲线、DaVinci 三色轮、Photoshop 9 档可选颜色 (`CMYK`)、8 色系 HSL、`.cube` 3D LUT 导入/导出、智能主体抠图与后台多线程批量套用。

![MR Studio v2.0 Retouch Multi-Mask, Perspective & Magic Eraser](docs/screenshots/mr_retouch_v6_zh.png)

### 3. 🎬 专业多轨视频剪辑与动态漫 (`剪辑 / Video`)
* **🔊 音画同步实时预览播放 (v2.0 新增)**：自动混合 V1 原声与 BGM，调用 Windows 原生 `winmm.dll` 毫秒级对位同步播放。
* **✂️ 时间轴直接拖边修剪 + 拖拽换序 + 磁吸对齐线 (v2.0 新增)**：鼠标移至轨道块边缘 `↔` 直接拖边裁时长；`V1` 片段主体支持鼠标直接水平拖拽换序并自动触发金色磁吸参考线。
* **💬 T1 独立多段字幕轨 + V2 自定义起止关键帧 (v2.0 新增)**：新增顶部 `T1 字幕轨` 支持任意时间段多条独立字幕；V2 画中画新增自由设定起点→终点 `X / Y / 缩放 / 透明度` 缓动关键帧。
* **🎨 联动修图预设/`.cube` 3D LUT & 三模块动态回写**：在剪辑内可直接套用【修图】专属预设与 `.cube` 3D LUT、直接在监视器手绘/液化修图/定格帧精画、发起【剪辑 ⇄ 绘画/修图】动态回写联动，支持 **8 FPS 洋葱皮逐帧特效**、转场 (`xfade`)、SRT 字幕、FFT 降噪与 EBU R128 响度均衡及后台非阻塞 MP4/GIF/无损截取导出。

![MR Studio v2.0 4-Track Video NLE Timeline & Shared LUT](docs/screenshots/mr_video_v6_zh.png)

---

## 目录结构

```text
MR-Studio/
├── src/
│   ├── MRHost.cs            # Windows x64 原生独立启动壳（C#）
│   └── mr_retouch_dsp.c     # 原生 C (-O3) 暗房调色、多蒙版、透视矫正、智能消除与 Lanczos-3 2× 放大内核
├── mr_app/                  # PyQt5 应用核心（绘画引擎、修图工坊、多轨剪辑、中英双语 i18n）
├── assets/                  # MR 应用图标与启动图资源
├── docs/screenshots/        # 界面预览截图
├── build.bat                # 一键编译 mr_retouch_dsp_v6.dll 与 MR.exe
└── README.md
```

## 从源码构建 (Windows x64)

1. 准备包含 Python 3.13 + PyQt5 + Qt5 + FFmpeg 的 `runtime/` 运行环境（可直接从 [Releases](https://github.com/Kongxr08/MR-Studio/releases) 中的便携版获取）。
2. 安装 MSYS2 MinGW64 (`gcc`) 与 Windows 自带 `.NET Framework 4.0` (`csc.exe`)。
3. 运行 `build.bat` 即可生成 `mr_app\mr_retouch_dsp_v6.dll` 与 `MR.exe`。
