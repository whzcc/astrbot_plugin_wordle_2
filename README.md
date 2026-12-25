# Wordle 猜单词 3.0

统一指令版和消息版，保留市场 ID `Raven95676, whzc/astrbot_plugin_wordle_2_cmd`。
面向 AstrBot 4.30.5（版本声明 >=4.30.5,<5；其他版本及平台仍需验证）。

- `/猜单词` 或 `/猜单词 开始 6`：开始游戏（默认 5 字母）。
- `/猜单词 提示`、`/猜单词 结束`。
- 普通关键词消息监听默认关闭，开启后支持“猜单词”“猜单词 6”“猜单词提示”“猜单词结束”。
- 游戏中发送正确长度英文单词。默认直接发送英文猜词即可；可开启 require_wake_for_guess 强制唤醒。这与普通关键词监听开关独立。
- AI 工具默认开启，支持用户明确要求的开始、猜词、提示和结束操作。指令与 AI 工具可独立关闭。
- 自定义词库位于 wordlist/，JSON 文件格式保留原有词条及“中释”；额外拼写规则使用分号分隔的完整匹配正则。
- 游戏按 AstrBot 会话隔离，4 小时无操作自动过期。不会记录答案到日志。

旧消息版请先停用/卸载后安装本仓库，复制自定义词表及配置，运行中游戏不会迁移。

来源：[原始 Wordle 插件](https://github.com/Raven95676/astrbot_plugin_wordle)，词表来自 [nonebot-plugin-wordle](https://github.com/noneplugin/nonebot-plugin-wordle)。保留原项目 AGPL-3.0 许可与贡献者署名。

依赖在 requirements.txt 声明，不运行时安装。图片使用内存字节发送，不创建临时文件；如无原字体，使用 Pillow 内置字体。保留已有字体资源；如果字体文件不存在，将自动使用 Pillow 内置字体。
