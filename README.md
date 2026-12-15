# Seedream 微信表情包

从有序原图或已授权的 Seedream 生成任务制作 240 PNG、配套图、文案与 ZIP。使用方式见 [技能入口](SKILL.md) 和 [清单格式](references/workflow.md)。

```sh
python3 scripts/seedream_wechat_pack.py --prompt-file 提示词.json --project-dir 新专辑 --dry-run
python3 scripts/seedream_wechat_pack.py --prompt-file 提示词.json --project-dir 新专辑 \
  --raw-dir 原始目录 --art-dir 定稿配套 --skip-generate --transparent-mode remove
```

预检不扣费，离线处理只依赖 Python 与 Pillow。没有正式配图时生成的本地排版会标记为草稿。以后执行旧命令请注意，不加执行选项时只预检。明确要求付费文生图并确认数量、模型和预算后才传 `--generate --max-calls N`。缺图、同名输出或检查失败时请按错误信息核对，不自动重新生成。
