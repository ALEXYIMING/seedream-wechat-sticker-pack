# Seedream 微信表情包

从有序原图或已授权的 Seedream 生成任务制作 240 PNG、配套图、文案与 ZIP。使用方式见 [技能入口](SKILL.md) 和 [清单格式](references/workflow.md)。

## 一键安装

**发给 Agent 安装**。把下面整段复制到支持文件操作的 Agent 对话框里。

```text
请从 https://github.com/ALEXYIMING/seedream-wechat-sticker-pack 安装微信表情技能。
仓库根目录就是技能目录。请以 seedream-wechat-sticker-pack 为技能名，安装到当前 Agent 的用户级技能目录。
同名版本先核对，保留本地修改。检查 SKILL.md、脚本和依赖，告诉我安装路径和用法。只做安装检查，不生成图片或视频。
```

**终端安装**需要 Git 和带 npx 的 Node.js。按工具选一条即可，命令会安装到用户目录并自动确认。已有同名技能请先备份本地修改。

**Codex**

```sh
npx -y skills add ALEXYIMING/seedream-wechat-sticker-pack -g -a codex -y
```

**Claude Code**

```sh
npx -y skills add ALEXYIMING/seedream-wechat-sticker-pack -g -a claude-code -y
```

成功时会列出 1 个技能。新开对话，发送「用 `$seedream-wechat-sticker-pack` 说明离线打包需要哪些素材，先不调用模型。」即可试用。若未识别，重启 Agent 后再试。也可以用 [Codex 内置安装器或手动安装](https://github.com/ALEXYIMING/wechat-sticker-skills/blob/main/INSTALL.md)。

## 离线使用

安装技能不会开通 Seedream 服务，也不需要提供 API 密钥。处理已有原图只需要 Python 3 和 Pillow。在运行脚本的虚拟环境中按需安装依赖。

```sh
python3 -m pip install "Pillow>=9.1"
```

从安装后的技能目录执行 `python3 scripts/seedream_wechat_pack.py --help` 检查入口。下方示例中的输入文件和输出目录请替换为实际路径。付费生图另需 Node.js、已配置的生成器和本次授权，见[清单和离线打包](references/workflow.md)。

```sh
python3 scripts/seedream_wechat_pack.py --prompt-file 提示词.json --project-dir 新专辑 --dry-run
python3 scripts/seedream_wechat_pack.py --prompt-file 提示词.json --project-dir 新专辑 \
  --raw-dir 原始目录 --art-dir 定稿配套 --skip-generate --transparent-mode remove
```

预检不扣费，离线处理只依赖 Python 与 Pillow。没有正式配图时生成的本地排版会标记为草稿。以后执行旧命令请注意，不加执行选项时只预检。明确要求付费文生图并确认数量、模型和预算后才传 `--generate --max-calls N`。缺图、同名输出或检查失败时请按错误信息核对，不自动重新生成。

### Quick install

Use the **Codex** or **Claude Code** command above for a first-time user installation. It requires Git and Node.js with npx. Choose one command, back up any edits to existing skills first, and start a fresh chat after installation. See the [installation guide](https://github.com/ALEXYIMING/wechat-sticker-skills/blob/main/INSTALL.md) for project scope, dependency checks and manual setup. The offline packer uses Python and Pillow. Paid image generation requires a separate provider setup and explicit authorization.
