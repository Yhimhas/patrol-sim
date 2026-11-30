"""智能巡检机器人二维仿真核心。

本模块集中管理地图、机器人状态、动态障碍、A* 路径规划、虚拟传感器、
自动巡检和快递配送线程。路由层只负责参数校验与响应封装，所有状态修改
都在 ``self.lock`` 内完成。
"""

from __future__ import annotations

import heapq
import json
import math
import os
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE_DIR / "map.json"

# 巡检/配送线程每推进一格的间隔（秒），可通过环境变量覆盖，便于测试缩短等待时间
STEP_INTERVAL = 0.4
# 动态障碍后台线程的刷新间隔（秒）
OBSTACLE_TICK = 0.05
# 传感器最大探测距离（格）；超过该距离仍未遇到阻挡则视为畅通
SENSOR_RANGE = 5
# 初始电量
FULL_BATTERY = 100
# 单次任务遇到动态障碍时的最大重规划次数，避免狭窄通道内反复失败
MAX_REPLANS = 3

# 动态障碍相关中文原因
DYNAMIC_BLOCK_REASON = "前方有移动障碍物，正在避让"
DYNAMIC_REPLAN_FAIL_REASON = "路径被移动障碍阻断"

# 配送包裹状态
DELIVERY_PENDING = "pending"
DELIVERY_PICKED = "picked"
DELIVERY_DELIVERED = "delivered"

# 收货点校验错误码，与路由层约定保持一致
DELIVERY_INVALID_COORD = 4005
DELIVERY_OUT_OF_BOUNDS = 4008
DELIVERY_OBSTACLE = 4009
DELIVERY_BATTERY_LOW = 4010


