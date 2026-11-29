"""智能巡检机器人二维仿真核心。

本模块集中管理地图、机器人状态、A* 路径规划、虚拟传感器、自动巡检和
快递配送线程。路由层只负责参数校验与响应封装，所有状态修改都在
``self.lock`` 内完成。
"""

from __future__ import annotations

import heapq
import json
import os
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_MAP_PATH = BASE_DIR / "map.json"

# 巡检/配送线程每推进一格的间隔（秒），可通过环境变量覆盖，便于测试缩短等待时间
STEP_INTERVAL = 0.4
# 传感器最大探测距离（格）；超过该距离仍未遇到阻挡则视为畅通
SENSOR_RANGE = 5
# 初始电量
FULL_BATTERY = 100

# 配送包裹状态
DELIVERY_PENDING = "pending"
DELIVERY_PICKED = "picked"
DELIVERY_DELIVERED = "delivered"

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


class Simulation:
    """单进程内存态仿真。

    机器人状态字段与接口约定保持一致：
    ``x``、``y``、``heading``、``state``、``battery``、``reason``、
    ``patrol_progress``、``sensor``、``delivery``。
    """

    def __init__(self, map_path=None, step_interval=None):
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
        start = config.get("robot_start", [1, 1])
        self.robot_start = (int(start[0]), int(start[1]))

        pickup = config.get("pickup_point", start)
        self.pickup_point = (int(pickup[0]), int(pickup[1]))
        self.delivery_points = [
            [int(point[0]), int(point[1])]
            for point in config.get("delivery_points", [])
        ]

        if step_interval is None:
            step_interval = os.environ.get("SIM_STEP_INTERVAL", STEP_INTERVAL)
        self.step_interval = float(step_interval)

        self.lock = threading.RLock()
        self._stop_event = threading.Event()
        self._worker_thread = None
        self._order_seq = 0
        self._reset_state()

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

    def map_payload(self):
        """返回地图配置副本，避免路由层拿到内部可变对象。"""
        return {
            "width": self.width,
            "height": self.height,
            "obstacles": [list(point) for point in sorted(self.obstacles)],
            "patrol_points": [list(point) for point in self.patrol_points],
            "pickup_point": list(self.pickup_point),
            "delivery_points": [list(point) for point in self.delivery_points],
            "robot_start": list(self.robot_start),
        }

    def snapshot(self):
        """返回机器人完整状态副本，包含实时传感器读数。"""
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
        for distance in range(1, SENSOR_RANGE + 1):
            next_x = self.x + dx * distance
            next_y = self.y + dy * distance
            if not self._in_bounds(next_x, next_y):
                return {"front": "boundary", "distance": distance}
            if (next_x, next_y) in self.obstacles:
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
                    return False, self.reason

                if (next_x, next_y) in self.obstacles:
                    self.state = "blocked"
                    self.reason = "前方存在障碍物"
                    return False, self.reason

                self.x, self.y = next_x, next_y
                self.battery = max(0, self.battery - 1)

            self.state = "idle"
            self.reason = ""
            return True, "ok"

    # ------------------------------------------------------------------
    # A* 路径规划
    # ------------------------------------------------------------------
    def plan_path(self, target_x, target_y):
        """从机器人当前位置规划到目标点的完整格子序列。"""
        with self.lock:
            return self._plan_locked((self.x, self.y), (int(target_x), int(target_y)))

    def _plan_locked(self, start, goal):
        """A*：4 邻域，曼哈顿距离启发式，返回含起点和终点的路径。"""
        if not self._in_bounds(*goal) or goal in self.obstacles:
            return None
        if start == goal:
            return [list(start)]

        open_heap = [(self._manhattan(start, goal), 0, start)]
        came_from = {}
        best_cost = {start: 0}

        while open_heap:
            _, cost, current = heapq.heappop(open_heap)
            if current == goal:
                return self._reconstruct_path(came_from, current)
            if cost > best_cost.get(current, float("inf")):
                continue

            for dx, dy in DIRECTION_VECTORS.values():
                neighbor = (current[0] + dx, current[1] + dy)
                if not self._in_bounds(*neighbor) or neighbor in self.obstacles:
                    continue
                next_cost = cost + 1
                if next_cost >= best_cost.get(neighbor, float("inf")):
                    continue
                best_cost[neighbor] = next_cost
                came_from[neighbor] = current
                priority = next_cost + self._manhattan(neighbor, goal)
                heapq.heappush(open_heap, (priority, next_cost, neighbor))

        return None

    def _reconstruct_path(self, came_from, current):
        path = [list(current)]
        while current in came_from:
            current = came_from[current]
            path.append(list(current))
        path.reverse()
        return path

    @staticmethod
    def _manhattan(point, goal):
        return abs(point[0] - goal[0]) + abs(point[1] - goal[1])

    def _in_bounds(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height

    # ------------------------------------------------------------------
    # 自动巡检
    # ------------------------------------------------------------------
    def start_patrol(self):
        """按巡检点顺序规划整条路径并启动后台线程。

        返回 ``(success, message)``。任一段不可达时整体不启动。
        """
        # 先停止旧线程，避免重复启动产生两个推进线程
        self.stop()

        with self.lock:
            points = [tuple(point) for point in self.patrol_points]
            total = len(points)
            current = (self.x, self.y)

            # 机器人已经站在前面的巡检点上时，直接从下一个点继续
            reached = 0
            while reached < total and points[reached] == current:
                reached += 1
            self.reached = reached

            if reached >= total:
                self.state = "done"
                self.reason = ""
                return True, "ok"

            full_path = []
            for index in range(reached, total):
                target = points[index]
                segment = self._plan_locked(current, target)
                if segment is None:
                    self.state = "blocked"
                    self.reason = (
                        f"巡检点 {index + 1} ({target[0]}, {target[1]}) 不可达"
                    )
                    return False, self.reason

                if full_path:
                    full_path.extend(segment[1:])
                else:
                    full_path.extend(segment)
                current = target

            self.state = "patrolling"
            self.reason = ""
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._worker_thread = threading.Thread(
                target=self._patrol_worker,
                args=(full_path, stop_event),
                name="patrol-worker",
                daemon=True,
            )
            self._worker_thread.start()
            return True, "ok"

    def _patrol_worker(self, path, stop_event):
        """后台线程：按固定间隔逐格推进，走完全部巡检点后置为 done。"""
        try:
            for index in range(1, len(path)):
                if stop_event.wait(self.step_interval):
                    return

                previous = path[index - 1]
                current = path[index]

                with self.lock:
                    if stop_event.is_set():
                        return

                    dx = current[0] - previous[0]
                    dy = current[1] - previous[1]
                    self.heading = VECTOR_HEADINGS.get((dx, dy), self.heading)
                    self.x, self.y = current
                    self.battery = max(0, self.battery - 1)

                    while (
                        self.reached < len(self.patrol_points)
                        and self.patrol_points[self.reached] == [self.x, self.y]
                    ):
                        self.reached += 1

                    if self.reached >= len(self.patrol_points):
                        break

            with self.lock:
                if stop_event.is_set():
                    return
                if self.reached >= len(self.patrol_points):
                    self.state = "done"
                    self.reason = ""
        finally:
            # 线程退出后清理引用，避免 stop() 误判为仍在运行
            with self.lock:
                if self._worker_thread is threading.current_thread():
                    self._worker_thread = None

    # ------------------------------------------------------------------
    # 快递配送
    # ------------------------------------------------------------------
    def start_delivery(self, delivery_index):
        """创建订单，先取件再送达指定收货点。

        ``delivery_index`` 为 1 起算的收货点编号。返回 ``(success, message)``；
        取件点或收货点不可达时订单保持「待配送」，机器人置为 ``blocked``。
        """
        if (
            type(delivery_index) is not int
            or not 1 <= delivery_index <= len(self.delivery_points)
        ):
            raise ValueError("收货点编号无效")

        # 先停止旧线程，避免巡检和配送同时推进
        self.stop()

        with self.lock:
            pickup = tuple(self.pickup_point)
            target = tuple(self.delivery_points[delivery_index - 1])
            current = (self.x, self.y)

            self._order_seq += 1
            order_id = f"D{self._order_seq:04d}"
            self.delivery = {
                "order_id": order_id,
                "pickup_point": [pickup[0], pickup[1]],
                "delivery_point": [target[0], target[1]],
                "status": DELIVERY_PENDING,
                "progress": {"current": 0, "total": 0},
            }

            pickup_path = self._plan_locked(current, pickup)
            if pickup_path is None:
                self.state = "blocked"
                self.reason = f"揽收点 ({pickup[0]}, {pickup[1]}) 不可达"
                return False, self.reason

            delivery_path = self._plan_locked(pickup, target)
            if delivery_path is None:
                self.state = "blocked"
                self.reason = (
                    f"收货点 {delivery_index} ({target[0]}, {target[1]}) 不可达"
                )
                return False, self.reason

            # 两段路径拼接，取件点只保留一次
            full_path = pickup_path + delivery_path[1:]
            pickup_index = len(pickup_path) - 1
            self.delivery["progress"]["total"] = len(full_path) - 1

            # 机器人已经站在揽收点上时，订单立即进入已取件状态
            if pickup_index == 0:
                self.delivery["status"] = DELIVERY_PICKED

            self.state = "delivering"
            self.reason = ""
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._worker_thread = threading.Thread(
                target=self._delivery_worker,
                args=(full_path, pickup_index, order_id, stop_event),
                name="delivery-worker",
                daemon=True,
            )
            self._worker_thread.start()
            return True, "ok"

    def _delivery_worker(self, path, pickup_index, order_id, stop_event):
        """后台线程：先取件再送达，完成后把包裹置为已签收。"""
        try:
            for index in range(len(path)):
                if index > 0 and stop_event.wait(self.step_interval):
                    return

                with self.lock:
                    if stop_event.is_set():
                        return
                    if self.delivery is None or self.delivery["order_id"] != order_id:
                        return

                    if index > 0:
                        previous = path[index - 1]
                        current = path[index]
                        dx = current[0] - previous[0]
                        dy = current[1] - previous[1]
                        self.heading = VECTOR_HEADINGS.get((dx, dy), self.heading)
                        self.x, self.y = current
                        self.battery = max(0, self.battery - 1)

                    if (
                        index == pickup_index
                        and self.delivery["status"] == DELIVERY_PENDING
                    ):
                        self.delivery["status"] = DELIVERY_PICKED

                    self.delivery["progress"]["current"] = index

            with self.lock:
                if stop_event.is_set():
                    return
                if self.delivery is None or self.delivery["order_id"] != order_id:
                    return
                self.delivery["status"] = DELIVERY_DELIVERED
                self.delivery["progress"]["current"] = self.delivery["progress"]["total"]
                self.state = "delivered"
                self.reason = ""
        finally:
            with self.lock:
                if self._worker_thread is threading.current_thread():
                    self._worker_thread = None

    def stop(self):
        """立即停止巡检或配送线程，恢复手动控制。"""
        with self.lock:
            self._stop_event.set()
            thread = self._worker_thread
            self._worker_thread = None
            if self.state in ("patrolling", "delivering", "blocked"):
                self.state = "idle"
                self.reason = ""

        if thread is not None and thread.is_alive():
            thread.join(timeout=2)
        return self.snapshot()

    def reset(self):
        """停止巡检并把机器人复位到起点，电量恢复满格。"""
        self.stop()
        with self.lock:
            self._reset_state()
        return self.snapshot()
