# 巡迹 · 课程项目部署报名

个人报名：`hr28an`

项目源码在 [hr28an/patrol-sim](https://github.com/hr28an/patrol-sim)。项目在 12 × 8 虚拟园区网格中模拟巡检，可用方向键或按钮移动机器人，观察障碍阻挡、模拟电量和距离反馈。自动巡检使用广度优先搜索规划路线，依次访问三个巡检点，支持停止和重置。

- 发布版本：[deploy/publish-demo](https://github.com/hr28an/patrol-sim/tree/deploy/publish-demo)
- 镜像：`ghcr.io/hr28an/patrol-sim@sha256:4e7252bae81016de801db57c5fa69e084391fefb8a3607efb9c43244698fe37f`
- 平台：`linux/amd64`
- 容器端口：`8000`
- 必填环境变量：无。可选 `PORT`，默认 `8000`。
- 验证路径：`/api/state`
- [固定镜像摘要浏览器验收日志](https://github.com/hr28an/patrol-sim/actions/runs/49096129726)
