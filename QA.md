# 发布前验收（未放行）

Python 3.12 / AstrBot 4.30.5。11 项自动化测试通过，包括重复字母、重复猜词、提示、词库、45 字母棋盘渲染、正则超时、真实框架导入、触发过滤、AI 工具执行及去重。
真实 CoreLifecycle / WebChat adapter / 事件队列与附件序列化中，测试开始、提示、跨会话隔离、继续游戏、重复猜测、错误长度、猜中、45 字母游戏、可选关键词监听与结束游戏。使用旧仓库的全部 11 份 JSON 词表；20,198 个不同单词，实际可用词长 2–45；原始大字体尚未实测，使用 Pillow 回退。图片可解码。
尚未接入实际模型调用、真实消息平台群聊/私聊、完整安装升级/重启/卸载与市场迁移。不得正式发布。重现：`python -m unittest discover -s tests -v`；跨插件 WebChat smoke 见天气项目 QA 分支 `tests/integration/webchat_smoke.py`。
