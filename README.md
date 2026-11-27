# LTC Player

基于 **LTC（SMPTE 时间码）音频**驱动 **Resolume Arena** 的 Cue 播放器。把 Arena 操作录制成按时间码编排的 Cue，播放时按时间码精确触发，实现灯光/视觉演出的自动同步。

- 软件版本：`v1.0.0`（显示在主窗口左下角）
- 平台：Windows 10/11

---

## 功能特性

- **LTC 时间码输出**：通过选定的音频输出设备（建议虚拟声卡，如 VB-Cable）向 Arena 发送 SMPTE LTC，Arena 据此同步时间轴。
- **歌曲播放**：加载音频文件作为演出背景音乐，时间码与歌曲进度绑定。
- **Cue 录制**：监听 Arena 回推的 OSC，把你的操作（切列 / 切 Clip / 清层 / 全停 / 图层不透明度、BPM 等）按时间码录制成 Cue。
- **Cue 回放**：按时间码逐条精确触发，透明度变化做平滑插值，回放时自动高亮当前触发的 Cue 行。
- **一键记录当前 Clip**：在歌曲当前播放位置直接抓取 Arena 当前选中的 Clip 生成 Cue，无需打开编辑对话框（按钮位于「● 录制操作」右侧）。
- **Ableton Link 同步**：接入 Link 网络，BPM 跟随并同步推给 Arena。
- **触发校准**：可对每个 Cue 设置触发偏移（正=提前，负=滞后），补偿 Arena 响应与声卡延迟。
- **开发者选项**：勾选后输出诊断 JSON（`opacity_diag.json` / `record_diag.json`）与 `crash.log`，用于排查问题；日常关闭不产生任何调试文件。

---

## 环境要求

- Python 3.10（开发运行）
- 依赖见 `requirements.txt`：`PySide6`、`numpy`、`sounddevice`、`soundfile`、`python-osc`、`aalink`

---

## 快速开始

### 方式一：直接运行打包好的 exe
1. 下载单文件版 `LTCPlayer.exe`（约 59 MB，无需安装）。
2. 双击运行。若被 Windows SmartScreen 拦截、提示「未知发布者」（自签名证书仅在本机受信任），点「仍要运行」。
3. 首次运行会在系统中注册配置（端口、设备等）。

