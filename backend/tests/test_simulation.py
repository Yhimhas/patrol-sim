"""仿真核心单元测试：移动、A*、传感器、巡检、配送与复位。"""

import json
import time

import pytest

from simulation import (
    DYNAMIC_BLOCK_REASON,
    DYNAMIC_REPLAN_FAIL_REASON,
    DeliveryError,
    Simulation,
)


def wait_until(predicate, timeout=5.0, interval=0.005):
    """轮询等待条件成立，超时返回 False。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def write_map(tmp_path, config):
    path = tmp_path / "map.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return path


def assert_valid_path(sim, path):
    """路径必须逐格相邻、8 邻域合法、不穿静态障碍且不穿角。"""
    assert path
    for x, y in path:
        assert (x, y) not in sim.obstacles
    for previous, current in zip(path, path[1:]):
        dx = current[0] - previous[0]
        dy = current[1] - previous[1]
        assert max(abs(dx), abs(dy)) == 1
        if dx != 0 and dy != 0:
            assert (previous[0] + dx, previous[1]) not in sim.obstacles
            assert (previous[0], previous[1] + dy) not in sim.obstacles


@pytest.fixture()
def sim():
    instance = Simulation(step_interval=0.001, dynamic=False)
    yield instance
    instance.shutdown()
    instance.stop()


def test_initial_state(sim):
    robot = sim.snapshot()
    assert robot["x"] == 1 and robot["y"] == 1
    assert robot["heading"] == "N"
    assert robot["state"] == "idle"
    assert robot["battery"] == 100
    assert robot["reason"] == ""
    assert robot["patrol_progress"] == {"reached": 0, "total": 4}
    assert robot["sensor"] == {"front": "boundary", "distance": 2}
    assert robot["delivery"] is None


def test_move_success_updates_heading_and_battery(sim):
    success, message = sim.move("right", 2)
    assert success is True
    assert message == "ok"

    robot = sim.snapshot()
    assert (robot["x"], robot["y"]) == (3, 1)
    assert robot["heading"] == "E"
    assert robot["state"] == "idle"
    assert robot["battery"] == 98


def test_move_blocked_by_boundary(sim):
    success, message = sim.move("up", 5)
    assert success is False
    assert message == "已到达地图边界"

    robot = sim.snapshot()
    assert (robot["x"], robot["y"]) == (1, 0)
    assert robot["heading"] == "N"
    assert robot["state"] == "blocked"
    assert robot["reason"] == "已到达地图边界"


def test_move_blocked_by_obstacle(sim):
    assert sim.move("right", 9)[0] is True
    success, message = sim.move("down", 1)
    assert success is False
    assert message == "前方存在障碍物"

    robot = sim.snapshot()
    assert (robot["x"], robot["y"]) == (10, 1)
    assert robot["heading"] == "S"
    assert robot["state"] == "blocked"
    assert robot["reason"] == "前方存在障碍物"


def test_plan_path_is_reachable_and_avoids_obstacles(sim):
    path = sim.plan_path(17, 10)
    assert path is not None
    assert path[0] == [1, 1]
    assert path[-1] == [17, 10]
    assert len(path) >= 19

    assert_valid_path(sim, path)


def test_plan_path_returns_none_for_blocked_or_invalid_target(sim):
    assert sim.plan_path(7, 2) is None  # 目标本身是障碍
    assert sim.plan_path(20, 1) is None  # 目标越界
    assert sim.plan_path(-1, 1) is None


def test_sensor_changes_with_heading_and_position(sim):
    assert sim.snapshot()["sensor"] == {"front": "boundary", "distance": 2}

    assert sim.move("down", 1)[0] is True
    assert sim.snapshot()["sensor"] == {"front": "clear", "distance": None}

    assert sim.move("up", 1)[0] is True
    assert sim.move("right", 8)[0] is True
    assert sim.move("down", 1)[0] is True
    assert sim.move("right", 1)[0] is False

    robot = sim.snapshot()
    assert robot["heading"] == "E"
    assert robot["sensor"] == {"front": "obstacle", "distance": 1}


def test_start_patrol_reaches_all_points_in_order(sim):
    success, message = sim.start_patrol()
    assert success is True
    assert message == "ok"

    assert wait_until(lambda: sim.snapshot()["state"] == "done", timeout=5.0)

    robot = sim.snapshot()
    assert robot["patrol_progress"] == {"reached": 4, "total": 4}
    assert (robot["x"], robot["y"]) == (2, 10)
    assert robot["state"] == "done"
    assert robot["reason"] == ""


def test_start_patrol_skips_points_already_reached(sim):
    assert sim.move("down", 1)[0] is True  # (1, 2)
    assert sim.move("right", 1)[0] is True  # (2, 2)，正好是 1 号巡检点

    assert sim.start_patrol()[0] is True
    assert wait_until(lambda: sim.snapshot()["state"] == "done", timeout=5.0)

    robot = sim.snapshot()
    assert robot["patrol_progress"] == {"reached": 4, "total": 4}
    assert (robot["x"], robot["y"]) == (2, 10)


def test_patrol_does_not_start_when_point_unreachable(tmp_path):
    config = {
        "width": 6,
        "height": 4,
        "obstacles": [[2, 1], [2, 3], [1, 2], [3, 2]],
        "patrol_points": [[1, 1], [2, 2]],
        "robot_start": [0, 0],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)

    success, message = sim.start_patrol()
    assert success is False
    assert "巡检点 2" in message
    assert "不可达" in message

    robot = sim.snapshot()
    assert robot["state"] == "blocked"
    assert robot["reason"] == message
    assert robot["patrol_progress"]["reached"] == 0


def test_stop_patrol_allows_manual_control():
    sim = Simulation(step_interval=0.05, dynamic=False)
    assert sim.start_patrol()[0] is True
    assert sim.snapshot()["state"] == "patrolling"

    sim.stop()
    assert sim.snapshot()["state"] == "idle"

    assert sim.move("right", 1)[0] is True
    assert sim.snapshot()["state"] == "idle"


def test_move_is_rejected_while_patrolling():
    sim = Simulation(step_interval=0.05, dynamic=False)
    assert sim.start_patrol()[0] is True

    success, message = sim.move("right", 1)
    assert success is False
    assert "自动巡检进行中" in message

    sim.stop()


def test_reset_restores_start_and_battery(sim):
    assert sim.move("right", 2)[0] is True
    assert sim.move("down", 1)[0] is True

    robot = sim.reset()
    assert (robot["x"], robot["y"]) == (1, 1)
    assert robot["heading"] == "N"
    assert robot["state"] == "idle"
    assert robot["battery"] == 100
    assert robot["reason"] == ""
    assert robot["patrol_progress"] == {"reached": 0, "total": 4}


def test_delivery_picks_up_then_delivers():
    sim = Simulation(step_interval=0.02, dynamic=False)
    try:
        success, message = sim.start_delivery_by_index(1)
        assert success is True
        assert message == "ok"

        robot = sim.snapshot()
        assert robot["state"] == "delivering"
        assert robot["delivery"] == {
            "order_id": "D0001",
            "pickup_point": [2, 1],
            "delivery_point": [18, 1],
            "status": "pending",
            "progress": {"current": 0, "total": 17},
        }

        assert wait_until(
            lambda: sim.snapshot()["delivery"]["status"] == "picked", timeout=5.0
        )
        picked = sim.snapshot()
        assert (picked["x"], picked["y"]) == (2, 1)
        assert picked["state"] == "delivering"
        assert picked["delivery"]["progress"]["current"] == 1

        assert wait_until(lambda: sim.snapshot()["state"] == "delivered", timeout=5.0)
        robot = sim.snapshot()
        assert (robot["x"], robot["y"]) == (18, 1)
        assert robot["delivery"]["status"] == "delivered"
        assert robot["delivery"]["progress"] == {"current": 17, "total": 17}
    finally:
        sim.stop()


def test_delivery_unreachable_keeps_package_pending(tmp_path):
    config = {
        "width": 6,
        "height": 4,
        "obstacles": [[4, 3], [5, 2]],
        "patrol_points": [[1, 1]],
        "pickup_point": [1, 0],
        "delivery_points": [[5, 3], [2, 2], [3, 3]],
        "robot_start": [0, 0],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        success, message = sim.start_delivery_by_index(1)
        assert success is False
        assert "收货点 1" in message
        assert "不可达" in message

        robot = sim.snapshot()
        assert robot["state"] == "blocked"
        assert robot["reason"] == message
        assert (robot["x"], robot["y"]) == (0, 0)
        assert robot["delivery"]["status"] == "pending"
        assert robot["delivery"]["progress"] == {"current": 0, "total": 0}
    finally:
        sim.stop()


def test_delivery_unreachable_pickup_keeps_package_pending(tmp_path):
    config = {
        "width": 5,
        "height": 3,
        "obstacles": [[1, 1], [3, 1], [2, 0], [2, 2]],
        "patrol_points": [[0, 0]],
        "pickup_point": [2, 1],
        "delivery_points": [[4, 0], [4, 2], [0, 2]],
        "robot_start": [0, 0],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        success, message = sim.start_delivery_by_index(1)
        assert success is False
        assert "揽收点" in message
        assert "不可达" in message

        robot = sim.snapshot()
        assert robot["state"] == "blocked"
        assert robot["delivery"]["status"] == "pending"
        assert robot["delivery"]["progress"] == {"current": 0, "total": 0}
    finally:
        sim.stop()


def test_move_is_rejected_while_delivering():
    sim = Simulation(step_interval=0.05, dynamic=False)
    try:
        assert sim.start_delivery_by_index(1)[0] is True
        success, message = sim.move("right", 1)
        assert success is False
        assert "快递配送进行中" in message
    finally:
        sim.stop()


def test_reset_clears_delivery(sim):
    assert sim.start_delivery_by_index(1)[0] is True
    robot = sim.reset()
    assert robot["delivery"] is None
    assert robot["state"] == "idle"
    assert robot["reason"] == ""


def test_delivery_accepts_custom_coordinate():
    sim = Simulation(step_interval=0.02, dynamic=False)
    try:
        success, message = sim.start_delivery(18, 11)
        assert success is True
        assert message == "ok"

        robot = sim.snapshot()
        assert robot["state"] == "delivering"
        assert robot["delivery"]["delivery_point"] == [18, 11]
        assert robot["delivery"]["progress"] == {"current": 0, "total": 19}

        assert wait_until(lambda: sim.snapshot()["state"] == "delivered", timeout=5.0)
        robot = sim.snapshot()
        assert (robot["x"], robot["y"]) == (18, 11)
        assert robot["delivery"]["status"] == "delivered"
    finally:
        sim.stop()


@pytest.mark.parametrize(
    ("x", "y"),
    [(20, 1), (-1, 1), (1, 12), (1, -1)],
)
def test_delivery_rejects_out_of_bounds(sim, x, y):
    with pytest.raises(DeliveryError) as excinfo:
        sim.start_delivery(x, y)

    assert excinfo.value.code == 4008
    assert "越界" in excinfo.value.message

    robot = sim.snapshot()
    assert robot["state"] == "idle"
    assert robot["delivery"] is None


def test_delivery_rejects_obstacle(sim):
    with pytest.raises(DeliveryError) as excinfo:
        sim.start_delivery(7, 2)

    assert excinfo.value.code == 4009
    assert "障碍" in excinfo.value.message

    robot = sim.snapshot()
    assert robot["state"] == "idle"
    assert robot["delivery"] is None


@pytest.mark.parametrize(
    ("x", "y"),
    [(1.5, 2), (2, "3"), (True, 2), (None, 2)],
)
def test_delivery_rejects_non_integer_coordinate(sim, x, y):
    with pytest.raises(DeliveryError) as excinfo:
        sim.start_delivery(x, y)

    assert excinfo.value.code == 4005
    assert "整数" in excinfo.value.message
    assert sim.snapshot()["delivery"] is None


def test_delivery_rejects_low_battery():
    sim = Simulation(step_interval=0.001, dynamic=False)
    try:
        with sim.lock:
            sim.battery = 10

        with pytest.raises(DeliveryError) as excinfo:
            sim.start_delivery(18, 11)

        assert excinfo.value.code == 4010
        assert "电量不足" in excinfo.value.message

        robot = sim.snapshot()
        assert robot["battery"] == 10
        assert robot["state"] == "idle"
        assert robot["delivery"] is None
    finally:
        sim.stop()


def test_delivery_replaces_previous_target():
    sim = Simulation(step_interval=0.05, dynamic=False)
    try:
        assert sim.start_delivery(18, 1)[0] is True
        first = sim.snapshot()["delivery"]
        assert first["order_id"] == "D0001"
        assert first["delivery_point"] == [18, 1]

        # 配送途中重新选择收货点，旧订单被新订单替换
        assert sim.start_delivery(2, 11)[0] is True
        second = sim.snapshot()["delivery"]
        assert second["order_id"] == "D0002"
        assert second["delivery_point"] == [2, 11]
        assert second["status"] in ("pending", "picked")

        assert wait_until(lambda: sim.snapshot()["state"] == "delivered", timeout=10.0)
        robot = sim.snapshot()
        assert robot["delivery"]["order_id"] == "D0002"
        assert robot["delivery"]["delivery_point"] == [2, 11]
        assert (robot["x"], robot["y"]) == (2, 11)
    finally:
        sim.stop()


# ----------------------------------------------------------------------
# 动态障碍
# ----------------------------------------------------------------------
def test_dynamic_obstacle_moves_and_ping_pongs(tmp_path):
    config = {
        "width": 6,
        "height": 4,
        "obstacles": [],
        "patrol_points": [[5, 3]],
        "robot_start": [0, 0],
        "dynamic_obstacles": [
            {"id": "d1", "path": [[2, 1], [3, 1], [4, 1]], "loop": False, "speed": 1}
        ],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        obstacle = sim.dynamic_obstacles[0]
        assert obstacle["position"] == (2, 1)

        with sim.lock:
            sim._advance_obstacles_locked(1.0)
        assert obstacle["position"] == (3, 1)

        with sim.lock:
            sim._advance_obstacles_locked(1.0)
        assert obstacle["position"] == (4, 1)

        # 到达端点后往返
        with sim.lock:
            sim._advance_obstacles_locked(1.0)
        assert obstacle["position"] == (3, 1)

        with sim.lock:
            sim._advance_obstacles_locked(1.0)
        assert obstacle["position"] == (2, 1)

        # 回到起点后再次反向
        with sim.lock:
            sim._advance_obstacles_locked(1.0)
        assert obstacle["position"] == (3, 1)
    finally:
        sim.shutdown()


def test_dynamic_obstacle_waits_when_robot_occupies_next_cell(tmp_path):
    config = {
        "width": 5,
        "height": 3,
        "obstacles": [],
        "patrol_points": [[4, 2]],
        "robot_start": [0, 0],
        "dynamic_obstacles": [
            {"id": "d1", "path": [[2, 1], [3, 1]], "loop": False, "speed": 1}
        ],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        # 绕行到动态障碍的下一格，障碍应停在上一格等待
        assert sim.move("down", 1)[0] is True
        assert sim.move("down", 1)[0] is True
        assert sim.move("right", 3)[0] is True
        assert sim.move("up", 1)[0] is True
        assert (sim.snapshot()["x"], sim.snapshot()["y"]) == (3, 1)

        with sim.lock:
            sim._advance_obstacles_locked(1.0)

        assert sim.dynamic_obstacles[0]["position"] == (2, 1)
    finally:
        sim.shutdown()


def test_robot_blocked_by_dynamic_obstacle(tmp_path):
    config = {
        "width": 5,
        "height": 3,
        "obstacles": [],
        "patrol_points": [[4, 2]],
        "robot_start": [1, 1],
        "dynamic_obstacles": [
            {"id": "d1", "path": [[2, 1], [3, 1]], "loop": False, "speed": 1}
        ],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        success, message = sim.move("right", 1)
        assert success is False
        assert message == DYNAMIC_BLOCK_REASON

        robot = sim.snapshot()
        assert (robot["x"], robot["y"]) == (1, 1)
        assert robot["state"] == "blocked"
        assert robot["reason"] == DYNAMIC_BLOCK_REASON
        assert robot["obstacle_blocked"] is True
    finally:
        sim.shutdown()


def test_plan_path_avoids_dynamic_obstacle(tmp_path):
    config = {
        "width": 5,
        "height": 3,
        "obstacles": [],
        "patrol_points": [[4, 2]],
        "robot_start": [1, 1],
        "dynamic_obstacles": [
            {"id": "d1", "path": [[2, 1], [2, 2]], "loop": False, "speed": 1}
        ],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        path = sim.plan_path(3, 1)
        assert path is not None
        assert path[-1] == [3, 1]
        assert [2, 1] not in path
        assert_valid_path(sim, path)
    finally:
        sim.shutdown()


def test_patrol_replans_when_dynamic_obstacle_blocks(tmp_path):
    config = {
        "width": 5,
        "height": 3,
        "obstacles": [],
        "patrol_points": [[4, 1]],
        "robot_start": [0, 1],
        "dynamic_obstacles": [
            {"id": "d1", "path": [[0, 0]], "loop": False, "speed": 1}
        ],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.1, dynamic=False)
    try:
        assert sim.start_patrol()[0] is True
        assert wait_until(lambda: sim.snapshot()["x"] == 1, timeout=2.0)
        with sim.lock:
            sim.dynamic_obstacles[0]["position"] = (2, 1)

        assert wait_until(lambda: sim.snapshot()["state"] == "done", timeout=5.0)
        robot = sim.snapshot()
        assert (robot["x"], robot["y"]) == (4, 1)
        assert robot["patrol_stats"]["replans"] >= 1
    finally:
        sim.stop()
        sim.shutdown()


def test_patrol_stops_after_replan_limit(tmp_path):
    config = {
        "width": 5,
        "height": 3,
        "obstacles": [[1, 0], [2, 0], [3, 0], [4, 0], [1, 2], [2, 2], [3, 2], [4, 2]],
        "patrol_points": [[4, 1]],
        "robot_start": [0, 1],
        "dynamic_obstacles": [
            {"id": "d1", "path": [[0, 0]], "loop": False, "speed": 1}
        ],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.1, dynamic=False)
    try:
        assert sim.start_patrol()[0] is True
        assert wait_until(lambda: sim.snapshot()["x"] == 1, timeout=2.0)
        with sim.lock:
            sim.dynamic_obstacles[0]["position"] = (2, 1)

        assert wait_until(
            lambda: sim.snapshot()["reason"] == DYNAMIC_REPLAN_FAIL_REASON,
            timeout=5.0,
        )
        robot = sim.snapshot()
        assert robot["state"] == "blocked"
        assert robot["obstacle_blocked"] is True
        assert robot["patrol_stats"]["replans"] >= 3
    finally:
        sim.stop()
        sim.shutdown()


def test_pause_and_resume_obstacles(tmp_path):
    config = {
        "width": 10,
        "height": 3,
        "obstacles": [],
        "patrol_points": [[9, 2]],
        "robot_start": [0, 0],
        "dynamic_obstacles": [
            {
                "id": "d1",
                "path": [[1, 1], [2, 1], [3, 1], [4, 1], [5, 1], [6, 1], [7, 1], [8, 1]],
                "loop": True,
                "speed": 10,
            }
        ],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=True)
    try:
        assert wait_until(
            lambda: sim.snapshot()["dynamic_obstacles"][0]["x"] != 1,
            timeout=2.0,
        )

        robot = sim.pause_obstacles()
        assert robot["obstacles_paused"] is True
        paused_position = (
            robot["dynamic_obstacles"][0]["x"],
            robot["dynamic_obstacles"][0]["y"],
        )
        time.sleep(0.2)
        current = sim.snapshot()["dynamic_obstacles"][0]
        assert (current["x"], current["y"]) == paused_position

        robot = sim.resume_obstacles()
        assert robot["obstacles_paused"] is False
        assert wait_until(
            lambda: (
                sim.snapshot()["dynamic_obstacles"][0]["x"],
                sim.snapshot()["dynamic_obstacles"][0]["y"],
            )
            != paused_position,
            timeout=2.0,
        )
    finally:
        sim.shutdown()


def test_reset_restores_dynamic_obstacles(tmp_path):
    config = {
        "width": 6,
        "height": 4,
        "obstacles": [],
        "patrol_points": [[5, 3]],
        "robot_start": [0, 0],
        "dynamic_obstacles": [
            {"id": "d1", "path": [[2, 1], [3, 1], [4, 1]], "loop": True, "speed": 1}
        ],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        with sim.lock:
            sim._advance_obstacles_locked(1.0)
            sim._obstacles_paused = True
        assert sim.dynamic_obstacles[0]["position"] == (3, 1)

        robot = sim.reset()
        assert robot["obstacles_paused"] is False
        assert robot["dynamic_obstacles"][0]["x"] == 2
        assert robot["dynamic_obstacles"][0]["y"] == 1
        assert sim.dynamic_obstacles[0]["position"] == (2, 1)
    finally:
        sim.shutdown()


# ----------------------------------------------------------------------
# 算法精进
# ----------------------------------------------------------------------
def test_astar_forbids_corner_cutting(tmp_path):
    config = {
        "width": 3,
        "height": 3,
        "obstacles": [[1, 0], [0, 1]],
        "patrol_points": [[2, 2]],
        "robot_start": [0, 0],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        # 对角目标 (1,1) 两侧正交格都被堵住，禁止穿角后不可达
        assert sim.plan_path(1, 1) is None
    finally:
        sim.shutdown()


def test_smoothed_path_does_not_cross_walls(tmp_path):
    config = {
        "width": 10,
        "height": 6,
        "obstacles": [[4, 1], [4, 2], [4, 3], [4, 4]],
        "patrol_points": [[8, 3]],
        "robot_start": [1, 3],
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        path = sim.plan_path(8, 3)
        assert path is not None
        assert_valid_path(sim, path)
    finally:
        sim.shutdown()


def test_optimized_patrol_order_is_not_worse_than_fixed(tmp_path):
    config = {
        "width": 10,
        "height": 5,
        "obstacles": [],
        "patrol_points": [[1, 1], [8, 3], [8, 1], [1, 3]],
        "robot_start": [0, 0],
        "order_mode": "optimized",
    }
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001, dynamic=False)
    try:
        assert sim.start_patrol()[0] is True
        assert wait_until(lambda: sim.snapshot()["state"] == "done", timeout=5.0)

        stats = sim.snapshot()["patrol_stats"]
        assert stats["fixed_steps"] is not None
        assert stats["optimized_steps"] is not None
        assert stats["total_steps"] <= stats["fixed_steps"]
        assert stats["order"] == stats["optimized_order"]
    finally:
        sim.stop()
        sim.shutdown()


def test_planning_performance_under_10ms(sim):
    started = time.perf_counter()
    for _ in range(20):
        assert sim.plan_path(17, 10) is not None
    average = (time.perf_counter() - started) / 20
    assert average < 0.01
