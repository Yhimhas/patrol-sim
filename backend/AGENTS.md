# 后端协作

## 项目补充约定

全项目的协作约定见[根 AGENTS.md](../AGENTS.md)。

<!-- CUSTOM-RULES:BEGIN -->

## 协作方式

本项目为个人项目，不设组员分工。后端由 AI agent 按本文件约定实现，人工负责需求确认、接口验收和 Git 提交。agent 不得擅自改动接口契约（路径、字段名、错误码），确需变更时必须先说明影响范围并同步更新 `docs/03_项目架构与接口.md`、`frontend/app.js` 和 `backend/README.md`。

## 目录与职责

- `backend/app.py`：Flask 入口。只做路由注册、参数校验、响应封装，业务规则一律下沉到仿真模块。
- `backend/simulation.py`：仿真核心。`Simulation` 类持有地图、机器人状态与动态障碍，实现移动、8 邻域 A*、路径平滑、虚拟传感、巡检顺序优化、自动巡检和快递配送。
- `backend/map.json`：地图配置。改地图必须同步 `backend/tests/test_simulation.py` 的可达性断言；动态障碍写在 `dynamic_obstacles` 数组。
- `backend/tests/`：pytest 测试；`conftest.py` 负责把 `backend/` 加入导入路径。
- `backend/requirements.txt`：`flask`、`pytest`，不引入其他运行时依赖。

## 技术栈与编码约束

- Python 3.10+，Flask 3.x，单进程内存态仿真，不使用数据库、不使用 Redis、不引入 ORM。
- 所有状态修改必须在 `self.lock`（`threading.RLock`）内完成；读操作返回副本，不把内部对象直接暴露给路由。
- 接口返回统一用 `ok()` / `fail()` 封装，禁止在路由里手写 `jsonify` 拼装。
- 路径、变量名用英文，注释和 `message` 用中文；不留 `TODO`、占位实现和调试 `print`。
- 时间、端口等可变参数从环境变量或模块常量读取，不散落硬编码。

## 仿真核心约定

### 状态机

`idle`（待命）→ 手动移动成功 → `idle`；移动受阻 → `blocked`（记录 `reason`）；
`start_patrol` → `patrolling` → 走完全部巡检点 → `done`；
`deliver` → `delivering` → 取件并送达 → `delivered`；
`stop` → `idle`；`reset` → `idle` 且电量恢复 100，动态障碍回到路径起点。

### 移动

- `move(direction, steps)`：先按方向更新 `heading`，再逐格尝试，每成功一格电量减 1。
- 任一步失败立即停止，机器人停在**最后一个合法格**，`state` 置 `blocked`，`reason` 写明「已到达地图边界」「前方存在障碍物」或「前方有移动障碍物，正在避让」。
- 目标格被动态障碍占据时，`obstacle_blocked` 置 `true`；静态障碍和边界受阻时置 `false`。
- `patrolling` 或 `delivering` 期间拒绝手动移动，分别返回「自动巡检进行中，请先停止」或「快递配送进行中，请先停止」。
- 合法范围：`0 <= x < width`、`0 <= y < height`，且目标格不在 `obstacles` 或动态障碍当前位置中。

### 路径规划

- A*，8 邻域；正交代价 1，对角代价 √2，octile 距离作启发式；对角移动要求相邻两个正交格都可通行，禁止穿角。
- 返回**含起点与终点**的逐格路径；对外仍按格推进，每格扣 1 点电量。
- A* 结果用 Bresenham 视线检测平滑：保留起点并贪心选择最远可见拐点，删除冗余中间点，再展开为逐格路径；展开后逐格校验，失败则退回原路径。
- 动态障碍当前位置视为临时障碍；目标越界、目标本身是障碍、目标被动态障碍占据或被围死时返回 `None`，由路由转成 `reachable: false`。

### 动态障碍

- `map.json` 的 `dynamic_obstacles` 每项为 `{"id":"d1","path":[[x,y],...],"loop":true,"speed":1}`；`speed` 单位为格/秒，缺省 1，`loop` 为真时循环、为假时往返。
- 后台守护线程每 0.05 秒按 `speed` 推进；位置实时写入 `GET /api/robot` 的 `dynamic_obstacles`。
- 动态障碍不得进入静态障碍格、巡检点格、地图外和机器人当前格；下一格不可进入时停在上一格等待。
- 障碍线程与巡检/配送线程共用 `self.lock`，禁止并发写机器人坐标。
- `pause_obstacles` / `resume_obstacles` 暂停或恢复全部动态障碍；`reset` 把障碍放回各自 `path[0]` 并恢复移动。
- 自动化测试用 `Simulation(..., dynamic=False)` 关闭障碍移动，避免既有用例偶发失败。

### 虚拟传感器

- 沿当前朝向从 1 格起逐格扫描，遇到地图外返回 `front="boundary"`，遇到障碍返回 `front="obstacle"`，距离为到该格的格数。
- 全程无阻挡返回 `front="clear"`、`distance=None`。

### 自动巡检

