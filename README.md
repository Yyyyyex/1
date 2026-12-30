# 随行翻译气泡 · TransBubble

在 Windows 上阅读外语时，把鼠标停在段落上，译文就会浮在原文旁边。图片、扫描件和视频画面也可以框选翻译。

**[下载 Windows 单文件版](https://github.com/Yyyyyex/1/releases/latest/download/TransBubble.exe)**　·　[发布记录和校验文件](https://github.com/Yyyyyex/1/releases/latest)　·　[使用手册](docs/manual.md)　·　[更新记录](CHANGELOG.md)

![悬停翻译示意，显示等待动画和译文气泡](docs/images/translation.gif)

## 开始使用

1. 在 Windows 10 或 11 x64 上，将 `TransBubble.exe` 放到可写的独立文件夹，双击启动。无需安装 Python。
2. 在「接口设置」中选择翻译服务。云端服务需要自己的密钥；本地模式可使用已运行的 Ollama 和已下载的模型。测试连接后点「应用设置」。
3. 选好语言，点击「开始使用」。程序进入系统托盘后，把鼠标停在一段外语上即可。左键点击托盘图标暂停或恢复，右键打开菜单。

**从旧版升级**　先从托盘退出旧程序。保留原目录中的配置与历史文件，只替换可执行文件。旧版若名为 `TransBubble-UI.exe`，请改用新版 `TransBubble.exe`，并检查原有快捷方式和开机启动路径。

> 云端翻译会把待译文字发送至所选服务商。可在「设置 → 隐私与排除」中跳过敏感窗口。配置、历史、生词本及日志可能包含私人内容，请勿公开上传。提交问题时请先遮盖密钥、请求头和私人文本。

## 桌面悬浮开关

v1.7.0 起，点击「开始使用」后，桌面右侧默认出现悬浮气泡。**单击即可暂停或恢复自动翻译**，绿色对勾表示开启，橙色双竖线表示暂停。拖动可以调整位置，松手后程序会记住新位置。

如果 5 分钟没有点击或拖动开关，24 颗小泡会向上飘散，开关随后淡化并半隐藏到最近的屏幕侧边。鼠标靠近即可展开，自动翻译状态保持不变。框选截图时，开关会暂时隐藏。

![桌面开关演示，已快进五分钟等待时间](docs/images/floating.gif)

不需要悬浮气泡时，在「设置 → 气泡外观」中关闭「桌面悬浮开关」，或右键托盘图标取消「显示桌面悬浮开关」。

## 托盘状态

海盐薄荷图标在翻译时显示流动高光，暂停时带橙色暂停标记，当前翻译失败时带红色叹号。将鼠标停在托盘图标上可以查看状态文字。

![海盐薄荷图标在运行、翻译、暂停和失败时的变化](docs/images/tray.gif)

## 快捷键

| 操作 | 默认按键 | 发生冲突时按顺序尝试 |
| --- | --- | --- |
| 暂停或恢复自动翻译 | `Ctrl+Alt+P` | `Ctrl+F8` → `Ctrl+Alt+Shift+P` |
| 打开设置 | `Ctrl+Alt+S` | `Ctrl+F7` → `Ctrl+Alt+Shift+S` |
| 翻译选中文字或剪贴板 | `Ctrl+Alt+T` | `Ctrl+Alt+Shift+T` |
| 框选截图翻译 | `Ctrl+Alt+R` | `Ctrl+Alt+Shift+R` |
| 查看或关闭全文 | `F9` | |
| 收起气泡、关闭全文或取消框选 | `Esc` | |

从主页进入「快捷键」查看本机实际生效的组合。若显示「未生效」，仍可使用托盘菜单。释放冲突后，重新启动程序即可再次注册。

## 功能与界面

- **多语言阅读**　支持 20 种语言、自动识别、双向切换、术语表和翻译风格。可用 OpenAI 兼容服务、DeepL、Google Cloud Translation 或 Ollama。
- **文字识别**　优先读取控件中的文字，必要时使用 Windows OCR。可在设置里管理识别语言包。
- **阅读气泡**　译文优先显示。移到图标上查看操作提示，切换原文、复制、重试或换模型。支持深浅主题、字号、宽度及位置预览。
- **学习与记录**　按需开启英文单词解释，可导出历史和生词本到 CSV 或 Anki，并设置每日字符上限。

![主页中的互动浮泡](docs/images/bubbles.gif)

<details>
<summary>查看主页、外观预览和快捷键页面</summary>

![主页示例](docs/images/home.png)
![气泡外观设置](docs/images/appearance.png)
![快捷键示例，具体组合取决于本机占用情况](docs/images/shortcuts.png)

</details>

## 从源码运行

使用 Windows x64、Python 3.12 和 PowerShell，在仓库根目录执行下列命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe trans_bubble.py --mock
```

`--mock` 通过模拟译文体验界面。正常使用时去掉该参数。运行测试或打包前先退出已有实例。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
powershell -ExecutionPolicy Bypass -File .\build.ps1 -Python .\.venv\Scripts\python.exe
```

桌面集成测试需要交互式 Windows 会话。开发依赖包含 PyInstaller 和生成多尺寸图标所需的 `resvg-py`。构建脚本生成 `dist\TransBubble.exe`，输出 SHA-256，并使用临时配置离线自检。发布版未做代码签名，可对照同一 Release 的 `SHA256SUMS.txt` 检查文件。

```powershell
Get-FileHash .\TransBubble.exe -Algorithm SHA256
```

[设置与故障排查](docs/manual.md) · [设计方案](设计方案.md) · [测试文档](翻译测试文档.md) · [反馈问题](https://github.com/Yyyyyex/1/issues)
