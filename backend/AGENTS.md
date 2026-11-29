# 后端协作

## 项目补充约定

全项目的协作约定见[根 AGENTS.md](../AGENTS.md)。

<!-- CUSTOM-RULES:BEGIN -->

## 协作方式

本项目为个人项目，不设组员分工。后端由 AI agent 按本文件约定实现，人工负责需求确认、接口验收和 Git 提交。agent 不得擅自改动接口契约（路径、字段名、错误码），确需变更时必须先说明影响范围并同步更新 `docs/03_项目架构与接口.md`、`frontend/app.js` 和 `backend/README.md`。

## 目录与职责

- `backend/app.py`：Flask 入口。只做路由注册、参数校验、响应封装，业务规则一律下沉到仿真模块。
- `backend/simulation.py`：仿真核心。`Simulation` 类持有地图与机器人状态，实现移动、A* 寻路、虚拟传感、自动巡检和快递配送。
- `backend/map.json`：地图配置。改地图必须同步 `backend/tests/test_simulation.py` 的可达性断言。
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
`stop` → `idle`；`reset` → `idle` 且电量恢复 100。

### 移动

- `move(direction, steps)`：先按方向更新 `heading`，再逐格尝试，每成功一格电量减 1。
- 任一步失败立即停止，机器人停在**最后一个合法格**，`state` 置 `blocked`，`reason` 写明「已到达地图边界」或「前方存在障碍物」。
- `patrolling` 或 `delivering` 期间拒绝手动移动，分别返回「自动巡检进行中，请先停止」或「快递配送进行中，请先停止」。
- 合法范围：`0 <= x < width`、`0 <= y < height`，且目标格不在 `obstacles` 中。

### 路径规划

- A*，4 邻域，曼哈顿距离作启发式，返回**含起点与终点**的格子序列。
- 目标越界、目标本身是障碍、被障碍围死时返回 `None`，由路由转成 `reachable: false`。

### 虚拟传感器

- 沿当前朝向从 1 格起逐格扫描，遇到地图外返回 `front="boundary"`，遇到障碍返回 `front="obstacle"`，距离为到该格的格数。
- 全程无阻挡返回 `front="clear"`、`distance=None`。

### 自动巡检

- 按 `patrol_points` 顺序逐段规划并拼接成一条完整路径；任一段不可达则**整体不启动**，`state` 置 `blocked`，`reason` 指明是哪个巡检点。
- 后台 `daemon` 线程按 `STEP_INTERVAL`（0.4 秒/格）推进，每格更新 `heading`、位置、电量；走完置 `done`。
- 线程通过 `threading.Event` 停止，`stop()` 与 `reset()` 都必须 set 该事件，避免线程泄漏。

### 快递配送

- 地图固定 1 个 `pickup_point` 和 3 个 `delivery_points` 作为快捷选项，由 `map.json` 配置；实际下单可使用任意合法坐标。
- `start_delivery(x, y)` 先校验坐标：必须是整数、满足 `0 <= x < width`、`0 <= y < height` 且不是障碍格，否则抛出 `DeliveryError`。
- 再用 A* 规划「当前位置 → 揽收点」和「揽收点 → 收货点」，两段都可达才启动线程；否则整体不启动。
- 电量按完整配送路径步数校验，不足时返回 4010，不创建订单。
- 到达揽收点后包裹状态置为 `picked`（已取件），到达收货点后置为 `delivered`（已签收），机器人状态置为 `delivered`。
- 取件点或收货点不可达时返回明确中文原因，订单保留且 `status` 保持 `pending`（待配送）。
- 重复下单会先停止旧配送线程并替换旧订单，新订单号从 `D0001` 递增。
- `create_order` + `delivery_index` 作为固定收货点的兼容入口，内部调用 `start_delivery_by_index`。
- `delivery` 字段包含 `order_id`、`pickup_point`、`delivery_point`、`status`、`progress`；`progress` 为 `{current,total}`，单位是格。

## 接口约定

统一响应体：`{"code": 0, "message": "ok", "data": ...}`；失败时 HTTP 400，`code` 为 `4xxx`，`data` 尽量带上最新 `robot` 状态。

| 用途 | 方法与路径 | 请求要点 | 成功响应 `data` |
| --- | --- | --- | --- |
| 健康检查 | `GET /api/health` | 无 | `{"status":"ok"}` |
| 获取地图 | `GET /api/map` | 无 | `width`、`height`、`obstacles`、`patrol_points`、`pickup_point`、`delivery_points`、`robot_start` |
| 获取状态 | `GET /api/robot` | 无 | 机器人完整状态（含 `sensor`、`patrol_progress`、`delivery`） |
| 控制指令 | `POST /api/robot/command` | JSON：`command` 与 `direction`/`steps`/`x`/`y`/`delivery_index` | `{"success":bool,"robot":{...}}` |
| 下单配送 | `POST /api/robot/command` | `{"command":"deliver","x":18,"y":11}` | `{"success":bool,"robot":{...}}` |
| 兼容下单 | `POST /api/robot/command` | `{"command":"create_order","delivery_index":1-3}` | `{"success":bool,"robot":{...}}` |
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
python -m pytest tests -q            # 预期 68 passed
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
curl "http://127.0.0.1:8000/api/robot/path?x=17&y=10"