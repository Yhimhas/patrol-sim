"""Flask 入口：只负责路由注册、参数校验和统一响应封装。"""

from __future__ import annotations

import os
import re
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from simulation import DIRECTION_VECTORS, DeliveryError, Simulation

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_FOLDER = BASE_DIR.parent / "frontend"

app = Flask(__name__)
sim = Simulation()

INT_PATTERN = re.compile(r"^[+-]?\d+$")

COMMAND_MOVE = "move"
COMMAND_START_PATROL = "start_patrol"
COMMAND_DELIVER = "deliver"
COMMAND_CREATE_ORDER = "create_order"
COMMAND_STOP = "stop"
COMMAND_RESET = "reset"
COMMAND_PAUSE_OBSTACLES = "pause_obstacles"
COMMAND_RESUME_OBSTACLES = "resume_obstacles"
SUPPORTED_COMMANDS = {
    COMMAND_MOVE,
    COMMAND_START_PATROL,
    COMMAND_DELIVER,
    COMMAND_CREATE_ORDER,
    COMMAND_STOP,
    COMMAND_RESET,
    COMMAND_PAUSE_OBSTACLES,
    COMMAND_RESUME_OBSTACLES,
}


def ok(data):
    """成功响应：HTTP 200，code 0。"""
    return jsonify({"code": 0, "message": "ok", "data": data})


def fail(code, message, data=None):
    """业务失败响应：HTTP 400，code 为 4xxx。"""
    return jsonify({"code": code, "message": message, "data": data}), 400


def error_payload(extra=None):
    """失败时尽量带上最新机器人状态，方便前端立即同步面板。"""
    data = {"robot": sim.snapshot()}
    if extra:
        data.update(extra)
    return data


def parse_int(value):
    """把查询参数转成整数；非整数返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not INT_PATTERN.fullmatch(text):
        return None
    return int(text)


@app.get("/api/health")
def health():
    return ok({"status": "ok"})


@app.get("/api/map")
def get_map():
    return ok(sim.map_payload())


@app.get("/api/robot")
def get_robot():
    return ok(sim.snapshot())


@app.get("/api/robot/path")
def get_path():
    target_x = parse_int(request.args.get("x"))
    target_y = parse_int(request.args.get("y"))
    if target_x is None or target_y is None:
        return fail(4005, "x、y 必须是整数", error_payload())

    path = sim.plan_path(target_x, target_y)
    if path is None:
        return ok({"reachable": False, "path": []})
    return ok({"reachable": True, "path": path})


@app.post("/api/robot/command")
def robot_command():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return fail(4000, "请求体必须是 JSON 对象", error_payload())

    command = payload.get("command")
    if command not in SUPPORTED_COMMANDS:
        return fail(4000, "不支持的指令", error_payload())

    if command == COMMAND_MOVE:
        direction = payload.get("direction")
        if direction not in DIRECTION_VECTORS:
            return fail(4001, "移动方向无效，可选值为 up、down、left、right", error_payload())

        steps = payload.get("steps", 1)
        if type(steps) is not int or not 1 <= steps <= 20:
            return fail(4002, "步数必须是 1-20 的整数", error_payload())

        success, message = sim.move(direction, steps)
        if not success:
            return fail(4003, message, error_payload({"success": False}))
        return ok({"success": True, "robot": sim.snapshot()})

    if command == COMMAND_START_PATROL:
        success, message = sim.start_patrol()
        if not success:
            return fail(4004, message, error_payload({"success": False}))
        return ok({"success": True, "robot": sim.snapshot()})

    if command == COMMAND_DELIVER:
        x = payload.get("x")
        y = payload.get("y")
        try:
            success, message = sim.start_delivery(x, y)
        except DeliveryError as error:
            return fail(error.code, error.message, error_payload({"success": False}))
        if not success:
            return fail(4007, message, error_payload({"success": False}))
        return ok({"success": True, "robot": sim.snapshot()})

    if command == COMMAND_CREATE_ORDER:
        if not sim.delivery_points:
            return fail(4006, "当前地图没有可用的收货点", error_payload())
        delivery_index = payload.get("delivery_index")
        if (
            type(delivery_index) is not int
            or not 1 <= delivery_index <= len(sim.delivery_points)
        ):
            return fail(
                4006,
                f"收货点编号必须是 1-{len(sim.delivery_points)} 的整数",
                error_payload(),
            )
        try:
            success, message = sim.start_delivery_by_index(delivery_index)
        except DeliveryError as error:
            return fail(error.code, error.message, error_payload({"success": False}))
        if not success:
            return fail(4007, message, error_payload({"success": False}))
        return ok({"success": True, "robot": sim.snapshot()})

    if command == COMMAND_STOP:
        return ok({"success": True, "robot": sim.stop()})

    if command == COMMAND_PAUSE_OBSTACLES:
        return ok({"success": True, "robot": sim.pause_obstacles()})

    if command == COMMAND_RESUME_OBSTACLES:
        return ok({"success": True, "robot": sim.resume_obstacles()})

    # COMMAND_RESET
    return ok({"success": True, "robot": sim.reset()})


@app.get("/")
def index():
    return send_from_directory(FRONTEND_FOLDER, "index.html")


@app.get("/<path:filename>")
def frontend_file(filename):
    return send_from_directory(FRONTEND_FOLDER, filename)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host="0.0.0.0", port=port, debug=debug)