- 支持 `order_mode`：`fixed` 按 `patrol_points` 原顺序，`optimized` 用最近邻构造 + 2-opt 改进的 TSP 近似；实际总步数不劣于固定顺序时才采用优化顺序。
- 逐段规划并拼接成一条完整路径；任一段不可达则**整体不启动**，`state` 置 `blocked`，`reason` 指明是哪个巡检点。
- 后台 `daemon` 线程按 `STEP_INTERVAL`（0.4 秒/格）推进，每格更新 `heading`、位置、电量；走完置 `done`。
- 下一步被动态障碍占据时，从当前位置对剩余目标做局部重规划；最多重试 3 次，超过后终止并置 `reason="路径被移动障碍阻断"`。
- `patrol_stats` 输出访问顺序、总步数、固定/优化顺序对比、规划耗时和重规划次数；完成后 `completed` 为 `true`。
- 线程通过 `threading.Event` 停止，`stop()` 与 `reset()` 都必须 set 该事件，避免线程泄漏。

### 快递配送

- 地图固定 1 个 `pickup_point` 和 3 个 `delivery_points` 作为快捷选项，由 `map.json` 配置；实际下单可使用任意合法坐标。
- `start_delivery(x, y)` 先校验坐标：必须是整数、满足 `0 <= x < width`、`0 <= y < height` 且不是障碍格，否则抛出 `DeliveryError`。
- 再用 A* 规划「当前位置 → 揽收点」和「揽收点 → 收货点」，两段都可达才启动线程；否则整体不启动。
- 电量按完整配送路径步数校验，不足时返回 4010，不创建订单。
- 到达揽收点后包裹状态置为 `picked`（已取件），到达收货点后置为 `delivered`（已签收），机器人状态置为 `delivered`。
- 配送途中下一步被动态障碍占据时，同样做局部重规划，最多 3 次；失败后终止并给出「路径被移动障碍阻断」。
- 取件点或收货点不可达时返回明确中文原因，订单保留且 `status` 保持 `pending`（待配送）。
- 重复下单会先停止旧配送线程并替换旧订单，新订单号从 `D0001` 递增。
- `create_order` + `delivery_index` 作为固定收货点的兼容入口，内部调用 `start_delivery_by_index`。
- `delivery` 字段包含 `order_id`、`pickup_point`、`delivery_point`、`status`、`progress`；`progress` 为 `{current,total}`，单位是格。

## 接口约定

统一响应体：`{"code": 0, "message": "ok", "data": ...}`；失败时 HTTP 400，`code` 为 `4xxx`，`data` 尽量带上最新 `robot` 状态。

| 用途 | 方法与路径 | 请求要点 | 成功响应 `data` |
| --- | --- | --- | --- |
| 健康检查 | `GET /api/health` | 无 | `{"status":"ok"}` |
| 获取地图 | `GET /api/map` | 无 | `width`、`height`、`obstacles`、`patrol_points`、`pickup_point`、`delivery_points`、`robot_start`、`dynamic_obstacles` |
| 获取状态 | `GET /api/robot` | 无 | 机器人完整状态（含 `sensor`、`patrol_progress`、`delivery`、`obstacle_blocked`、`obstacles_paused`、`dynamic_obstacles`、`patrol_stats`） |
| 控制指令 | `POST /api/robot/command` | JSON：`command` 与 `direction`/`steps`/`x`/`y`/`delivery_index` | `{"success":bool,"robot":{...}}` |
| 下单配送 | `POST /api/robot/command` | `{"command":"deliver","x":18,"y":11}` | `{"success":bool,"robot":{...}}` |
| 兼容下单 | `POST /api/robot/command` | `{"command":"create_order","delivery_index":1-3}` | `{"success":bool,"robot":{...}}` |
| 暂停障碍 | `POST /api/robot/command` | `{"command":"pause_obstacles"}` | `{"success":true,"robot":{...}}` |
| 恢复障碍 | `POST /api/robot/command` | `{"command":"resume_obstacles"}` | `{"success":true,"robot":{...}}` |
| 路径规划 | `GET /api/robot/path?x=&y=` | 整数 `x`、`y` | `{"reachable":bool,"path":[[x,y],...]}` |

### 错误码

| code | 含义 |
| --- | --- |
| 4000 | 不支持的指令 |
| 4001 | `direction` 非法 |
| 4002 | `steps` 不是 1–20 的整数 |
| 4003 | 移动受阻（越界或撞障碍） |
| 4004 | 巡检点不可达 |
| 4005 | `x`、`y` 不是整数 |
| 4006 | `delivery_index` 不是有效的收货点编号 |
| 4007 | 取件点或收货点不可达 |
| 4008 | 收货点坐标越界 |
| 4009 | 收货点位于障碍格 |
| 4010 | 电量不足以完成配送 |

## 常用命令与验证

```bash
cd backend
pip install -r requirements.txt
python -m pytest tests -q            # 预期 81 passed
python app.py                        # 监听 0.0.0.0:8000

# 接口自检
curl http://127.0.0.1:8000/api/health
curl http://127.0.0.1:8000/api/map
curl http://127.0.0.1:8000/api/robot
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" \
  -d '{"command":"move","direction":"right","steps":2}'
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" \
  -d '{"command":"deliver","x":18,"y":11}'
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" -d '{"command":"pause_obstacles"}'
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" -d '{"command":"resume_obstacles"}'
curl "http://127.0.0.1:8000/api/robot/path?x=17&y=10"