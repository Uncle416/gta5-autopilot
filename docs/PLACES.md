# Windows 地点试导航

重启导航助手后按 Num6，可以说“去小首尔加油站”或“先去市中心服装店，再去好麦坞便利店”。只说类别时会列出分店。离线时请直接说完整店名。

下表列出 30 个参考位置。它们可能在店内、油泵旁或路边。标了“已验证”的看图核对过，其余未在 Enhanced 实测。Windows 助手会在确认时标注“试导航”。回复“好”后才会发车，回复“不”保留原行程。到达不会自动将坐标标为实测。普通 CLI 仍默认拒绝未实测位置。

| 类型 | 地点 | 采点 ID |
| --- | --- | --- |
| 加油站 | 小首尔加油站（2026-12-26 已验证） | `fuel_seoul` |
| 加油站 | 市中心加油站（2026-12-26 已验证） | `fuel_city` |
| 加油站 | 镜湖公园加油站（2026-12-26 已验证） | `fuel_mirror` |
| 加油站 | 桑迪海岸加油站 | `fuel_sandy` |
| 加油站 | 葡萄籽加油站 | `fuel_grape` |
| 加油站 | 佩立托湾加油站 | `fuel_paleto` |
| 便利店 | 好麦坞便利店（2026-12-26 已验证） | `shop_vinewood` |
| 便利店 | 小首尔便利店（2026-12-26 已验证） | `shop_seoul` |
| 便利店 | 镜湖公园便利店（2026-12-26 已验证） | `shop_mirror` |
| 便利店 | 葡萄籽便利店 | `shop_grape` |
| 便利店 | 格罗夫街便利店（2026-12-26 已验证） | `shop_grove` |
| 便利店 | 东部高速便利店 | `shop_east` |
| 服装店 | 市中心服装店（2026-12-26 已验证） | `clothes_city` |
| 服装店 | 伯顿服装店 | `clothes_burton` |
| 服装店 | 葡萄籽服装店 | `clothes_grape` |
| 服装店 | 佩立托湾服装店 | `clothes_paleto` |
| 服装店 | 丘马什服装店（2026-12-26 已验证） | `clothes_chumash` |
| 服装店 | 和谐镇服装店（2026-12-26 已验证） | `clothes_harmony` |
| 理发店 | 罗克福德山理发店（2026-12-26 已验证） | `barber_rockford` |
| 理发店 | 戴维斯理发店（2026-12-26 已验证） | `barber_davis` |
| 理发店 | 威斯普奇理发店（2026-12-26 已验证） | `barber_vespucci` |
| 理发店 | 镜湖公园理发店（2026-12-26 已验证） | `barber_mirror` |
| 理发店 | 桑迪海岸理发店 | `barber_sandy` |
| 理发店 | 佩立托湾理发店 | `barber_paleto` |
| 武器店 | 市中心武器店（2026-12-26 已验证） | `ammo_city` |
| 武器店 | 小首尔武器店（2026-12-26 已验证） | `ammo_seoul` |
| 武器店 | 拉梅萨武器店（2026-12-26 已验证） | `ammo_mesa` |
| 武器店 | 丘马什武器店（2026-12-26 已验证） | `ammo_chumash` |
| 武器店 | 东部高速武器店 | `ammo_east` |
| 武器店 | 西部公路武器店 | `ammo_west` |

## 坐标来源

参考公开地图点位，取整到游戏世界坐标单位。区域名称是导航用的中文简称。未导入第三方脚本。

- [LegacyFuel 加油站位置](https://github.com/InZidiuZ/LegacyFuel/blob/master/config.lua)
- [QBCore 商店及武器店位置](https://github.com/qbcore-framework/qb-shops/blob/main/config.lua)
- [QBCore 服饰、理发店位置](https://github.com/qbcore-framework/qb-clothing/blob/main/config.lua)

## 自动检查标点

用 Start-Vision.cmd 启动助手，说“检查地点”或 “check the places”，确认后车会从近的开始，依次去还没验证过的地点。每到一处，镜头先转向标点，再转一圈，共拍四张。图和坐标、街道名、区域名、150 米内的游戏地图图标一起存到 `tools/scenes/<时间>/places/`，只在本机。

- 拍过不等于验证过。看图确认后才把 `agent/places.json` 里的 `verified` 改成 true，并去掉 `approximate`。
- 拍过的地点下次不再去，除非坐标改动超过 5 米。想重拍，删掉 `places.jsonl` 里对应的行。
- 开不到的站重试一次后跳过；卡在 150 米以内时，会从那里拍。
- 需要新插件才能转镜头。旧插件每处只拍正前方一张。

2026-12-26 那一轮拍了 48 处，其中 39 处对得上，9 处存疑。存疑的后来又确认了 5 处，另 4 处改了坐标等重拍，见 [HANDOFF.md](HANDOFF.md)。
