"""API 接口测试：统一响应、错误码、路径、巡检与复位。"""

import json
import time

import pytest

import app as backend
from simulation import Simulation


def wait_until(predicate, timeout=5.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


@pytest.fixture()
def client():
    backend.sim.stop()
    backend.sim.shutdown()
    backend.sim = Simulation(step_interval=0.005, dynamic=False)
    backend.app.config.update(TESTING=True)
    with backend.app.test_client() as test_client:
        yield test_client
    backend.sim.stop()
    backend.sim.shutdown()


def post_command(client, payload):
    return client.post("/api/robot/command", json=payload)


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.get_json() == {
        "code": 0,
        "message": "ok",
        "data": {"status": "ok"},
    }


def test_map_contract(client):
    body = client.get("/api/map").get_json()
    assert body["code"] == 0
    assert body["message"] == "ok"

    data = body["data"]
    assert set(data) == {
        "width",
        "height",
        "obstacles",
        "patrol_points",
        "pickup_point",
        "delivery_points",
        "robot_start",
        "dynamic_obstacles",
    }
    assert (data["width"], data["height"]) == (20, 12)
    assert len(data["obstacles"]) == 14
    assert data["patrol_points"] == [[2, 2], [17, 2], [17, 10], [2, 10]]
    assert data["pickup_point"] == [2, 1]
    assert data["delivery_points"] == [[18, 1], [18, 11], [2, 11]]
    assert data["robot_start"] == [1, 1]
    assert len(data["dynamic_obstacles"]) == 3
    assert data["dynamic_obstacles"][0] == {
        "id": "d1",
        "path": [[3, 4], [4, 4], [5, 4], [6, 4]],
        "loop": True,
        "speed": 1.5,
    }


def test_robot_contract(client):
    body = client.get("/api/robot").get_json()
    assert body["code"] == 0

    robot = body["data"]
    assert set(robot) == {
        "x",
        "y",
        "heading",
        "state",
        "battery",
        "reason",
        "patrol_progress",
        "sensor",
        "delivery",
        "obstacle_blocked",
        "obstacles_paused",
        "dynamic_obstacles",
        "patrol_stats",
    }
    assert robot["heading"] == "N"
    assert robot["state"] == "idle"
    assert robot["patrol_progress"] == {"reached": 0, "total": 4}
    assert robot["sensor"] == {"front": "boundary", "distance": 2}
    assert robot["delivery"] is None
    assert robot["obstacle_blocked"] is False
    assert robot["obstacles_paused"] is False
    assert len(robot["dynamic_obstacles"]) == 3
    assert robot["patrol_stats"] is None


def test_move_success(client):
    response = post_command(
        client, {"command": "move", "direction": "right", "steps": 2}
    )
    assert response.status_code == 200

    body = response.get_json()
    assert body["code"] == 0
    assert body["message"] == "ok"
    assert body["data"]["success"] is True
    robot = body["data"]["robot"]
    assert (robot["x"], robot["y"]) == (3, 1)
    assert robot["heading"] == "E"
    assert robot["battery"] == 98


def test_move_blocked_returns_4003(client):
    response = post_command(
        client, {"command": "move", "direction": "up", "steps": 2}
    )
    assert response.status_code == 400

    body = response.get_json()
    assert body["code"] == 4003
    assert "边界" in body["message"]
    assert body["data"]["success"] is False
    assert (body["data"]["robot"]["x"], body["data"]["robot"]["y"]) == (1, 0)
    assert body["data"]["robot"]["state"] == "blocked"


def test_move_rejects_invalid_direction(client):
    response = post_command(
        client, {"command": "move", "direction": "diagonal", "steps": 1}
    )
    assert response.status_code == 400
    assert response.get_json()["code"] == 4001


@pytest.mark.parametrize("steps", [0, 21, 1.5, True, "2"])
def test_move_rejects_invalid_steps(client, steps):
    response = post_command(
        client, {"command": "move", "direction": "right", "steps": steps}
    )
    assert response.status_code == 400
    assert response.get_json()["code"] == 4002


def test_command_rejects_unknown_or_invalid_payload(client):
    response = post_command(client, {"command": "fly"})
    assert response.status_code == 400
    assert response.get_json()["code"] == 4000

    response = client.post(
        "/api/robot/command", data="not json", content_type="text/plain"
    )
    assert response.status_code == 400
    assert response.get_json()["code"] == 4000


def test_pause_and_resume_obstacles(client):
    response = post_command(client, {"command": "pause_obstacles"})
    assert response.status_code == 200
    robot = response.get_json()["data"]["robot"]
    assert robot["obstacles_paused"] is True

    response = post_command(client, {"command": "resume_obstacles"})
    assert response.status_code == 200
    robot = response.get_json()["data"]["robot"]
    assert robot["obstacles_paused"] is False


def test_path_reachable(client):
    body = client.get("/api/robot/path?x=17&y=10").get_json()
    assert body["code"] == 0
    assert body["data"]["reachable"] is True

    path = body["data"]["path"]
    assert path[0] == [1, 1]
    assert path[-1] == [17, 10]
    for previous, current in zip(path, path[1:]):
        dx = current[0] - previous[0]
        dy = current[1] - previous[1]
        assert max(abs(dx), abs(dy)) == 1


def test_path_unreachable(client):
    body = client.get("/api/robot/path?x=7&y=2").get_json()
    assert body["code"] == 0
    assert body["data"] == {"reachable": False, "path": []}


def test_path_rejects_non_integer_arguments(client):
    for query in ("?x=1.5&y=2", "?x=abc&y=2", "?y=2", "?x=1"):
        response = client.get(f"/api/robot/path{query}")
        assert response.status_code == 400
        assert response.get_json()["code"] == 4005


def test_start_and_stop_patrol(client):
    response = post_command(client, {"command": "start_patrol"})
    assert response.status_code == 200
    body = response.get_json()
    assert body["code"] == 0
    assert body["data"]["success"] is True
    assert body["data"]["robot"]["state"] == "patrolling"

    response = post_command(client, {"command": "stop"})
    assert response.status_code == 200
    assert response.get_json()["data"]["robot"]["state"] == "idle"


def test_patrol_completes(client):
    assert post_command(client, {"command": "start_patrol"}).status_code == 200

    def finished():
        robot = client.get("/api/robot").get_json()["data"]
        return robot["state"] == "done"

    assert wait_until(finished, timeout=5.0)
    robot = client.get("/api/robot").get_json()["data"]
    assert robot["patrol_progress"] == {"reached": 4, "total": 4}
    assert (robot["x"], robot["y"]) == (2, 10)


def test_patrol_unreachable_returns_4004(client, tmp_path):
    config = {
        "width": 6,
        "height": 4,
        "obstacles": [[2, 1], [2, 3], [1, 2], [3, 2]],
        "patrol_points": [[1, 1], [2, 2]],
        "robot_start": [0, 0],
    }
    map_path = tmp_path / "map.json"
    map_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    backend.sim.stop()
    backend.sim.shutdown()
    backend.sim = Simulation(map_path, step_interval=0.005, dynamic=False)

    response = post_command(client, {"command": "start_patrol"})
    assert response.status_code == 400

    body = response.get_json()
    assert body["code"] == 4004
    assert "巡检点 2" in body["message"]
    assert body["data"]["success"] is False
    assert body["data"]["robot"]["state"] == "blocked"


def test_create_order_starts_delivery(client):
    response = post_command(client, {"command": "create_order", "delivery_index": 1})
    assert response.status_code == 200

    body = response.get_json()
    assert body["code"] == 0
    assert body["data"]["success"] is True
    robot = body["data"]["robot"]
    assert robot["state"] == "delivering"
    assert robot["delivery"] == {
        "order_id": "D0001",
        "pickup_point": [2, 1],
        "delivery_point": [18, 1],
        "status": "pending",
        "progress": {"current": 0, "total": 17},
    }

    def delivered():
        return client.get("/api/robot").get_json()["data"]["state"] == "delivered"

    assert wait_until(delivered, timeout=5.0)
    robot = client.get("/api/robot").get_json()["data"]
    assert (robot["x"], robot["y"]) == (18, 1)
    assert robot["delivery"]["status"] == "delivered"
    assert robot["delivery"]["progress"] == {"current": 17, "total": 17}


def test_create_order_rejects_invalid_delivery_index(client):
    for index in (0, 4, 1.5, True, "1", None):
        response = post_command(
            client, {"command": "create_order", "delivery_index": index}
        )
        assert response.status_code == 400
        assert response.get_json()["code"] == 4006

    response = post_command(client, {"command": "create_order"})
    assert response.status_code == 400
    assert response.get_json()["code"] == 4006


def test_create_order_unreachable_returns_4007(client, tmp_path):
    config = {
        "width": 6,
        "height": 4,
        "obstacles": [[4, 3], [5, 2]],
        "patrol_points": [[1, 1]],
        "pickup_point": [1, 0],
        "delivery_points": [[5, 3], [2, 2], [3, 3]],
        "robot_start": [0, 0],
    }
    map_path = tmp_path / "map.json"
    map_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    backend.sim.stop()
    backend.sim.shutdown()
    backend.sim = Simulation(map_path, step_interval=0.005, dynamic=False)

    response = post_command(client, {"command": "create_order", "delivery_index": 1})
    assert response.status_code == 400

    body = response.get_json()
    assert body["code"] == 4007
    assert "收货点 1" in body["message"]
    assert "不可达" in body["message"]
    assert body["data"]["success"] is False
    robot = body["data"]["robot"]
    assert robot["state"] == "blocked"
    assert robot["delivery"]["status"] == "pending"
    assert robot["delivery"]["progress"] == {"current": 0, "total": 0}


def test_deliver_custom_point(client):
    response = post_command(client, {"command": "deliver", "x": 18, "y": 11})
    assert response.status_code == 200

    body = response.get_json()
    assert body["code"] == 0
    assert body["data"]["success"] is True
    robot = body["data"]["robot"]
    assert robot["state"] == "delivering"
    assert robot["delivery"]["delivery_point"] == [18, 11]
    assert robot["delivery"]["progress"] == {"current": 0, "total": 19}

    def delivered():
        return client.get("/api/robot").get_json()["data"]["state"] == "delivered"

    assert wait_until(delivered, timeout=5.0)
    robot = client.get("/api/robot").get_json()["data"]
    assert (robot["x"], robot["y"]) == (18, 11)
    assert robot["delivery"]["status"] == "delivered"


@pytest.mark.parametrize(
    ("x", "y"),
    [(20, 1), (-1, 1), (1, 12), (1, -1)],
)
def test_deliver_rejects_out_of_bounds(client, x, y):
    response = post_command(client, {"command": "deliver", "x": x, "y": y})
    assert response.status_code == 400

    body = response.get_json()
    assert body["code"] == 4008
    assert "越界" in body["message"]
    assert body["data"]["success"] is False
    assert body["data"]["robot"]["delivery"] is None


def test_deliver_rejects_obstacle(client):
    response = post_command(client, {"command": "deliver", "x": 7, "y": 2})
    assert response.status_code == 400

    body = response.get_json()
    assert body["code"] == 4009
    assert "障碍" in body["message"]
    assert body["data"]["robot"]["delivery"] is None


@pytest.mark.parametrize(
    ("x", "y"),
    [(1.5, 2), (2, "3"), (True, 2), (None, 2)],
)
def test_deliver_rejects_non_integer_coordinate(client, x, y):
    response = post_command(client, {"command": "deliver", "x": x, "y": y})
    assert response.status_code == 400

    body = response.get_json()
    assert body["code"] == 4005
    assert "整数" in body["message"]
    assert body["data"]["robot"]["delivery"] is None


def test_deliver_rejects_low_battery(client):
    with backend.sim.lock:
        backend.sim.battery = 10

    response = post_command(client, {"command": "deliver", "x": 18, "y": 11})
    assert response.status_code == 400

    body = response.get_json()
    assert body["code"] == 4010
    assert "电量不足" in body["message"]
    assert body["data"]["robot"]["delivery"] is None


def test_deliver_replaces_previous_target(client):
    first = post_command(client, {"command": "deliver", "x": 18, "y": 1})
    assert first.status_code == 200
    assert first.get_json()["data"]["robot"]["delivery"]["order_id"] == "D0001"

    second = post_command(client, {"command": "deliver", "x": 2, "y": 11})
    assert second.status_code == 200
    robot = second.get_json()["data"]["robot"]
    assert robot["delivery"]["order_id"] == "D0002"
    assert robot["delivery"]["delivery_point"] == [2, 11]

    def delivered():
        return client.get("/api/robot").get_json()["data"]["state"] == "delivered"

    assert wait_until(delivered, timeout=5.0)
    robot = client.get("/api/robot").get_json()["data"]
    assert robot["delivery"]["order_id"] == "D0002"
    assert (robot["x"], robot["y"]) == (2, 11)


def test_move_rejected_while_delivering(client):
    assert post_command(
        client, {"command": "create_order", "delivery_index": 3}
    ).status_code == 200

    response = post_command(
        client, {"command": "move", "direction": "right", "steps": 1}
    )
    assert response.status_code == 400
    body = response.get_json()
    assert body["code"] == 4003
    assert "快递配送进行中" in body["message"]


def test_stop_delivery_restores_manual_control(client):
    assert post_command(
        client, {"command": "create_order", "delivery_index": 3}
    ).status_code == 200

    response = post_command(client, {"command": "stop"})
    assert response.status_code == 200
    assert response.get_json()["data"]["robot"]["state"] == "idle"

    response = post_command(
        client, {"command": "move", "direction": "right", "steps": 1}
    )
    assert response.status_code == 200


def test_reset_clears_delivery(client):
    assert post_command(
        client, {"command": "create_order", "delivery_index": 3}
    ).status_code == 200

    response = post_command(client, {"command": "reset"})
    assert response.status_code == 200
    robot = response.get_json()["data"]["robot"]
    assert robot["delivery"] is None
    assert robot["state"] == "idle"


def test_reset(client):
    assert post_command(
        client, {"command": "move", "direction": "right", "steps": 3}
    ).status_code == 200

    response = post_command(client, {"command": "reset"})
    assert response.status_code == 200

    robot = response.get_json()["data"]["robot"]
    assert (robot["x"], robot["y"]) == (1, 1)
    assert robot["battery"] == 100
    assert robot["state"] == "idle"
    assert robot["patrol_progress"] == {"reached": 0, "total": 4}


def test_frontend_files_are_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert b"<canvas" in page.data

    script = client.get("/app.js")
    assert script.status_code == 200
    assert b"drawObstacles" in script.data
