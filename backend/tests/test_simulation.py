"""仿真核心单元测试：移动、A*、传感器、巡检、配送与复位。"""

import json
import time

import pytest

from simulation import DeliveryError, Simulation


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


@pytest.fixture()
def sim():
    instance = Simulation(step_interval=0.001)
    yield instance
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
    assert len(path) >= 25

    for x, y in path:
        assert (x, y) not in sim.obstacles

    for previous, current in zip(path, path[1:]):
        assert abs(previous[0] - current[0]) + abs(previous[1] - current[1]) == 1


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
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001)

    success, message = sim.start_patrol()
    assert success is False
    assert "巡检点 2" in message
    assert "不可达" in message

    robot = sim.snapshot()
    assert robot["state"] == "blocked"
    assert robot["reason"] == message
    assert robot["patrol_progress"]["reached"] == 0


def test_stop_patrol_allows_manual_control():
    sim = Simulation(step_interval=0.05)
    assert sim.start_patrol()[0] is True
    assert sim.snapshot()["state"] == "patrolling"

    sim.stop()
    assert sim.snapshot()["state"] == "idle"

    assert sim.move("right", 1)[0] is True
    assert sim.snapshot()["state"] == "idle"


def test_move_is_rejected_while_patrolling():
    sim = Simulation(step_interval=0.05)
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
    sim = Simulation(step_interval=0.02)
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
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001)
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
    sim = Simulation(write_map(tmp_path, config), step_interval=0.001)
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
    sim = Simulation(step_interval=0.05)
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
    sim = Simulation(step_interval=0.02)
    try:
        success, message = sim.start_delivery(18, 11)
        assert success is True
        assert message == "ok"

        robot = sim.snapshot()
        assert robot["state"] == "delivering"
        assert robot["delivery"]["delivery_point"] == [18, 11]
        assert robot["delivery"]["progress"] == {"current": 0, "total": 27}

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
    sim = Simulation(step_interval=0.001)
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
    sim = Simulation(step_interval=0.05)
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
