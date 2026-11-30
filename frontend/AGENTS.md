# 前端协作

## 项目补充约定

全项目的协作约定见[根 AGENTS.md](../AGENTS.md)。

<!-- CUSTOM-RULES:BEGIN -->

## 协作方式

本项目为个人项目，不设组员分工。前端由 AI agent 按本文件约定实现，人工负责需求确认、结果验收和 Git 提交。agent 每次改动后必须通过「联调检查」全部条目，再由人工提交。agent 不得自行扩大范围（例如改后端接口、加框架、加依赖）。

## 页面目录与职责

只维护以下三个文件，不新增构建配置、不引入 npm 包：

- `frontend/index.html`：页面骨架。地图区、状态面板、传感器面板、快递配送面板、方向键、步数输入、巡检按钮、提示条。
- `frontend/style.css`：全部样式。变量集中在 `:root`，窄屏下地图自适应（`max-width: 100%`）。
- `frontend/app.js`：全部逻辑。Canvas 绘制、接口请求、事件绑定、400ms 轮询。

后端目录 `backend/` 只读，不得修改；接口字段以本文档「接口约定」为准。

## 技术栈约束

- 原生 HTML + CSS + JavaScript，Canvas 2D 绘制，不使用框架、不使用构建工具、不引 CDN。
- 请求一律使用相对路径 `/api/...`，禁止写死 `http://localhost:8000` 或任何域名、端口。
- 文本写入用 `textContent`，禁止用 `innerHTML` 拼接接口返回的数据。
- 注释用中文，不留 `TODO`、占位符和调试用 `console.log`。

## 地图绘制方式

- 网格：20 列 × 12 行，单格 `CELL = 32` px，画布尺寸为 `width * CELL` × `height * CELL`。
- 坐标：原点在左上角，`x` 向右增大、`y` 向下增大，一格为 1 单位；像素换算为 `x * CELL`、`y * CELL`。
- 绘制顺序固定为：背景 → 网格线 → 静态障碍 → 动态障碍 → 巡检点 → 揽收/收货点 → 路径预览 → 机器人 → 已选收货点图钉。后画的覆盖先画的。
- 静态障碍：深色方块（`#334155`），内缩 3px 绘制，与可通行区域明显区分。
- 动态障碍：橙红色圆角方块（`#f97316`，描边 `#9a3412`），内缩 4px，中心画白色方向箭头；暂停时加一条白色斜线。位置来自 `GET /api/robot` 的 `dynamic_obstacles`，机器人状态未返回时用地图配置的 `path[0]` 占位。
- 巡检点：橙色（`#f59e0b`）圆圈，半径 `CELL / 3`，圆心写 1、2、3… 序号，`textAlign = "center"`、`textBaseline = "middle"`。
- 揽收点：青色（`#0d9488`）圆圈，圆心写「取」；收货点：蓝色（`#0ea5e9`）圆圈，圆心写「收1」「收2」「收3」。
- 机器人：圆点 + 一条朝向短线。状态色固定映射：`idle` 蓝 `#2563eb`、`moving` 绿 `#059669`、`patrolling` 紫 `#7c3aed`、`delivering` 青 `#0891b2`、`delivered` 绿 `#059669`、`blocked` 红 `#dc2626`、`done` 绿 `#059669`。
- 路径预览：蓝色（`rgba(37,99,235,.55)`）虚线，`setLineDash([5,4])`，画完必须复位 `setLineDash([])`。
- 已选收货点：绿色（`#10b981`）图钉，带 `(x, y)` 坐标文字标签，**最后绘制**，与巡检点或机器人重叠时仍可辨认；轮询刷新和机器人移动时保留，重新选择时替换。
- 点击地图换算格子时，要用 `canvas.getBoundingClientRect()` 与 `canvas.width / rect.width` 缩放，避免 CSS 缩放导致坐标偏移。

## 接口调用约定

统一响应体 `{ "code": 0, "message": "ok", "data": ... }`；失败时 HTTP 400，`code` 为 `4xxx`，`message` 直接展示给用户。

| 用途 | 请求 | 关键字段 |
| --- | --- | --- |
| 健康检查 | `GET /api/health` | `data.status` |
| 获取地图 | `GET /api/map` | `width`、`height`、`obstacles`、`patrol_points`、`pickup_point`、`delivery_points`、`robot_start`、`dynamic_obstacles` |
| 获取状态 | `GET /api/robot` | `x`、`y`、`heading`、`state`、`battery`、`reason`、`patrol_progress`、`sensor`、`delivery`、`obstacle_blocked`、`obstacles_paused`、`dynamic_obstacles`、`patrol_stats` |
| 手动控制 | `POST /api/robot/command` | `{"command":"move","direction":"up|down|left|right","steps":1-20}` |
| 巡检控制 | `POST /api/robot/command` | `{"command":"start_patrol"}` / `{"command":"stop"}` / `{"command":"reset"}` |
| 快递配送 | `POST /api/robot/command` | `{"command":"deliver","x":18,"y":11}` |
| 兼容下单 | `POST /api/robot/command` | `{"command":"create_order","delivery_index":1-3}` |
| 暂停/恢复障碍 | `POST /api/robot/command` | `{"command":"pause_obstacles"}` / `{"command":"resume_obstacles"}` |
| 路径规划 | `GET /api/robot/path?x=&y=` | `reachable`、`path` |

