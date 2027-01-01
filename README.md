<div align="center">

<img src="assets/ly_dock_icon_512.png" width="96" alt="LY-Dock Icon" />

# LY-Dock 液态玻璃程序坞

**对标 macOS Sequoia 与 `liquid-glass-react` 液态光学玻璃质感的 Windows 10/11 低功耗底部 Dock 栏**

![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?logo=windows)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)
![Version](https://img.shields.io/badge/Release-v1.1.1-blue)

<br />

![LY-Dock Promo Poster](promo_video/LY-Dock_Promo_Poster_4K.png)

🎬 [**点击观看 / 下载原生 4K60 液态玻璃实机宣传短片 (MP4)**](https://github.com/yongliangliu050910-oss/LY-Dock/releases/download/v1.1.0/LY-Dock_LiquidGlass_Promo_4K60.mp4)

</div>

---

## 快速下载（普通用户推荐）

无需配置 Python 环境，直接前往 [**Releases 页面**](https://github.com/yongliangliu050910-oss/LY-Dock/releases/latest) 下载 `LY-dock.zip`，解压后双击 `LY-Dock.exe` 即可运行。

> **系统要求**：Windows 10 (2004 及以上版本) / Windows 11。

---

## v1.1 核心特性

1. **Liquid Glass 液态光学折射玻璃**
   - 1:1 移植 `roundedRectSDF` 圆角距离场边缘水滴凸透镜折射、RGB 三通道棱镜微色散与鼠标动态 `135°` 双层镜面高光边框。
   - 基于 Win10 2004+ `WDA_EXCLUDEFROMCAPTURE` 穿透采样，**实时折射正在流动的 Wallpaper Engine 动态壁纸**，不干扰壁纸层；静态壁纸自动帧差休眠（极低 CPU 占用）。
2. **macOS 经典神灯（Genie Effect）最小化 & 直觉级物理手感**
   - **零 DLL 注入 OpenGL 神灯最小化**：64×64 曲面网格硬件加速渲染经典 macOS S 型神灯吸入/弹出与缩放最小化动画，零延迟、不注入任何第三方进程，安全稳定；
   - **单击即启动/唤出**：点一下图标立刻响应，若软件已在后台运行可优先将其窗口唤回前台；
   - **拖拽排序丝滑挤开让位**：在右侧图标上按住左键左右拖动时，图标微微浮起跟手，旁边相邻图标自动以 60fps 弹簧曲线丝滑让开空位，松手平滑落座；
   - **高滞空感抛物线果冻弹跳**：默认 `560ms` 时长、`82%` 跳跃高度（可在设置中自由微调高度与速度并一键实测）。
3. **点击直达网页 + 自动生成/抓取高清图标**
   - 在偏好设置 →「软件与网页直达」点击 **`🌐 + 添加直达网页 (自动生图)`**，无需下载笨重客户端（内置 ChatGPT、Gemini、Claude、DeepSeek、GitHub、Bilibili 等一键快填，支持任意自定义网址），可**离线秒生成专属品牌/首字母 macOS 圆角图标**、**在线抓取网站官方高清图标**或**自选本地图片**，单击直接打开网页。
4. **全套双倍超采样「零白边」系统图标 + 原生 MSIX 无底色原图直提**
   - 左侧全套系统图标以 `512×512 → 256×256` 双倍超采样预乘 Alpha 渲染，内高光严格裁剪于轮廓内部，彻底消除暗色背景下的白边；
   - 原生解析 MSIX / 微软商店打包快捷方式底层 `AppxManifest.xml` 的 `altform-unplated` 高清无底色原图与可执行程序，告别 Win10 蓝色磁贴底板。
5. **明亮高对比度苹果银白偏好设置界面 & 智能全屏/最大化避让**
   - 设置界面采用清晰锐利的 Apple 明亮银白卡片风格；
   - 主屏幕打开**全屏游戏/视频**或**浏览器/软件窗口最大化**时均自动隐藏 Dock（窗口最大化隐藏时，鼠标移至主屏幕最底边可临时唤出 Dock；真全屏游戏时彻底挂起零占用）；
   - 双屏环境下严格锁定在主显示器，达主屏宽度上限自动阻止继续放入，不越界到副屏。

---

## 从源码运行与自行打包

### 1. 克隆仓库并安装依赖

```powershell
git clone https://github.com/yongliangliu050910-oss/LY-Dock.git
cd LY-Dock
pip install -r requirements.txt
```

### 2. 运行与测试

```powershell
# 开发环境直接运行
python main.py

# 运行全链路自动化 QA 测试套件
python tests/test_ly_dock.py
```

### 3. 一键打包绿色便携版

```powershell
pip install pyinstaller

# 构建绿色便携目录 dist/LY-Dock/LY-Dock.exe，并生成干净的可分发压缩包 dist/LY-dock.zip
python build_exe.py --zip
```

---

## 开源协议

本项目源码基于 [MIT License](LICENSE) 开源。图形界面底层依赖的 `PySide6` 遵循 LGPLv3 协议。
