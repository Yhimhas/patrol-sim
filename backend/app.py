from flask import Flask, request, jsonify, send_from_directory
import subprocess
import os

app = Flask(__name__)

# 机器人全局状态
robot = {
    "x": 50,
    "y": 50,
    "step": 20   # 每次移动像素步长
}

# 前端网页放在上层 frontend 文件夹
FRONTEND_FOLDER = os.path.join(os.path.dirname(__file__), "../frontend")

# 返回网页首页
@app.route('/')
def index():
    return send_from_directory(FRONTEND_FOLDER, "index.html")

# 手动控制接口，网页点上下左右会访问这个
@app.route("/api/move", methods=["POST"])
def api_move():
    data = request.get_json()
    cmd = data["cmd"]
    step = robot["step"]
    if cmd == "up":
        robot["y"] -= step
    elif cmd == "down":
        robot["y"] += step
    elif cmd == "left":
        robot["x"] -= step
    elif cmd == "right":
        robot["x"] += step

    # 简单边界限制，不让跑出画布 500*400
    robot["x"] = max(0, min(robot["x"], 480))
    robot["y"] = max(0, min(robot["y"], 380))

    return jsonify({
        "x": robot["x"],
        "y": robot["y"]
    })

# 自动巡检接口：调用你的C语言Agent程序 c_agent.exe
@app.route("/api/agent_step", methods=["POST"])
def api_agent_step():
    data = request.get_json()
    robot["x"] = data["x"]
    robot["y"] = data["y"]

    exe_path = os.path.join(os.path.dirname(__file__), "../.agents/c_agent.exe")
    # 调用C程序，传入当前x y
    ret = subprocess.run(
        [exe_path, str(robot["x"]), str(robot["y"])],
        capture_output=True,
        text=True
    )
    out = ret.stdout.strip()
    nx, ny = out.split()
    robot["x"] = int(nx)
    robot["y"] = int(ny)
    return jsonify({"x": robot["x"], "y": robot["y"]})

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=True)