- 轮询间隔固定 400ms，只轮询 `GET /api/robot`。
- 指令请求的 `Content-Type` 必须为 `application/json`。
- 接口失败时若 `data.robot` 存在，要同步刷新面板，不能只弹提示。

## 收货点选择

- 收货点支持三种输入：快捷下拉框、手动输入 `x`/`y`、点击「地图选点」后点地图格子。
- 前端校验：必须是整数，且 `0 <= x < width`、`0 <= y < height`，目标格不能是障碍；非法时阻止提交并显示具体原因。
- 合法坐标立即更新 `state.deliveryTarget` 并重绘绿色图钉；输入非法时清除旧图钉，避免误导。
- 地图选点模式只改变点击行为，不新增接口；点击换算必须复用 `getBoundingClientRect()` 缩放逻辑。
- 下单使用 `{"command":"deliver","x":x,"y":y}`；前端校验只是体验，后端仍会二次校验越界、障碍和电量。

## 显示文案映射

| 字段 | 映射 |
| --- | --- |
| `heading` | N 北 / E 东 / S 南 / W 西 |
| `state` | idle 待命 / moving 移动中 / patrolling 巡检中 / delivering 配送中 / delivered 配送完成 / blocked 受阻 / done 巡检完成 |
| `sensor.front` | clear 畅通 / obstacle 障碍物 / boundary 边界 |
| `sensor.distance` | 为 `null` 显示「畅通无阻」，否则显示「N 格」 |
| `patrol_progress` | 显示「reached/total 个巡检点」 |
| `delivery.status` | pending 待配送 / picked 已取件 / delivered 已签收 |
| `delivery.progress` | 显示「current/total 步」 |
| `obstacle_blocked` | `true` 显示「是」，`false` 显示「否」 |
| `obstacles_paused` | `true` 显示「已暂停」，`false` 显示「移动中」；按钮文案在「暂停障碍物 / 恢复障碍物」之间切换 |
| `dynamic_obstacles` | 实时位置 `{id,x,y,heading,paused}`，用于绘制橙红色方块和方向箭头 |
| `patrol_stats` | 显示访问顺序、总步数、固定/优化顺序对比、规划耗时、重规划次数；为 `null` 时隐藏统计块 |
## 联调检查（每次改动后逐条确认）

1. 打开页面能看到 20×12 网格、深色静态障碍、橙红色动态障碍及方向箭头、4 个橙色编号巡检点、蓝色机器人。
2. 点方向键机器人移动，位置、朝向、电量同步更新。
3. 连续向上移动会提示「已到达地图边界」，机器人停在边界，不越界。
4. 点击远处可通行格子出现蓝色虚线路径并提示步数；点击障碍格或动态障碍当前格提示「不可达」，路径会绕开动态障碍。
5. 点「开始巡检」机器人按规划顺序走完，进度到 4/4，状态变「巡检完成」；状态面板显示访问顺序、总步数、固定/优化顺序对比、规划耗时和重规划次数。
6. 巡检途中被橙红色动态障碍挡住时状态变「受阻」，原因显示「前方有移动障碍物，正在避让」；障碍移开后继续或重规划。
7. 在「快递配送」面板选择快捷收货点，或在 `x`/`y` 输入合法坐标，地图立即出现绿色图钉和坐标文字；输入越界、静态障碍或动态障碍当前格时阻止下单并显示具体原因。
8. 点「地图选点」后点击地图可通行格子，`x`/`y` 和绿色图钉同步更新；再次选择时旧图钉被替换。
9. 点「下单配送」后包裹状态先变「已取件」再变「已签收」，配送进度走完，绿色图钉在轮询刷新和机器人移动过程中保持不变。
10. 点「暂停障碍物」后橙红色障碍静止、按钮变「恢复障碍物」；点「恢复障碍物」后继续移动。
11. 点「复位」机器人回到 (1,1)，电量恢复 100，订单清空，动态障碍回到路径起点。
12. 开发者工具 Network 面板无 404、无未捕获异常；源码中 `grep -rn "localhost" frontend/` 无命中。

## 提交约定

- 一次提交只做一件事，标题用 `<类型>(frontend): <说明>`，例如 `feat(frontend): 增加点击地图路径预览`。
- 提交前执行 `git status --short` 与 `git diff --cached` 检查，禁止提交 `node_modules`、`.DS_Store`、调试日志。
- 不提交任何密钥、令牌或真实环境配置

<!-- CUSTOM-RULES:END -->