class DeliveryError(ValueError):
    """收货点校验失败，携带可直接返回给前端的错误码与中文原因。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# 手动移动方向：dx、dy 与对应的机器人朝向
DIRECTION_VECTORS = {
    "up": (0, -1),
    "down": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
}

# 机器人朝向对应的单位向量
HEADING_VECTORS = {
    "N": (0, -1),
    "E": (1, 0),
    "S": (0, 1),
    "W": (-1, 0),
}

# 单位向量反向查找朝向
VECTOR_HEADINGS = {vector: heading for heading, vector in HEADING_VECTORS.items()}

# A* 8 邻域：正交代价 1，对角代价 √2
NEIGHBOR_STEPS = (
    (0, -1, 1.0),
    (1, 0, 1.0),
    (0, 1, 1.0),
    (-1, 0, 1.0),
    (-1, -1, math.sqrt(2)),
    (1, -1, math.sqrt(2)),
    (1, 1, math.sqrt(2)),
    (-1, 1, math.sqrt(2)),
)


class Simulation:
    """单进程内存态仿真。

    机器人状态字段与接口约定保持一致：
    ``x``、``y``、``heading``、``state``、``battery``、``reason``、
    ``patrol_progress``、``sensor``、``delivery``，并新增
    ``obstacle_blocked``、``obstacles_paused``、``dynamic_obstacles``、
    ``patrol_stats``。
    """

    def __init__(self, map_path=None, step_interval=None, dynamic=True):
        self.map_path = Path(map_path) if map_path is not None else DEFAULT_MAP_PATH
        config = json.loads(self.map_path.read_text(encoding="utf-8"))

        self.width = int(config["width"])
        self.height = int(config["height"])
        self.obstacles = {
            (int(point[0]), int(point[1]))
            for point in config.get("obstacles", [])
        }
        self.patrol_points = [
            [int(point[0]), int(point[1])]
            for point in config.get("patrol_points", [])
        ]
        self.patrol_set = {tuple(point) for point in self.patrol_points}
        start = config.get("robot_start", [1, 1])
        self.robot_start = (int(start[0]), int(start[1]))

        pickup = config.get("pickup_point", start)
        self.pickup_point = (int(pickup[0]), int(pickup[1]))
        self.delivery_points = [
            [int(point[0]), int(point[1])]
            for point in config.get("delivery_points", [])
        ]

        order_mode = str(config.get("order_mode", "optimized")).lower()
        self.order_mode = order_mode if order_mode in ("fixed", "optimized") else "optimized"

        if step_interval is None:
            step_interval = os.environ.get("SIM_STEP_INTERVAL", STEP_INTERVAL)
        self.step_interval = float(step_interval)

        self.lock = threading.RLock()
        self._stop_event = threading.Event()
        self._worker_thread = None
        self._order_seq = 0
        self._patrol_visited = set()

        self.dynamic_enabled = bool(dynamic)
        self._obstacles_paused = False
        self._obstacle_stop_event = threading.Event()
        self._obstacle_thread = None
        self.dynamic_obstacles = self._parse_dynamic_obstacles(config)

        self._reset_state()
        self._reset_obstacles_locked()

        if self.dynamic_enabled and self.dynamic_obstacles:
            self._obstacle_thread = threading.Thread(
                target=self._obstacle_worker,
                name="obstacle-worker",
                daemon=True,
            )
            self._obstacle_thread.start()

    # ------------------------------------------------------------------
    # 动态障碍配置与生命周期
    # ------------------------------------------------------------------
    def _parse_dynamic_obstacles(self, config):
        """解析并过滤动态障碍路径，避免初始位置落在静态障碍、巡检点或机器人起点。"""
        result = []
        raw_items = config.get("dynamic_obstacles", [])
        if not isinstance(raw_items, list):
            return result

        for index, raw in enumerate(raw_items):
            if not isinstance(raw, dict):
                continue

            obstacle_id = str(raw.get("id") or f"d{index + 1}")
            raw_path = raw.get("path", [])
            if not isinstance(raw_path, list):
                continue

            path = []
            for point in raw_path:
                if not isinstance(point, (list, tuple)) or len(point) < 2:
                    continue
                try:
                    x, y = int(point[0]), int(point[1])
                except (TypeError, ValueError):
                    continue
                if not self._in_bounds(x, y):
                    continue
                if (x, y) in self.obstacles or (x, y) in self.patrol_set:
                    continue
                if (x, y) == self.robot_start:
                    continue
                if path and path[-1] == (x, y):
                    continue
                path.append((x, y))

            if not path:
                continue

            try:
                speed = float(raw.get("speed", 1))
            except (TypeError, ValueError):
                speed = 1.0
            if speed < 0:
                speed = 0.0

            result.append(
                {
                    "id": obstacle_id,
                    "path": path,
                    "loop": bool(raw.get("loop", True)),
                    "speed": speed,
                    "index": 0,
                    "direction": 1,
                    "position": path[0],
                    "accumulator": 0.0,
                    "heading": "N",
                }
            )

        return result

    def _reset_obstacles_locked(self):
        """把动态障碍放回各自路径起点并恢复移动。调用方需持有锁。"""
        for obstacle in self.dynamic_obstacles:
            obstacle["index"] = 0
            obstacle["direction"] = 1
            obstacle["position"] = obstacle["path"][0]
            obstacle["accumulator"] = 0.0
            obstacle["heading"] = "N"
        self._obstacles_paused = False

    def _obstacle_worker(self):
        """后台线程：按固定刷新间隔推进所有动态障碍。"""
        last_tick = time.monotonic()
        while not self._obstacle_stop_event.wait(OBSTACLE_TICK):
            now = time.monotonic()
            elapsed = now - last_tick
            last_tick = now
            with self.lock:
                if self._obstacles_paused:
                    continue
                self._advance_obstacles_locked(elapsed)

    def _advance_obstacles_locked(self, elapsed):
        """按 ``speed`` 推进动态障碍；下一格不可进入时停在上一格等待。"""
        for obstacle in self.dynamic_obstacles:
            path = obstacle["path"]
            if obstacle["speed"] <= 0 or len(path) < 2:
                continue

            step_time = 1.0 / obstacle["speed"]
            obstacle["accumulator"] += max(0.0, elapsed)
            moved = 0

            # 单次刷新最多推进 10 格，避免线程卡顿后瞬移
            while obstacle["accumulator"] >= step_time and moved < 10:
                next_index = self._next_obstacle_index(obstacle)
                next_position = path[next_index]
                if not self._obstacle_can_enter_locked(next_position):
                    # 停在上一格等待，下一轮刷新继续尝试
                    obstacle["accumulator"] = step_time
                    break

                previous = obstacle["position"]
                obstacle["index"] = next_index
                obstacle["position"] = next_position
                obstacle["heading"] = self._heading_for_step(
                    next_position[0] - previous[0],
                    next_position[1] - previous[1],
                )
                obstacle["accumulator"] -= step_time
                moved += 1

            if moved >= 10:
                obstacle["accumulator"] = 0.0

    def _next_obstacle_index(self, obstacle):
        """计算下一个路径下标；``loop`` 为真时循环，否则往返。"""
        path = obstacle["path"]
        index = obstacle["index"]
        length = len(path)
        if length <= 1:
            return index

        if obstacle["loop"]:
            return (index + 1) % length

        if obstacle["direction"] >= 0:
            if index + 1 < length:
                return index + 1
            obstacle["direction"] = -1
            return max(0, index - 1)

        if index - 1 >= 0:
            return index - 1
        obstacle["direction"] = 1
        return min(length - 1, index + 1)

    def _obstacle_can_enter_locked(self, position):
        """动态障碍不得进入静态障碍、巡检点、地图外和机器人当前格。"""
        x, y = position
        if not self._in_bounds(x, y):
            return False
        if position in self.obstacles or position in self.patrol_set:
            return False
        if position == (self.x, self.y):
            return False
        return True

    def _obstacle_positions_locked(self):
        return {obstacle["position"] for obstacle in self.dynamic_obstacles}

    def _dynamic_payload_locked(self):
        """返回动态障碍实时位置副本，供轮询接口和前端绘制。"""
        return [
            {
                "id": obstacle["id"],
                "x": obstacle["position"][0],
                "y": obstacle["position"][1],
                "heading": obstacle["heading"],
                "paused": self._obstacles_paused,
            }
            for obstacle in self.dynamic_obstacles
        ]

    def pause_obstacles(self):
        """暂停所有动态障碍移动，位置保持不变。"""
        with self.lock:
            self._obstacles_paused = True
        return self.snapshot()

    def resume_obstacles(self):
        """恢复动态障碍移动；暂停期间不累积推进时间。"""
        with self.lock:
            self._obstacles_paused = False
        return self.snapshot()

    def shutdown(self):
        """停止后台动态障碍线程，供测试和进程退出使用。"""
        self._obstacle_stop_event.set()
        thread = self._obstacle_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2)
        self._obstacle_thread = None

    # ------------------------------------------------------------------
    # 状态读取
    # ------------------------------------------------------------------
    def _reset_state(self):
        """把机器人恢复到初始状态，调用方需持有锁。"""
        self.x, self.y = self.robot_start
        self.heading = "N"
        self.state = "idle"
        self.battery = FULL_BATTERY
        self.reason = ""
        self.reached = 0
        self.delivery = None
        self.obstacle_blocked = False
        self.patrol_stats = None
        self._patrol_visited = set()

    def map_payload(self):
        """返回地图配置副本，避免路由层拿到内部可变对象。"""
        with self.lock:
            return {
                "width": self.width,
                "height": self.height,
                "obstacles": [list(point) for point in sorted(self.obstacles)],
                "patrol_points": [list(point) for point in self.patrol_points],
                "pickup_point": list(self.pickup_point),
                "delivery_points": [list(point) for point in self.delivery_points],
                "robot_start": list(self.robot_start),
                "dynamic_obstacles": [
                    {
                        "id": obstacle["id"],
                        "path": [list(point) for point in obstacle["path"]],
                        "loop": obstacle["loop"],
                        "speed": obstacle["speed"],
                    }
                    for obstacle in self.dynamic_obstacles
                ],
            }

    def snapshot(self):
        """返回机器人完整状态副本，包含实时传感器、动态障碍和规划统计。"""
        with self.lock:
            return {
                "x": self.x,
                "y": self.y,
                "heading": self.heading,
                "state": self.state,
                "battery": self.battery,
                "reason": self.reason,
                "patrol_progress": {
                    "reached": self.reached,
                    "total": len(self.patrol_points),
                },
                "sensor": self._sensor_locked(),
                "delivery": self._delivery_locked(),
                "obstacle_blocked": self.obstacle_blocked,
                "obstacles_paused": self._obstacles_paused,
                "dynamic_obstacles": self._dynamic_payload_locked(),
                "patrol_stats": self._patrol_stats_locked(),
            }

    def _patrol_stats_locked(self):
        if self.patrol_stats is None:
            return None
        return {
            "order_mode": self.patrol_stats["order_mode"],
            "order": list(self.patrol_stats["order"]),
            "order_points": [list(point) for point in self.patrol_stats["order_points"]],
            "total_steps": self.patrol_stats["total_steps"],
            "fixed_order": list(self.patrol_stats["fixed_order"]),
            "fixed_steps": self.patrol_stats["fixed_steps"],
            "optimized_order": list(self.patrol_stats["optimized_order"]),
            "optimized_steps": self.patrol_stats["optimized_steps"],
            "planning_ms": self.patrol_stats["planning_ms"],
            "replans": self.patrol_stats["replans"],
            "completed": self.patrol_stats["completed"],
        }

    def _delivery_locked(self):
        """返回当前订单副本；没有订单时返回 ``None``。"""
        if self.delivery is None:
            return None
        return {
            "order_id": self.delivery["order_id"],
            "pickup_point": list(self.delivery["pickup_point"]),
            "delivery_point": list(self.delivery["delivery_point"]),
            "status": self.delivery["status"],
            "progress": {
                "current": self.delivery["progress"]["current"],
                "total": self.delivery["progress"]["total"],
            },
        }

    def _sensor_locked(self):
        """沿当前朝向逐格扫描，返回最近的阻挡类型与格数。"""
        dx, dy = HEADING_VECTORS[self.heading]
        dynamic_positions = self._obstacle_positions_locked()
        for distance in range(1, SENSOR_RANGE + 1):
            next_x = self.x + dx * distance
            next_y = self.y + dy * distance
            if not self._in_bounds(next_x, next_y):
                return {"front": "boundary", "distance": distance}
            if (next_x, next_y) in self.obstacles:
                return {"front": "obstacle", "distance": distance}
            if (next_x, next_y) in dynamic_positions:
                return {"front": "obstacle", "distance": distance}
        return {"front": "clear", "distance": None}

    # ------------------------------------------------------------------
    # 手动移动
    # ------------------------------------------------------------------
    def move(self, direction, steps):
        """按方向逐格移动。

        返回 ``(success, message)``。失败时机器人停在最后一个合法格，
        状态置为 ``blocked`` 并记录中文原因。
        """
        if direction not in DIRECTION_VECTORS:
            raise ValueError("未知移动方向")

        with self.lock:
            if self.state == "patrolling":
                return False, "自动巡检进行中，请先停止"
            if self.state == "delivering":
                return False, "快递配送进行中，请先停止"

            dx, dy = DIRECTION_VECTORS[direction]
            # 先更新朝向，再尝试移动
            self.heading = VECTOR_HEADINGS[(dx, dy)]

            for _ in range(steps):
                next_x = self.x + dx
                next_y = self.y + dy

                if not self._in_bounds(next_x, next_y):
                    self.state = "blocked"
                    self.reason = "已到达地图边界"
                    self.obstacle_blocked = False
                    return False, self.reason

                if (next_x, next_y) in self.obstacles:
                    self.state = "blocked"
                    self.reason = "前方存在障碍物"
                    self.obstacle_blocked = False
                    return False, self.reason

                if (next_x, next_y) in self._obstacle_positions_locked():
                    self.state = "blocked"
                    self.reason = DYNAMIC_BLOCK_REASON
                    self.obstacle_blocked = True
                    return False, self.reason

                self.x, self.y = next_x, next_y
                self.battery = max(0, self.battery - 1)

            self.state = "idle"
            self.reason = ""
            self.obstacle_blocked = False
            return True, "ok"

    # ------------------------------------------------------------------
    # A* 路径规划
    # ------------------------------------------------------------------
    def plan_path(self, target_x, target_y):
        """从机器人当前位置规划到目标点的完整格子序列。"""
        with self.lock:
            return self._plan_locked((self.x, self.y), (int(target_x), int(target_y)))

    def _plan_locked(self, start, goal, dynamic_positions=None):
        """A*：8 邻域、禁止穿角、octile 启发式，返回平滑后的逐格路径。"""
        start = (int(start[0]), int(start[1]))
        goal = (int(goal[0]), int(goal[1]))
        if not self._in_bounds(*goal) or goal in self.obstacles:
            return None

        if dynamic_positions is None:
            dynamic_positions = self._obstacle_positions_locked()
        blocked = set(self.obstacles) | set(dynamic_positions)
        blocked.discard(start)

        if goal in blocked:
            return None
        if start == goal:
            return [list(start)]

        open_heap = [(self._octile(start, goal), 0.0, start)]
        came_from = {}
        best_cost = {start: 0.0}

        while open_heap:
            _, cost, current = heapq.heappop(open_heap)
            if current == goal:
                raw_path = self._reconstruct_path(came_from, current)
                return self._smooth_and_expand_locked(raw_path, blocked)
            if cost > best_cost.get(current, float("inf")):
                continue

            for dx, dy, step_cost in NEIGHBOR_STEPS:
                neighbor = (current[0] + dx, current[1] + dy)
                if not self._step_allowed_locked(current, neighbor, blocked):
                    continue
                next_cost = cost + step_cost
                if next_cost >= best_cost.get(neighbor, float("inf")):
                    continue
                best_cost[neighbor] = next_cost
                came_from[neighbor] = current
                priority = next_cost + self._octile(neighbor, goal)
                heapq.heappush(open_heap, (priority, next_cost, neighbor))

        return None

    def _reconstruct_path(self, came_from, current):
        path = [list(current)]
        while current in came_from:
            current = came_from[current]
            path.append(list(current))
        path.reverse()
        return path

    def _step_allowed_locked(self, current, neighbor, blocked):
        """判断一步是否合法；对角移动要求相邻两个正交格都可通行。"""
        nx, ny = neighbor
        if not self._in_bounds(nx, ny) or neighbor in blocked:
            return False

        dx = nx - current[0]
        dy = ny - current[1]
        if dx != 0 and dy != 0:
            side_x = (current[0] + dx, current[1])
            side_y = (current[0], current[1] + dy)
            if side_x in blocked or side_y in blocked:
                return False
            if not self._in_bounds(*side_x) or not self._in_bounds(*side_y):
                return False
        return True

    @staticmethod
    def _octile(point, goal):
        dx = abs(point[0] - goal[0])
        dy = abs(point[1] - goal[1])
        return max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy)

    def _line_cells(self, start, end):
        """Bresenham 直线经过的格子序列，包含起点和终点。"""
        x0, y0 = start
        x1, y1 = end
        dx = abs(x1 - x0)
        dy = abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        error = dx - dy
        cells = [(x0, y0)]

        while (x0, y0) != (x1, y1):
            doubled = 2 * error
            if doubled > -dy:
                error -= dy
                x0 += sx
            if doubled < dx:
                error += dx
                y0 += sy
            cells.append((x0, y0))

        return cells

    def _line_of_sight_locked(self, start, end, blocked):
        """网格视线检测：整条 Bresenham 直线逐格可通行且不穿角。"""
        cells = self._line_cells(start, end)
        for cell in cells:
            if cell in blocked or not self._in_bounds(*cell):
                return False
        for previous, current in zip(cells, cells[1:]):
            if not self._step_allowed_locked(previous, current, blocked):
                return False
        return True

    def _smooth_and_expand_locked(self, path, blocked):
        """用视线检测删除冗余拐点，再展开为逐格路径；失败时退回原路径。"""
        if len(path) <= 2:
            return [list(point) for point in path]

        waypoints = [tuple(path[0])]
        index = 0
        while index < len(path) - 1:
            farthest = len(path) - 1
            while farthest > index + 1 and not self._line_of_sight_locked(
                tuple(path[index]), tuple(path[farthest]), blocked
            ):
                farthest -= 1
            waypoints.append(tuple(path[farthest]))
            index = farthest

        expanded = [waypoints[0]]
        for start, end in zip(waypoints, waypoints[1:]):
            expanded.extend(self._line_cells(start, end)[1:])

        if len(expanded) > len(path):
            return [list(point) for point in path]

        for previous, current in zip(expanded, expanded[1:]):
            if not self._step_allowed_locked(previous, current, blocked):
                return [list(point) for point in path]

        return [list(point) for point in expanded]

    def _in_bounds(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height

    def _heading_for_step(self, dx, dy):
        """把一步位移转换成四方向朝向，对角时取主导轴。"""
        if dx == 0 and dy == 0:
            return "N"
        if abs(dx) >= abs(dy):
            return "E" if dx > 0 else "W"
        return "S" if dy > 0 else "N"

    # ------------------------------------------------------------------
    # 巡检顺序优化
    # ------------------------------------------------------------------
    def _optimize_order(self, start, points, indices):
        """最近邻构造 + 2-opt 改进的 TSP 近似，返回巡检点下标顺序。"""
        if len(indices) <= 2:
            return list(indices)

        remaining = list(indices)
        order = []
        current = start
        while remaining:
            nearest = min(
                remaining,
                key=lambda index: (self._octile(current, points[index]), index),
            )
            order.append(nearest)
            remaining.remove(nearest)
            current = points[nearest]

        best = list(order)
        best_cost = self._order_cost(start, points, best)
        improved = True
        rounds = 0
        while improved and rounds < 50:
            improved = False
            rounds += 1
            for left in range(len(best) - 1):
                for right in range(left + 1, len(best)):
                    candidate = best[:left] + list(reversed(best[left : right + 1])) + best[right + 1 :]
                    candidate_cost = self._order_cost(start, points, candidate)
                    if candidate_cost + 1e-9 < best_cost:
                        best = candidate
                        best_cost = candidate_cost
                        improved = True
        return best

    def _order_cost(self, start, points, order):
        """用 octile 距离估算访问顺序的总代价，用于 2-opt 比较。"""
        total = 0
        current = start
        for index in order:
            total += self._octile(current, points[index])
            current = points[index]
        return total

    def _plan_order_locked(self, start, points, order):
        """按顺序拼接各段路径，返回 ``(完整路径, 总步数, 失败点下标)``。"""
        full_path = []
        current = start
        total_steps = 0
        for index in order:
            target = tuple(points[index])
            segment = self._plan_locked(current, target)
            if segment is None:
                return None, None, index
            if full_path:
                full_path.extend(segment[1:])
            else:
                full_path.extend(segment)
            total_steps += len(segment) - 1
            current = target
        return full_path, total_steps, None

    # ------------------------------------------------------------------
    # 自动巡检
    # ------------------------------------------------------------------
    def start_patrol(self):
        """规划巡检顺序与路径并启动后台线程。

        返回 ``(success, message)``。任一段不可达时整体不启动。
        """
        # 先停止旧线程，避免重复启动产生两个推进线程
        self.stop()

        with self.lock:
            points = [tuple(point) for point in self.patrol_points]
            total = len(points)
            current = (self.x, self.y)

            # 机器人已经站在某些巡检点上时，这些点直接算作已访问
            visited = {index for index, point in enumerate(points) if point == current}
            self._patrol_visited = set(visited)
            self.reached = len(visited)

            if self.reached >= total:
                self.state = "done"
                self.reason = ""
                self.obstacle_blocked = False
                self.patrol_stats = {
                    "order_mode": self.order_mode,
                    "order": [],
                    "order_points": [],
                    "total_steps": 0,
                    "fixed_order": [],
                    "fixed_steps": 0,
                    "optimized_order": [],
                    "optimized_steps": 0,
                    "planning_ms": 0.0,
                    "replans": 0,
                    "completed": True,
                }
                return True, "ok"

            remaining = [index for index in range(total) if index not in visited]
            fixed_order = list(remaining)
            optimized_order = self._optimize_order(current, points, remaining)

            started = time.perf_counter()
            fixed_path, fixed_steps, fixed_failed = self._plan_order_locked(
                current, points, fixed_order
            )
            optimized_path, optimized_steps, optimized_failed = self._plan_order_locked(
                current, points, optimized_order
            )
            planning_ms = round((time.perf_counter() - started) * 1000, 2)

            chosen_order = fixed_order
            chosen_path = fixed_path
            chosen_steps = fixed_steps
            failed_index = fixed_failed

            if self.order_mode == "optimized" and optimized_path is not None:
                if fixed_path is None or optimized_steps <= fixed_steps:
                    chosen_order = optimized_order
                    chosen_path = optimized_path
                    chosen_steps = optimized_steps
                    failed_index = optimized_failed

            if chosen_path is None:
                target = points[failed_index] if failed_index is not None else current
                self.state = "blocked"
                self.reason = f"巡检点 {failed_index + 1} ({target[0]}, {target[1]}) 不可达"
                self.obstacle_blocked = False
                self.patrol_stats = None
                return False, self.reason

            self.state = "patrolling"
            self.reason = ""
            self.obstacle_blocked = False
            self.patrol_stats = {
                "order_mode": self.order_mode,
                "order": [index + 1 for index in chosen_order],
                "order_points": [list(points[index]) for index in chosen_order],
                "total_steps": chosen_steps,
                "fixed_order": [index + 1 for index in fixed_order],
                "fixed_steps": fixed_steps,
                "optimized_order": [index + 1 for index in optimized_order],
                "optimized_steps": optimized_steps,
                "planning_ms": planning_ms,
                "replans": 0,
                "completed": False,
            }

            targets = [(index, points[index]) for index in chosen_order]
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._worker_thread = threading.Thread(
                target=self._patrol_worker,
                args=(targets, stop_event),
                name="patrol-worker",
                daemon=True,
            )
            self._worker_thread.start()
            return True, "ok"

    def _patrol_worker(self, targets, stop_event):
        """后台线程：逐段推进，下一步被动态障碍占用时局部重规划。"""
        try:
            for point_index, target in targets:
                if stop_event.is_set():
                    return

                with self.lock:
                    if stop_event.is_set():
                        return
                    path = self._plan_locked((self.x, self.y), target)
                    if path is None:
                        self._fail_patrol_locked()
                        return

                path_index = 0
                blocked_retries = 0

                while path_index < len(path) - 1:
                    if stop_event.wait(self.step_interval):
                        return

                    with self.lock:
                        if stop_event.is_set():
                            return

                        current = (self.x, self.y)
                        next_cell = tuple(path[path_index + 1])

                        if not self._robot_can_enter_locked(next_cell):
                            self._mark_dynamic_block_locked(next_cell)
                            path, path_index, blocked_retries, failed = self._replan_step_locked(
                                current, target, blocked_retries, path, path_index
                            )
                            if failed:
                                self._fail_patrol_locked()
                                return
                            continue

                        self._move_to_locked(next_cell)
                        path_index += 1
                        blocked_retries = 0
                        self.state = "patrolling"
                        self.reason = ""
                        self.obstacle_blocked = False

                with self.lock:
                    if stop_event.is_set():
                        return
                    self._patrol_visited.add(point_index)
                    self.reached = len(self._patrol_visited)

            with self.lock:
                if stop_event.is_set():
                    return
                if self.reached >= len(self.patrol_points):
                    self.state = "done"
                    self.reason = ""
                    self.obstacle_blocked = False
                    if self.patrol_stats is not None:
                        self.patrol_stats["completed"] = True
        finally:
            # 线程退出后清理引用，避免 stop() 误判为仍在运行
            with self.lock:
                if self._worker_thread is threading.current_thread():
                    self._worker_thread = None

    def _robot_can_enter_locked(self, position):
        """机器人可进入：地图内、非静态障碍、当前没有动态障碍。"""
        if not self._in_bounds(*position):
            return False
        if position in self.obstacles:
            return False
        if position in self._obstacle_positions_locked():
            return False
        return True

    def _mark_dynamic_block_locked(self, next_cell):
        """记录受阻状态；只有动态障碍占位时才标记 obstacle_blocked。"""
        if next_cell in self._obstacle_positions_locked():
            self.state = "blocked"
            self.reason = DYNAMIC_BLOCK_REASON
            self.obstacle_blocked = True
        else:
            self.state = "blocked"
            self.reason = "前方存在障碍物"
            self.obstacle_blocked = False

    def _replan_step_locked(
        self, current, target, blocked_retries, fallback_path=None, fallback_index=0
    ):
        """对当前目标做局部重规划，超过次数上限返回失败标记。"""
        if self.patrol_stats is not None:
            self.patrol_stats["replans"] += 1

        new_path = self._plan_locked(current, target)
        if new_path is None or len(new_path) < 2:
            blocked_retries += 1
            if blocked_retries >= MAX_REPLANS:
                return None, 0, blocked_retries, True
            # 保留旧路径，下一轮刷新继续尝试重规划
            return fallback_path, fallback_index, blocked_retries, False

        self.state = "patrolling"
        self.reason = ""
        self.obstacle_blocked = False
        return new_path, 0, 0, False

    def _fail_patrol_locked(self):
        self.state = "blocked"
        self.reason = DYNAMIC_REPLAN_FAIL_REASON
        self.obstacle_blocked = True
        if self.patrol_stats is not None:
            self.patrol_stats["completed"] = False

    def _move_to_locked(self, position):
        dx = position[0] - self.x
        dy = position[1] - self.y
        self.heading = self._heading_for_step(dx, dy)
        self.x, self.y = position
        self.battery = max(0, self.battery - 1)

    # ------------------------------------------------------------------
    # 快递配送
    # ------------------------------------------------------------------
    def start_delivery(self, x, y):
        """按坐标创建订单，先取件再送达指定收货点。

        返回 ``(success, message)``。坐标非整数、越界、落在障碍格或电量不足时
        抛出 :class:`DeliveryError`，由路由层转成对应错误码；取件点或收货点
        不可达时订单保持「待配送」，机器人置为 ``blocked``。
        """
        return self._start_delivery(x, y, "收货点")

    def start_delivery_by_index(self, delivery_index):
        """兼容固定收货点下拉框：按 1 起算编号下单。"""
        if (
            type(delivery_index) is not int
            or not 1 <= delivery_index <= len(self.delivery_points)
        ):
            raise DeliveryError(4006, "收货点编号无效")

        target = self.delivery_points[delivery_index - 1]
        return self._start_delivery(
            target[0],
            target[1],
            f"收货点 {delivery_index}",
        )

    def _start_delivery(self, x, y, label):
        """校验坐标并启动配送线程，``label`` 只用于拼接中文原因。"""
        if type(x) is not int or type(y) is not int:
            raise DeliveryError(DELIVERY_INVALID_COORD, "收货点 x、y 必须是整数")

        if not self._in_bounds(x, y):
            raise DeliveryError(
                DELIVERY_OUT_OF_BOUNDS,
                f"收货点 ({x}, {y}) 越界，x 需在 0-{self.width - 1}、"
                f"y 需在 0-{self.height - 1}",
            )

        if (x, y) in self.obstacles:
            raise DeliveryError(
                DELIVERY_OBSTACLE,
                f"收货点 ({x}, {y}) 位于障碍格，请重新选择",
            )

        # 先停止旧线程，避免巡检和配送同时推进；重复下单会替换旧订单
        self.stop()

        with self.lock:
            pickup = tuple(self.pickup_point)
            target = (x, y)
            current = (self.x, self.y)

            pickup_path = self._plan_locked(current, pickup)
            if pickup_path is None:
                self._create_order_locked(pickup, target)
                self.state = "blocked"
                self.reason = f"揽收点 ({pickup[0]}, {pickup[1]}) 不可达"
                self.obstacle_blocked = False
                return False, self.reason

            delivery_path = self._plan_locked(pickup, target)
            if delivery_path is None:
                self._create_order_locked(pickup, target)
                self.state = "blocked"
                self.reason = f"{label} ({target[0]}, {target[1]}) 不可达"
                self.obstacle_blocked = False
                return False, self.reason

            # 两段路径拼接，取件点只保留一次
            full_path = pickup_path + delivery_path[1:]
            pickup_index = len(pickup_path) - 1
            total_steps = len(full_path) - 1

            # 电量按完整配送路径校验，不足时直接拒绝，不创建订单
            if self.battery < total_steps:
                raise DeliveryError(
                    DELIVERY_BATTERY_LOW,
                    f"电量不足：配送至 ({target[0]}, {target[1]}) 需要 "
                    f"{total_steps} 格电量，当前电量 {self.battery}",
                )

            order_id = self._create_order_locked(pickup, target)
            self.delivery["progress"]["total"] = total_steps

            # 机器人已经站在揽收点上时，订单立即进入已取件状态
            if pickup_index == 0:
                self.delivery["status"] = DELIVERY_PICKED

            self.state = "delivering"
            self.reason = ""
            self.obstacle_blocked = False
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._worker_thread = threading.Thread(
                target=self._delivery_worker,
                args=(pickup, target, order_id, stop_event),
                name="delivery-worker",
                daemon=True,
            )
            self._worker_thread.start()
            return True, "ok"

    def _create_order_locked(self, pickup, target):
        """生成订单号并写入待配送订单，调用方需持有锁。"""
        self._order_seq += 1
        order_id = f"D{self._order_seq:04d}"
        self.delivery = {
            "order_id": order_id,
            "pickup_point": [pickup[0], pickup[1]],
            "delivery_point": [target[0], target[1]],
            "status": DELIVERY_PENDING,
            "progress": {"current": 0, "total": 0},
        }
        return order_id

    def _delivery_worker(self, pickup, target, order_id, stop_event):
        """后台线程：先取件再送达，被动态障碍挡住时局部重规划。"""
        try:
            targets = [(pickup, "pickup"), (target, "delivery")]
            for target_index, (waypoint, phase) in enumerate(targets):
                if stop_event.is_set():
                    return

                with self.lock:
                    if stop_event.is_set():
                        return
                    if self.delivery is None or self.delivery["order_id"] != order_id:
                        return
                    path = self._plan_locked((self.x, self.y), waypoint)
                    if path is None:
                        self._fail_delivery_locked()
                        return

                path_index = 0
                blocked_retries = 0

                while path_index < len(path) - 1:
                    if stop_event.wait(self.step_interval):
                        return

                    with self.lock:
                        if stop_event.is_set():
                            return
                        if self.delivery is None or self.delivery["order_id"] != order_id:
                            return

                        current = (self.x, self.y)
                        next_cell = tuple(path[path_index + 1])

                        if not self._robot_can_enter_locked(next_cell):
                            self._mark_dynamic_block_locked(next_cell)
                            path, path_index, blocked_retries, failed = self._replan_delivery_locked(
                                current,
                                waypoint,
                                target,
                                target_index,
                                blocked_retries,
                                path,
                                path_index,
                            )
                            if failed:
                                self._fail_delivery_locked()
                                return
                            continue

                        self._move_to_locked(next_cell)
                        path_index += 1
                        blocked_retries = 0
                        self.state = "delivering"
                        self.reason = ""
                        self.obstacle_blocked = False
                        self.delivery["progress"]["current"] += 1

                        if (
                            phase == "pickup"
                            and self.delivery["status"] == DELIVERY_PENDING
                        ):
                            self.delivery["status"] = DELIVERY_PICKED

                if phase == "pickup":
                    with self.lock:
                        if stop_event.is_set():
                            return
                        if self.delivery is None or self.delivery["order_id"] != order_id:
                            return
                        if self.delivery["status"] == DELIVERY_PENDING:
                            self.delivery["status"] = DELIVERY_PICKED

            with self.lock:
                if stop_event.is_set():
                    return
                if self.delivery is None or self.delivery["order_id"] != order_id:
                    return
                self.delivery["status"] = DELIVERY_DELIVERED
                self.delivery["progress"]["current"] = self.delivery["progress"]["total"]
                self.state = "delivered"
                self.reason = ""
                self.obstacle_blocked = False
        finally:
            with self.lock:
                if self._worker_thread is threading.current_thread():
                    self._worker_thread = None

    def _replan_delivery_locked(
        self,
        current,
        waypoint,
        final_target,
        target_index,
        blocked_retries,
        fallback_path=None,
        fallback_index=0,
    ):
        """配送局部重规划；同时更新剩余步数，保证进度条不会超过总量。"""
        new_path = self._plan_locked(current, waypoint)
        if new_path is None or len(new_path) < 2:
            blocked_retries += 1
            if blocked_retries >= MAX_REPLANS:
                return None, 0, blocked_retries, True
            # 保留旧路径，下一轮刷新继续尝试重规划
            return fallback_path, fallback_index, blocked_retries, False

        if self.delivery is not None:
            remaining = len(new_path) - 1
            if target_index == 0:
                tail = self._plan_locked(tuple(waypoint), tuple(final_target))
                if tail is not None:
                    remaining += len(tail) - 1
            self.delivery["progress"]["total"] = max(
                self.delivery["progress"]["total"],
                self.delivery["progress"]["current"] + remaining,
            )

        self.state = "delivering"
        self.reason = ""
        self.obstacle_blocked = False
        return new_path, 0, 0, False

    def _fail_delivery_locked(self):
        self.state = "blocked"
        self.reason = DYNAMIC_REPLAN_FAIL_REASON
        self.obstacle_blocked = True

    # ------------------------------------------------------------------
    # 停止与复位
    # ------------------------------------------------------------------
    def stop(self):
        """立即停止巡检或配送线程，恢复手动控制；动态障碍继续运行。"""
        with self.lock:
            self._stop_event.set()
            thread = self._worker_thread
            self._worker_thread = None
            if self.state in ("patrolling", "delivering", "blocked"):
                self.state = "idle"
                self.reason = ""
                self.obstacle_blocked = False

        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2)
        return self.snapshot()

    def reset(self):
        """停止巡检并把机器人、订单和动态障碍全部复位。"""
        self.stop()
        with self.lock:
            self._reset_state()
            self._reset_obstacles_locked()
        return self.snapshot()
