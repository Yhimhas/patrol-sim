from flask import Flask, request, jsonify, send_from_directory
import os

app = Flask(__name__)

# frontend 在 backend 的上一级
FRONTEND_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")

robot = {
    "x": 1,
    "y": 1,
    "dir": "N",
    "battery": 100,
    "status": "idle"
}

MAP_W = 20
MAP_H = 12
grid = []
for y in range(MAP_H):
    row = [0]*MAP_W
    if y == 3:
        row[5] = 1
        row[6] = 1
    if y == 7:
        row[10] = 1
        row[11] = 1
    grid.append(row)

# 方向映射：dx, dy, 机器人朝向
DIRECTIONS = {
    "up": (0, -1, "N"),
    "down": (0, 1, "S"),
    "left": (-1, 0, "W"),
    "right": (1, 0, "E"),
    "N": (0, -1, "N"),
    "S": (0, 1, "S"),
    "W": (-1, 0, "W"),
    "E": (1, 0, "E"),
}


@app.route('/api/map')
def get_map():
    return jsonify({
        "code": 0,
        "msg": "success",
        "data": {
            "width": MAP_W,
            "height": MAP_H,
            "grid": grid
        }
    })

@app.route('/api/robot')
def get_robot():
    return jsonify({
        "code": 0,
        "msg": "success",
        "data": robot
    })

@app.route('/api/robot/command', methods=["POST"])
def control():
    data = request.get_json(silent=True)
    print(f"收到请求数据: {data}", flush=True)

    if not isinstance(data, dict):
        return jsonify({
            "code": -1,
            "msg": "请求体格式不正确",
            "data": robot
        })

    command = data.get("command")
    direction = data.get("direction")

    # 兼容旧版 { "cmd": "N" } 的写法
    if command is None and data.get("cmd") in DIRECTIONS:
        command = "move"
        direction = data.get("cmd")
    elif direction is None and data.get("cmd") in DIRECTIONS:
        direction = data.get("cmd")

    if command != "move":
        return jsonify({
            "code": -1,
            "msg": "未知指令",
            "data": robot
        })

    if direction not in DIRECTIONS:
        return jsonify({
            "code": -1,
            "msg": "移动方向无效",
            "data": robot
        })

    steps = data.get("steps", 1)
    if type(steps) is not int or steps < 1 or steps > 20:
        return jsonify({
            "code": -1,
            "msg": "步数必须是 1-20 的整数",
            "data": robot
        })

    dx, dy, new_dir = DIRECTIONS[direction]
    moved = 0

    for _ in range(steps):
        nx = robot["x"] + dx
        ny = robot["y"] + dy

        # 边界碰撞：不越界，返回失败
        if not (0 <= nx < MAP_W and 0 <= ny < MAP_H):
            if moved > 0:
                robot["dir"] = new_dir
            return jsonify({
                "code": -1,
                "msg": "已到达地图边界，无法继续移动",
                "data": robot
            })

        # 障碍物碰撞：grid 为 1 的格子不能进入
        if grid[ny][nx] == 1:
            if moved > 0:
                robot["dir"] = new_dir
            return jsonify({
                "code": -1,
                "msg": "前方有障碍物，无法继续移动",
                "data": robot
            })

        robot["x"] = nx
        robot["y"] = ny
        moved += 1

    # 移动成功后更新朝向
    robot["dir"] = new_dir
    return jsonify({
        "code": 0,
        "msg": "success",
        "data": robot
    })

@app.route('/api/robot/path')
def get_path():
    return jsonify({
        "code": 0,
        "msg": "success",
        "data": {
            "path": []
        }
    })

# ========== 重点修改这里！直接匹配 app.js / style.css ==========
@app.route('/')
def index():
    return send_from_directory(FRONTEND_FOLDER, "index.html")

@app.route('/<filename>')
def frontend_file(filename):
    return send_from_directory(FRONTEND_FOLDER, filename)

if __name__ == '__main__':
    app.run(host="0.0.0.0", port=8000, debug=True)
