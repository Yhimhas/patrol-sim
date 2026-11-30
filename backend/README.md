# 后端说明

后端使用 Flask 提供 HTTP API，仿真逻辑集中在 `simulation.py`，地图配置放在 `map.json`。服务同时托管 `frontend/` 下的静态页面，因此启动后直接访问后端地址即可打开页面。

## 功能与环境

- 已实现：地图读取、机器人状态查询、手动移动、8 邻域 A* 路径规划与平滑、动态障碍、虚拟前方传感器、巡检顺序优化、自动巡检、快递配送、局部重规划、停止与复位、统一错误码。
- 技术栈：Python 3.10+、Flask 3.x、单进程内存态仿真；测试使用 pytest。
- 不依赖数据库、Redis、ORM 或其他运行时服务。

## 目录结构

| 文件 | 职责 |
| --- | --- |
| `app.py` | 路由注册、参数校验、统一响应封装，不写业务规则 |
| `simulation.py` | `Simulation` 类：地图、机器人状态、动态障碍、移动、8 邻域 A*、路径平滑、传感器、巡检顺序优化、巡检/配送线程与重规划 |
| `map.json` | 地图尺寸、静态障碍物、动态障碍路径、巡检点、揽收点、收货点、机器人起点、巡检顺序模式 |
| `tests/` | pytest 用例，覆盖仿真核心与 API |
| `requirements.txt` | Flask 与 pytest 依赖 |

## 本地启动流程

1. 从仓库根目录进入后端目录：

   ```bash
   cd backend
   ```

2. 安装依赖：

   ```bash
   python -m pip install -r requirements.txt
   ```

3. 启动服务：

   ```bash
   python app.py
   ```

   默认监听 `0.0.0.0:8000`，页面入口为 `http://127.0.0.1:8000/`，健康检查为 `http://127.0.0.1:8000/api/health`。

4. 可选环境变量：

   | 变量 | 默认值 | 说明 |
   | --- | --- | --- |
   | `PORT` | `8000` | 服务端口 |
   | `FLASK_DEBUG` | `0` | 设为 `1` 时开启调试模式 |
   | `SIM_STEP_INTERVAL` | `0.4` | 巡检/配送线程每推进一格的秒数 |

## 地图与仿真约定

- 地图坐标原点在左上角，`x` 向右增大、`y` 向下增大，一格为 1 单位。
- 机器人初始位置为 `robot_start`，初始朝向 `N`，初始电量 100。
- 静态障碍物以 `[x, y]` 列表保存在 `map.json`；A* 使用 8 邻域，正交代价 1、对角代价 √2、octile 启发式，并禁止穿角。
- A* 结果用 Bresenham 视线检测平滑，保留起点并贪心选择最远可见拐点，删除冗余中间点，再展开为逐格路径；展开后逐格校验，失败退回原路径。
- 传感器沿当前朝向最多扫描 5 格：遇到地图外返回 `boundary`，遇到静态或动态障碍返回 `obstacle`，5 格内无阻挡返回 `clear` 且 `distance` 为 `null`。
- 手动移动每成功一格电量减 1；巡检和配送每推进一格同样减 1。
- `dynamic_obstacles` 每项为 `{"id","path","loop","speed"}`；后台线程按 `speed` 格/秒循环或往返推进，不得进入静态障碍、巡检点、地图外和机器人当前格。
- 机器人目标格被动态障碍占据时置 `blocked`，`reason` 为「前方有移动障碍物，正在避让」，`obstacle_blocked` 为 `true`。
- 巡检支持 `order_mode=fixed/optimized`；优化顺序用最近邻 + 2-opt，实际步数不劣于固定顺序时才采用。`patrol_stats` 输出顺序、总步数、固定/优化对比、规划耗时和重规划次数。
- 巡检或配送下一步被动态障碍占据时，从当前位置局部重规划，最多 3 次；失败后终止并给出「路径被移动障碍阻断」。
- 地图固定 1 个揽收点 `pickup_point` 和 3 个收货点 `delivery_points`。下单后机器人先到揽收点取件（`picked`），再沿 A* 路径送达收货点（`delivered`）。
- 取件点或收货点不可达时整体不启动，订单保持 `pending`，`reason` 给出具体不可达的地址。
- `pause_obstacles` / `resume_obstacles` 暂停或恢复动态障碍；`reset` 把障碍放回各自 `path[0]`。测试用 `Simulation(..., dynamic=False)` 关闭障碍移动。

## 接口验证示例

所有接口返回 `{"code":0,"message":"ok","data":...}`；业务失败返回 HTTP 400，`code` 为 4000–4010。

```bash
# 健康检查
curl http://127.0.0.1:8000/api/health

# 地图
curl http://127.0.0.1:8000/api/map

# 机器人状态
curl http://127.0.0.1:8000/api/robot

# 手动移动：向右 2 格
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" \
  -d '{"command":"move","direction":"right","steps":2}'

# 下单配送：配送到任意合法坐标
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" \
  -d '{"command":"deliver","x":18,"y":11}'

# 兼容下单：选择 1 号固定收货点
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" \
  -d '{"command":"create_order","delivery_index":1}'

# 暂停 / 恢复动态障碍
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" -d '{"command":"pause_obstacles"}'
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" -d '{"command":"resume_obstacles"}'

# 路径规划：到 (17, 10)
curl "http://127.0.0.1:8000/api/robot/path?x=17&y=10"

# 开始巡检 / 停止 / 复位
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" -d '{"command":"start_patrol"}'
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" -d '{"command":"stop"}'
curl -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" -d '{"command":"reset"}'
```

失败示例：

```bash
# 撞边界：HTTP 400，code 4003
curl -i -X POST http://127.0.0.1:8000/api/robot/command \
  -H "Content-Type: application/json" \
  -d '{"command":"move","direction":"up","steps":20}'

# 参数错误：HTTP 400，code 4005
curl -i "http://127.0.0.1:8000/api/robot/path?x=1.5&y=2"
```

## 错误码

| code | 含义 |
| --- | --- |
| 4000 | 不支持的指令或请求体不是 JSON 对象 |
| 4001 | `direction` 非法 |
| 4002 | `steps` 不是 1–20 的整数 |
| 4003 | 移动受阻（越界、撞障碍或巡检/配送进行中） |
| 4004 | 巡检点不可达 |
| 4005 | `x`、`y` 不是整数 |
| 4006 | `delivery_index` 不是有效的收货点编号 |
| 4007 | 取件点或收货点不可达 |
| 4008 | 收货点坐标越界 |
| 4009 | 收货点位于静态障碍格 |
| 4010 | 电量不足以完成配送 |

## 构建与检查

- 本项目无需构建，直接运行 `python app.py`。
- 运行测试：

  ```bash
  python -m pytest tests -q
  ```

  预期结果为全部用例通过（当前 81 项）。
- 语法检查：

  ```bash
  python -m py_compile app.py simulation.py
  ```
