## 结业项目部署报名

### 项目介绍

- 小组或个人：Harmonybringswealth（个人）
- 项目简介：堆场 · 仓储巡检台模拟五个仓储区域的巡检。机器人需要经过 A、B、C 三个检查点并返回起点。
- 完成内容：访客可用 WASD 单步驾驶，或沿网格一笔画出完整路线后执行。途中出现货架倾倒，机器人在路线受阻时停车，可手动接管或重新画线。界面显示位置、朝向、巡检进度和实际步数。

### 部署信息

- 镜像：ghcr.io/harmonybringswealth/patrol-sim@sha256:3fc70ea440bda52235c2abed93cfdae9a9256386741d10d2f762c210900ae53e
- 容器端口：8080
- 环境变量名称：无
- 验证路径：/api/health

## 补充材料

- 项目仓库：https://github.com/Harmonybringswealth/patrol-sim
- 演示方式：访问首页 /，选择仓区与驾驶模式，完成三点巡检后返回起点。
- 运行说明、分工、截图、视频或 CI 链接：[运行说明](https://github.com/Harmonybringswealth/patrol-sim/blob/feat/warehouse-patrol/docs/run.md)、[成果及贡献](https://github.com/Harmonybringswealth/patrol-sim/blob/feat/warehouse-patrol/docs/demo.md)、[CI](https://github.com/Harmonybringswealth/patrol-sim/actions/runs/47784453406)。
- 额外容器、依赖服务或其他启动说明：单容器，无外置服务。

## 报名确认

- [x] 已介绍项目的巡检场景、实际完成的核心功能和访客能体验的操作。
- [x] 已用填报的镜像摘要和端口启动项目，在浏览器验证了首页和核心功能。
- [x] PR 目标是 `Yhimhas/patrol-sim:main`，已按[报名规则](https://github.com/Yhimhas/patrol-sim/blob/main/docs/01_项目需求.md#培训班部署报名-pr)核对标题、来源分支和 Commit。
- [x] 环境变量在公开 PR 中只填写名称，提交中的配置文件使用示例值。