### 方式二：从源码运行
```bat
:: 首次会自动创建虚拟环境并安装依赖，之后直接启动
run.bat
```
或手动：
```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

> 若提示 `DLL load failed`，请安装 [Microsoft Visual C++ Redistributable](https://aka.ms/vs/17/release/vc_redist.x64.exe)。

---

## 使用流程

### 1. 连接 Arena
在 Arena 的 `Preferences → OSC` 中：
- 开启 **OSC Input**（默认接收端口 `7000`，本程序向此端口发送指令）。
- OSC Output 输出预设选择 **"Output All OSC Messages"**，目标 IP 设为运行本程序的机器，端口设为本程序的监听端口（默认 `7001`）。只有这样，MIDI / 鼠标等外部触发引起的状态变化才会被 Arena 回推，本程序才能录制到。

> Arena 端输出预设务必选 **Output All OSC Messages**，否则列触发、组内操作等回推会缺失。

### 2. 配置音频与时间码
- **歌曲输出设备**：选播放背景音乐的设备（真实声卡）。
- **LTC 输出设备**：选连到 Arena 的设备（建议虚拟声卡，如 `CABLE Input`）。设备只在播放期间占用，停止后立即释放，不会长期锁住虚拟声卡。
- 在 Arena 中把时间码源设为 LTC（音频输入对应虚拟声卡的 `CABLE Output`）。

### 3. 录制 Cue
1. 打开歌曲，点击「录制」。
2. 按演出顺序在 Arena 中操作：切列、切 Clip、拖图层透明度、改 BPM 等。
3. 操作会按当前时间码记录为 Cue，显示在 Cue 编排表里。
4. 再次点击「录制」停止。工程会随歌曲保存。

也可用「**＋ 记录当前 Clip**」快速打点：在歌曲当前播放位置，直接抓取 Arena 当前选中的 Clip 生成一条 Cue（需已开启 OSC 监听，并在 Arena 中点选过 Clip）。

录制规则说明：
- 图层不透明度的 0→1 渐变会被完整记录（起点 + 采样帧 + 终点），回放时平滑插值，不会从 0 直跳 1。
- 普通操作（切列 / Clip / 清层 / 全停）相同地址+参数的重复回推会自动去重，避免回放连发。

### 4. 回放
- 点击「播放」，歌曲与 LTC 同步前进，到达 Cue 时间码时自动触发。
- **暂停后再点「播放」会从当前位置继续**；歌曲播放结束后再点「播放」则从头开始。
- 回放中 Cue 表会自动高亮当前触发的那一行。
- 选中某行 Cue 可在右侧编辑触发偏移（正=提前触发，负=滞后），用于精校准。

### 5. 开发者选项（排查问题用）
侧栏「事件日志」上方的勾选框：
- **关闭**（默认）：不写任何诊断文件。
- **开启**：回放/录制时在「最近打开文件的目录」（无则用户主目录）生成：
  - `opacity_diag.json`：回放实际发给 Arena 的每个透明度值与时间。
  - `record_diag.json`：录制时收到的原始 OSC 事件。
  - `crash.log`：异常崩溃堆栈。

遇到「透明度没推到 1 / 触发丢失 / 卡顿」时，开启后复现一次，把对应 JSON 发给开发者即可定位。

---

## 项目结构

```
timecode-player/
├── main.py                 # 启动入口（图标、崩溃处理、资源路径）
├── requirements.txt        # Python 依赖
├── run.bat                 # Windows 一键运行（自动建 venv + 装依赖 + 启动）
├── LTCPlayer.spec          # PyInstaller onedir 打包配置（带 _internal 目录）
├── LTCPlayer_onefile.spec  # PyInstaller 单文件打包配置（单个 exe）
├── resources/
│   └── app.ico             # 应用图标
├── core/
│   ├── ltc.py              # LTC 时间码生成
│   ├── audio.py            # 音频输出（歌曲 + LTC）
│   ├── osc_in.py           # OSC 监听（Arena 回推 → 录制）
│   ├── osc_out.py          # OSC 发送（→ Arena 触发）
│   ├── record.py           # Cue 录制逻辑（去重、透明度采样）
│   ├── cues.py             # Cue 数据结构与回放调度
│   ├── project.py          # 工程读写
│   └── link_sync.py        # Ableton Link BPM 同步
├── ui/
│   ├── main_window.py      # 主界面
│   ├── cue_dialog.py       # Cue 编辑对话框
│   ├── theme.py            # 界面样式
│   └── waveform.py         # 波形显示
├── tools/                  # 开发/诊断脚本（OSC 抓包、透明度往返测试等）
│   ├── deploy.ps1          # 一键构建两个版本 + 部署到工作区外
│   └── sign.ps1            # 自签名证书生成/导入 + 给 exe 签名
└── generated-images/       # 图标源图
```

---

## 打包与部署

推荐用一键脚本，它会构建两个版本、复制到工作区外并自动签名：

```powershell
powershell -ExecutionPolicy Bypass -File tools\deploy.ps1
```

脚本依次完成：

1. 构建目录版 → 部署到 `%LOCALAPPDATA%\Programs\LTCPlayer\`；
2. 构建单文件版 → 复制到 `%LOCALAPPDATA%\Programs\LTCPlayerOnefile\LTCPlayer.exe`；
3. 调用 `tools\sign.ps1` 打自签名证书（首次自动生成并导入当前用户的受信任存储），消除 Windows「无法验证发布者」提示。

手动打包：

```bash
.venv\Scripts\python -m PyInstaller LTCPlayer.spec --noconfirm          # → dist\LTCPlayer\LTCPlayer.exe（含 _internal）
.venv\Scripts\python -m PyInstaller LTCPlayer_onefile.spec --noconfirm  # → dist\LTCPlayer.exe（单文件）
```

> **重要**：exe 必须放在工作区（`E:\Traecode\...`）**之外**运行。放在工作区内启动后进程会被降为 Low 完整性，单文件版会因无法创建临时目录而启动失败（`could not create temporary directory`）。因此也不要直接双击 `dist\` 里的 exe。

---

## 常见问题

**Q：虚拟声卡（CABLE）老是被占用？**
A：本程序已改为「播放时才占用、停止后立即释放」。若仍被占用，通常是 Arena / OBS / 浏览器 / MIXLINE 等其他软件持有该设备，关闭对应软件的音频输出即可。

**Q：提示 `Error opening OutputStream: Device unavailable [PaErrorCode -9985]`？**
A：该设备当前不可用：被其它程序独占、已断开或被禁用。关闭占用它的程序后重试；若刚插拔过设备，请在输出设备下拉里重新选一次（设备序号可能已变化）。程序在「系统默认输出」下会自动切换到其它可用设备，明确指定设备时则只使用你所选的那一台。

**Q：回放时透明度没归 0 / 不流畅？**
A：开启「开发者选项」复现一次，把生成的 `opacity_diag.json` 发来定位；旧工程可能存在重复 Cue，建议重新录制。

**Q：列触发 / MIDI 触发没录到？**
A：确认 Arena OSC Output 预设选了 **Output All OSC Messages**，且输出目标端口与本程序监听端口一致（默认 `7001`）。开启开发者选项后，未识别的 OSC 地址会在事件日志中标注 `录制·未识别`。

---

## License

个人项目，按需使用。
