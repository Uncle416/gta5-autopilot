# 自动测试 Agent

`autotest/` 是独立的测试程序，用来测驾驶 Agent，不参与驾驶。它像玩家一样在 Num6 里输入、回复确认，再根据游戏状态和固定规则判定结果。判定不交给模型。

```bash
python -m autotest                                  # 预设模型回复，离线、免费、可重复
python -m autotest --live                           # 真实语言模型，需要密钥，可能计费
python -m autotest --live --vary 4                  # 再让模型给每句话换最多 4 种说法，主动找漏洞
python -m autotest --case crazy-mode --live --repeat 3
python -m autotest --live --case crazy-mode --replace 确认 行啊    # 复现某一种说法
```

全部通过时退出码为 0，否则为 1。报告、结果 JSON 和每条用例的通信记录写入 `tools/logs/autotest-<时间>/`，不进 Git。

## 两种模式能说明什么

| | 预设回复 | `--live` |
|---|---|---|
| 程序逻辑：确认、换档、改道、兜底 | 验证 | 验证 |
| 语言模型的理解和判断 | 不验证 | 验证 |
| 视觉模型看真实画面 | 不验证 | 不验证 |
| 插件和游戏内驾驶 | 不验证 | 不验证 |

两种模式都使用 `tools/mock_game.py` 扩展的模拟游戏，不启动 GTA。画面描述是用例里写好的文字。模型接口故障时，用例记为“无法判定”，不算失败。

## 自动换说法

默认模式会把用例里保存的说法（`variants`）全部跑一遍。加上 `--live --vary N` 时，由语言模型现写新说法：

1. 按用例写明的意思（`vary.intent`）生成口语、省略、倒装等说法。
2. 程序去掉重复、过长或不含关键词的句子，再由模型单独核对一遍意思，拿不准的弃用。
3. 每次只换一句话，其余步骤和预期结果不变。
4. 失败的说法会再跑两遍。3/3 是稳定失败，1/3 多半是模型偶然答错。

核对也由模型完成，可能放过意思已变的句子。报告里的失败要先看原话再下结论。确认是漏洞后，把这句话加进 `variants`，以后离线也会测到。

## 增加用例

编辑 `autotest/cases.json`。`scenes` 写周围车辆（`ahead`、`right` 为相对本车的米数）、红灯和画面描述。`cases` 的每一步包括：

- `scene`：切换场景，不写则沿用上一步。
- `say`：输入的话。
- `model`：预设模式下模型依次给出的工具调用。建议写入实测中出现过的错误回复。
- `expect`：`phase`（confirm / clarify / done）、`style`、`dest`、`nav`、`reply_has`、`reply_lacks`、`planner_saw`（交给模型的实测数据）、`live_reply`（正则，仅 `--live` 检查）。
