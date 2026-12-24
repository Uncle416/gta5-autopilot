# 自动测试 Agent

`autotest/` 是独立的测试程序，用来测驾驶 Agent，不参与驾驶。它像玩家一样在 Num6 里输入、回复确认，再根据游戏状态和固定规则判定结果。判定不交给模型。

```bash
python -m autotest                                  # 预设模型回复，离线、免费、可重复
python -m autotest --live                           # 真实语言模型，需要密钥，可能计费
python -m autotest --case crazy-mode --live --repeat 3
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

## 增加用例

编辑 `autotest/cases.json`。`scenes` 写周围车辆（`ahead`、`right` 为相对本车的米数）、红灯和画面描述。`cases` 的每一步包括：

- `scene`：切换场景，不写则沿用上一步。
- `say`：输入的话。
- `model`：预设模式下模型依次给出的工具调用。建议写入实测中出现过的错误回复。
- `expect`：`phase`（confirm / clarify / done）、`style`、`dest`、`nav`、`reply_has`、`reply_lacks`、`planner_saw`（交给模型的实测数据）、`live_reply`（正则，仅 `--live` 检查）。
