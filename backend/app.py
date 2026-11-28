from flask import Flask, request, jsonify, send_from_directory
import os

app = Flask(__name__)

# 前端文件夹路径
FRONTEND_FOLDER = os.path.join("..", "frontend")

# 机器人初始状态
robot = {
    "x": 1,
    "y": 1,
    "dir": "up",   # up down left right
    "battery": 100,
    "status": "idle"
}

# 20列 × 12行 网格，0=空地，1=障碍物
MAP_W = 20
MAP_H = 12
grid = []
for y in range(MAP_H):
    row = [0] * MAP_W
    # 随便放几个障碍物，你后面可以改
    if y == 3:
        row[5] = 1
        row[6] = 1
    if y == 7:
        row[10] = 1
        row[11] = 1
    grid.append(row)


# 主页：返回前端html
@app.route('/')
def index():
    return send_from_directory(FRONTEND_FOLDER, "index.html")

# 地图接口
@app.route('/api/map')
def get_map():
    return jsonify({
        "width": MAP_W,
        "height": MAP_H,
        "grid": grid
    })

# 机器人状态接口
@app.route('/api/robot')
def get_robot():
    return jsonify(robot)

# 手动控制接口
@app.route('/api/control', methods=["POST"])
def control():
    data = request.get_json()
    cmd = data.get("cmd")
    dx, dy = 0, 0
    if cmd == "up":
        dy = -1
        robot["dir"] = "up"
    elif cmd == "down":
        dy = 1
        robot["dir"] = "down"
    elif cmd == "left":
        dx = -1
        robot["dir"] = "left"
    elif cmd == "right":
        dx = 1
        robot["dir"] = "right"

    nx = robot["x"] + dx
    ny = robot["y"] + dy
    # 边界判断 + 障碍物判断
    if 0 <= nx < MAP_W and 0 <= ny < MAP_H and grid[ny][nx] == 0:
        robot["x"] = nx
        robot["y"] = ny
        robot["battery"] = max(0, robot["battery"] - 1)

    return jsonify(robot)


if __name__ == '__main__':
    app.run(host="0.0.0.0", port=8000, debug=True)
