'use strict';

/** 单格像素尺寸 */
const CELL = 32;
/** 状态轮询间隔（毫秒） */
const POLL_INTERVAL = 400;
/** 提示条自动清空时间（毫秒） */
const TOAST_DURATION = 4000;
/** 单次请求超时时间（毫秒） */
const REQUEST_TIMEOUT = 8000;
/** 地图尚未加载时的占位尺寸 */
const DEFAULT_MAP_SIZE = { width: 20, height: 12 };
/** 已选收货点图钉颜色，与橙色巡检点、蓝色机器人区分 */
const DELIVERY_PIN_COLOR = '#10b981';
/** 动态障碍颜色，与深色静态障碍、橙色巡检点区分 */
const DYNAMIC_OBSTACLE_COLOR = '#f97316';
const DYNAMIC_OBSTACLE_STROKE = '#9a3412';
/** 收货点坐标只接受十进制整数 */
const INTEGER_PATTERN = /^[+-]?\d+$/;

/** 所有接口均使用相对路径，避免写死域名和端口 */
const API = {
    map: '/api/map',
    robot: '/api/robot',
    command: '/api/robot/command',
    path: (x, y) => `/api/robot/path?x=${encodeURIComponent(x)}&y=${encodeURIComponent(y)}`,
};

const HEADING_LABELS = {
    N: '北',
    E: '东',
    S: '南',
    W: '西',
};

const STATE_LABELS = {
    idle: '待命',
    moving: '移动中',
    patrolling: '巡检中',
    delivering: '配送中',
    delivered: '配送完成',
    blocked: '受阻',
    done: '巡检完成',
};

const STATE_COLORS = {
    idle: '#2563eb',
    moving: '#059669',
    patrolling: '#7c3aed',
    delivering: '#0891b2',
    delivered: '#059669',
    blocked: '#dc2626',
    done: '#059669',
};

const SENSOR_FRONT_LABELS = {
    clear: '畅通',
    obstacle: '障碍物',
    boundary: '边界',
};

const DELIVERY_STATUS_LABELS = {
    pending: '待配送',
    picked: '已取件',
    delivered: '已签收',
};

const HEADING_VECTORS = {
    N: [0, -1],
    E: [1, 0],
    S: [0, 1],
    W: [-1, 0],
};

const DIRECTION_LABELS = {
    up: '上',
    down: '下',
    left: '左',
    right: '右',
};

const CONNECTION_LABELS = {
    loading: '正在连接',
    online: '已连接',
    offline: '连接异常',
};

const elements = {
    canvas: document.getElementById('map'),
    mapMeta: document.getElementById('map-meta'),
    mapOverlay: document.getElementById('map-overlay'),
    mapOverlayText: document.getElementById('map-overlay-text'),
    retryButton: document.getElementById('retry-button'),
    pathStatus: document.getElementById('path-status'),
    clearPathButton: document.getElementById('clear-path-button'),
    connection: document.getElementById('connection'),
    connectionText: document.getElementById('connection-text'),
    robotState: document.getElementById('robot-state'),
    robotPosition: document.getElementById('robot-position'),
    robotHeading: document.getElementById('robot-heading'),
    robotBattery: document.getElementById('robot-battery'),
    batteryTrack: document.getElementById('battery-track'),
    batteryFill: document.getElementById('battery-fill'),
    patrolProgress: document.getElementById('patrol-progress'),
    patrolTrack: document.getElementById('patrol-track'),
    patrolFill: document.getElementById('patrol-fill'),
    robotReason: document.getElementById('robot-reason'),
    obstacleBlocked: document.getElementById('obstacle-blocked'),
    obstaclesStatus: document.getElementById('obstacles-status'),
    toggleObstaclesButton: document.getElementById('toggle-obstacles-button'),
    patrolStats: document.getElementById('patrol-stats'),
    patrolOrderMode: document.getElementById('patrol-order-mode'),
    patrolOrder: document.getElementById('patrol-order'),
    patrolSteps: document.getElementById('patrol-steps'),
    patrolCompare: document.getElementById('patrol-compare'),
    patrolTiming: document.getElementById('patrol-timing'),
    patrolReplans: document.getElementById('patrol-replans'),
    sensorFront: document.getElementById('sensor-front'),
    sensorDistance: document.getElementById('sensor-distance'),
    deliveryPointSelect: document.getElementById('delivery-point'),
    deliveryXInput: document.getElementById('delivery-x'),
    deliveryYInput: document.getElementById('delivery-y'),
    deliveryPickButton: document.getElementById('delivery-pick-button'),
    deliveryTargetError: document.getElementById('delivery-target-error'),
    createOrderButton: document.getElementById('create-order-button'),
    deliveryStatus: document.getElementById('delivery-status'),
    deliveryOrderId: document.getElementById('delivery-order-id'),
    deliveryPickup: document.getElementById('delivery-pickup'),
    deliveryTarget: document.getElementById('delivery-target'),
    deliveryProgress: document.getElementById('delivery-progress'),
    deliveryTrack: document.getElementById('delivery-track'),
    deliveryFill: document.getElementById('delivery-fill'),
    stepsInput: document.getElementById('steps'),
    directionButtons: Array.from(document.querySelectorAll('[data-direction]')),
    controlButtons: Array.from(document.querySelectorAll('[data-control-button]')),
    startPatrolButton: document.getElementById('start-patrol-button'),
    stopPatrolButton: document.getElementById('stop-patrol-button'),
    resetRobotButton: document.getElementById('reset-robot-button'),
    toast: document.getElementById('toast'),
};

const state = {
    map: null,
    robot: null,
    path: [],
    pathRequestId: 0,
    commandVersion: 0,
    pollTimer: null,
    pollInFlight: false,
    controlsDisabled: false,
    connection: 'loading',
    toastTimer: null,
    deliveryTarget: null,
    deliveryPickMode: false,
};

/** 统一的接口异常类型，便于在页面中区分业务错误和网络错误 */
class ApiError extends Error {
    constructor(message, code = 0, data = null) {
        super(message);
        this.name = 'ApiError';
        this.code = code;
        this.data = data;
    }
}

function isPlainObject(value) {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isValidPoint(point) {
    return Array.isArray(point)
        && point.length >= 2
        && Number.isFinite(Number(point[0]))
        && Number.isFinite(Number(point[1]));
}

function formatNumber(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) {
        return '--';
    }
    return Number.isInteger(number) ? String(number) : String(Number(number.toFixed(1)));
}

function normalizeMap(rawMap) {
    if (!isPlainObject(rawMap)) {
        throw new Error('地图数据格式不正确');
    }

    const width = Number(rawMap.width);
    const height = Number(rawMap.height);
    if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1) {
        throw new Error('地图尺寸无效');
    }

    const rawObstacles = Array.isArray(rawMap.obstacles)
        ? rawMap.obstacles.filter(isValidPoint).map((point) => [Math.trunc(Number(point[0])), Math.trunc(Number(point[1]))])
        : [];
    const patrolPoints = Array.isArray(rawMap.patrol_points)
        ? rawMap.patrol_points.filter(isValidPoint).map((point) => [Math.trunc(Number(point[0])), Math.trunc(Number(point[1]))])
        : [];
    const pickupPoint = isValidPoint(rawMap.pickup_point)
        ? [Math.trunc(Number(rawMap.pickup_point[0])), Math.trunc(Number(rawMap.pickup_point[1]))]
        : null;
    const deliveryPoints = Array.isArray(rawMap.delivery_points)
        ? rawMap.delivery_points.filter(isValidPoint).map((point) => [Math.trunc(Number(point[0])), Math.trunc(Number(point[1]))])
        : [];
    const dynamicObstacles = Array.isArray(rawMap.dynamic_obstacles)
        ? rawMap.dynamic_obstacles
            .filter((obstacle) => isPlainObject(obstacle))
            .map((obstacle, index) => ({
                id: typeof obstacle.id === 'string' && obstacle.id ? obstacle.id : `d${index + 1}`,
                path: Array.isArray(obstacle.path)
                    ? obstacle.path.filter(isValidPoint).map((point) => [Math.trunc(Number(point[0])), Math.trunc(Number(point[1]))])
                    : [],
                loop: obstacle.loop !== false,
                speed: Number.isFinite(Number(obstacle.speed)) ? Number(obstacle.speed) : 1,
            }))
            .filter((obstacle) => obstacle.path.length > 0)
        : [];

    // 后端优先返回 grid：1 表示障碍物，0 表示空地；没有 grid 时兼容旧的 obstacles 列表
    const rawGrid = Array.isArray(rawMap.grid) ? rawMap.grid : null;
    const grid = [];
    for (let y = 0; y < height; y += 1) {
        const sourceRow = rawGrid && Array.isArray(rawGrid[y]) ? rawGrid[y] : [];
        const row = [];
        for (let x = 0; x < width; x += 1) {
            row.push(Number(sourceRow[x]) === 1 ? 1 : 0);
        }
        grid.push(row);
    }

    if (!rawGrid) {
        rawObstacles.forEach(([x, y]) => {
            if (x >= 0 && x < width && y >= 0 && y < height) {
                grid[y][x] = 1;
            }
        });
    }

    const obstacles = [];
    grid.forEach((row, y) => {
        row.forEach((cell, x) => {
            if (cell === 1) {
                obstacles.push([x, y]);
            }
        });
    });

    return {
        width,
        height,
        grid,
        obstacles,
        patrolPoints,
        pickupPoint,
        deliveryPoints,
        dynamicObstacles,
    };
}

function getErrorMessage(error) {
    if (error instanceof ApiError && error.message) {
        return error.message;
    }
    if (error instanceof Error && error.message) {
        return error.message;
    }
    return '操作失败，请稍后重试';
}

/**
 * 统一请求封装：自动添加 JSON 头、处理超时、解析统一响应体。
 * 业务失败和网络异常都会抛出 ApiError，由调用方统一展示。
 */
async function apiRequest(path, options = {}) {
    const method = options.method || 'GET';
    const headers = { Accept: 'application/json' };
    const requestOptions = { method, headers };

    if (options.body !== undefined) {
        headers['Content-Type'] = 'application/json';
        requestOptions.body = JSON.stringify(options.body);
    }

    const controller = new AbortController();
    requestOptions.signal = controller.signal;
    const timeoutId = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT);

    let response;
    try {
        response = await fetch(path, requestOptions);
    } catch (error) {
        if (error && error.name === 'AbortError') {
            throw new ApiError('请求超时，请检查后端服务', 0, null);
        }
        throw new ApiError('后端连接失败，请确认后端服务已启动', 0, null);
    } finally {
        window.clearTimeout(timeoutId);
    }

    let payload;
    try {
        payload = await response.json();
    } catch (error) {
        throw new ApiError(`后端连接失败：返回数据格式异常（HTTP ${response.status}）`, 0, null);
    }

    if (!response.ok || !payload || payload.code !== 0) {
        const rawMessage = payload && (
            typeof payload.message === 'string'
                ? payload.message
                : typeof payload.msg === 'string'
                    ? payload.msg
                    : ''
        );
        const message = rawMessage && rawMessage.trim()
            ? rawMessage
            : `请求失败（HTTP ${response.status}）`;
        const code = payload && typeof payload.code === 'number' ? payload.code : response.status;
        throw new ApiError(message, code, payload ? payload.data : null);
    }

    return payload;
}

function showToast(message, type = 'info') {
    const text = typeof message === 'string' && message.trim() ? message : '操作完成';
    const tone = type === 'success' || type === 'error' || type === 'info' ? type : 'info';

    elements.toast.textContent = text;
    elements.toast.classList.remove('success', 'error', 'info');
    elements.toast.classList.add(tone, 'show');

    window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => {
        elements.toast.classList.remove('show');
    }, TOAST_DURATION);
}

function setConnectionStatus(status) {
    const previous = state.connection;
    state.connection = status;
    elements.connection.dataset.status = status;
    elements.connectionText.textContent = CONNECTION_LABELS[status] || '未知状态';

    if (status === 'online' && previous === 'offline') {
        showToast('后端连接已恢复', 'success');
    }
}

function showMapOverlay(message, showRetry) {
    elements.mapOverlay.hidden = false;
    elements.mapOverlayText.textContent = message;
    elements.retryButton.hidden = !showRetry;
}

function hideMapOverlay() {
    elements.mapOverlay.hidden = true;
}

function setControlsDisabled(disabled) {
    state.controlsDisabled = disabled;
    elements.controlButtons.forEach((button) => {
        button.disabled = disabled;
    });
    elements.stepsInput.disabled = disabled;
    elements.clearPathButton.disabled = disabled;
}

function initializeCanvas(map) {
    elements.canvas.width = map.width * CELL;
    elements.canvas.height = map.height * CELL;
    elements.canvas.setAttribute('aria-label', `二维厂区地图，${map.width} 列 ${map.height} 行`);
    elements.mapMeta.textContent = `${map.width} × ${map.height} 网格 · 单格 ${CELL}px`;
}

function drawBackgroundAndGrid(context, pixelWidth, pixelHeight, columns, rows) {
    context.clearRect(0, 0, pixelWidth, pixelHeight);
    context.fillStyle = '#f8fafc';
    context.fillRect(0, 0, pixelWidth, pixelHeight);

    // 极浅的交替底色，让网格层次更清楚
    for (let row = 0; row < rows; row += 1) {
        for (let column = 0; column < columns; column += 1) {
            if ((row + column) % 2 === 0) {
                context.fillStyle = '#f3f7fb';
                context.fillRect(column * CELL, row * CELL, CELL, CELL);
            }
        }
    }

    context.strokeStyle = '#dbe4ef';
    context.lineWidth = 1;
    context.beginPath();
    for (let column = 0; column <= columns; column += 1) {
        const pixelX = column * CELL + 0.5;
        context.moveTo(pixelX, 0);
        context.lineTo(pixelX, pixelHeight);
    }
    for (let row = 0; row <= rows; row += 1) {
        const pixelY = row * CELL + 0.5;
        context.moveTo(0, pixelY);
        context.lineTo(pixelWidth, pixelY);
    }
    context.stroke();

    context.strokeStyle = '#cbd5e1';
    context.lineWidth = 1;
    context.strokeRect(0.5, 0.5, pixelWidth - 1, pixelHeight - 1);
}

function drawObstacles(context, grid) {
    if (!Array.isArray(grid)) {
        return;
    }

    context.fillStyle = '#334155';
    context.strokeStyle = '#1e293b';
    context.lineWidth = 1;

    grid.forEach((row, y) => {
        if (!Array.isArray(row)) {
            return;
        }
        row.forEach((cell, x) => {
            if (Number(cell) !== 1) {
                return;
            }
            const pixelX = x * CELL + 3;
            const pixelY = y * CELL + 3;
            const size = CELL - 6;
            context.fillRect(pixelX, pixelY, size, size);
            context.strokeRect(pixelX + 0.5, pixelY + 0.5, size - 1, size - 1);
        });
    });
}

function getDynamicObstacles() {
    const live = state.robot && Array.isArray(state.robot.dynamic_obstacles)
        ? state.robot.dynamic_obstacles
        : [];
    if (live.length > 0) {
        return live;
    }

    // 机器人状态尚未返回时，用地图配置里的路径起点占位
    const configured = state.map && Array.isArray(state.map.dynamicObstacles)
        ? state.map.dynamicObstacles
        : [];
    return configured.map((obstacle) => {
        const [x, y] = obstacle.path[0];
        return { id: obstacle.id, x, y, heading: 'E', paused: false };
    });
}

function drawDynamicObstacles(context, obstacles) {
    if (!Array.isArray(obstacles) || obstacles.length === 0) {
        return;
    }

    obstacles.forEach((obstacle) => {
        const gridX = Number(obstacle.x);
        const gridY = Number(obstacle.y);
        if (!Number.isFinite(gridX) || !Number.isFinite(gridY)) {
            return;
        }

        const pixelX = gridX * CELL + 4;
        const pixelY = gridY * CELL + 4;
        const size = CELL - 8;
        const centerX = gridX * CELL + CELL / 2;
        const centerY = gridY * CELL + CELL / 2;

        context.save();

        // 橙红色圆角方块，与深色静态障碍明显区分
        context.beginPath();
        if (typeof context.roundRect === 'function') {
            context.roundRect(pixelX, pixelY, size, size, 6);
        } else {
            context.rect(pixelX, pixelY, size, size);
        }
        context.fillStyle = DYNAMIC_OBSTACLE_COLOR;
        context.fill();
        context.lineWidth = 2;
        context.strokeStyle = DYNAMIC_OBSTACLE_STROKE;
        context.stroke();

        // 白色方向箭头：使用后端返回的 heading，缺省朝东
        const [dx, dy] = HEADING_VECTORS[obstacle.heading] || HEADING_VECTORS.E;
        const tipX = centerX + dx * CELL * 0.22;
        const tipY = centerY + dy * CELL * 0.22;
        const baseX = centerX - dx * CELL * 0.12;
        const baseY = centerY - dy * CELL * 0.12;
        const perpX = -dy * CELL * 0.12;
        const perpY = dx * CELL * 0.12;

        context.beginPath();
        context.moveTo(tipX, tipY);
        context.lineTo(baseX + perpX, baseY + perpY);
        context.lineTo(baseX - perpX, baseY - perpY);
        context.closePath();
        context.fillStyle = '#ffffff';
        context.fill();

        // 暂停时加一条斜线，便于和移动中的障碍区分
        if (obstacle.paused) {
            context.beginPath();
            context.moveTo(pixelX + 4, pixelY + size - 4);
            context.lineTo(pixelX + size - 4, pixelY + 4);
            context.strokeStyle = 'rgba(255, 255, 255, .9)';
            context.lineWidth = 2;
            context.stroke();
        }

        context.restore();
    });
}

function drawPatrolPoints(context, patrolPoints) {
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    context.font = `700 ${Math.round(CELL * 0.38)}px "Segoe UI", "Microsoft YaHei", sans-serif`;

    patrolPoints.forEach(([x, y], index) => {
        const centerX = x * CELL + CELL / 2;
        const centerY = y * CELL + CELL / 2;

        context.beginPath();
        context.arc(centerX, centerY, CELL / 3, 0, Math.PI * 2);
        context.fillStyle = '#f59e0b';
        context.fill();
        context.lineWidth = 2;
        context.strokeStyle = '#ffffff';
        context.stroke();

        context.fillStyle = '#ffffff';
        context.fillText(String(index + 1), centerX, centerY + 1);
    });
}

function drawDeliveryPoints(context, pickupPoint, deliveryPoints) {
    context.textAlign = 'center';
    context.textBaseline = 'middle';

    if (isValidPoint(pickupPoint)) {
        const centerX = Number(pickupPoint[0]) * CELL + CELL / 2;
        const centerY = Number(pickupPoint[1]) * CELL + CELL / 2;

        context.beginPath();
        context.arc(centerX, centerY, CELL / 3, 0, Math.PI * 2);
        context.fillStyle = '#0d9488';
        context.fill();
        context.lineWidth = 2;
        context.strokeStyle = '#ffffff';
        context.stroke();

        context.font = `700 ${Math.round(CELL * 0.38)}px "Segoe UI", "Microsoft YaHei", sans-serif`;
        context.fillStyle = '#ffffff';
        context.fillText('取', centerX, centerY + 1);
    }

    deliveryPoints.forEach(([x, y], index) => {
        const centerX = x * CELL + CELL / 2;
        const centerY = y * CELL + CELL / 2;

        context.beginPath();
        context.arc(centerX, centerY, CELL / 3, 0, Math.PI * 2);
        context.fillStyle = '#0ea5e9';
        context.fill();
        context.lineWidth = 2;
        context.strokeStyle = '#ffffff';
        context.stroke();

        context.font = `700 ${Math.round(CELL * 0.3)}px "Segoe UI", "Microsoft YaHei", sans-serif`;
        context.fillStyle = '#ffffff';
        context.fillText(`收${index + 1}`, centerX, centerY + 1);
    });
}

function drawDeliveryTarget(context) {
    if (!state.deliveryTarget) {
        return;
    }

    const { x, y } = state.deliveryTarget;
    const centerX = x * CELL + CELL / 2;
    const centerY = y * CELL + CELL / 2;
    const radius = CELL * 0.26;
    const headY = centerY - CELL * 0.12;
    const tipY = centerY + CELL * 0.34;

    context.save();

    // 图钉阴影
    context.beginPath();
    context.ellipse(centerX, tipY + 1, CELL * 0.2, CELL * 0.08, 0, 0, Math.PI * 2);
    context.fillStyle = 'rgba(15, 23, 42, .18)';
    context.fill();

    // 图钉尖角
    context.beginPath();
    context.moveTo(centerX, tipY);
    context.lineTo(centerX - radius * 0.78, headY + radius * 0.55);
    context.lineTo(centerX + radius * 0.78, headY + radius * 0.55);
    context.closePath();
    context.fillStyle = DELIVERY_PIN_COLOR;
    context.fill();
    context.lineWidth = 2;
    context.strokeStyle = '#ffffff';
    context.stroke();

    // 图钉圆头
    context.beginPath();
    context.arc(centerX, headY, radius, 0, Math.PI * 2);
    context.fillStyle = DELIVERY_PIN_COLOR;
    context.fill();
    context.stroke();

    // 圆头中心白点
    context.beginPath();
    context.arc(centerX, headY, radius * 0.36, 0, Math.PI * 2);
    context.fillStyle = '#ffffff';
    context.fill();

    // 坐标文字标签：上方放不下时改放到图钉下方
    const label = `(${x}, ${y})`;
    context.font = `700 ${Math.round(CELL * 0.34)}px "Segoe UI", "Microsoft YaHei", sans-serif`;
    context.textAlign = 'center';
    context.textBaseline = 'middle';

    const boxWidth = context.measureText(label).width + 10;
    const boxHeight = Math.round(CELL * 0.52);
    const boxX = Math.min(
        Math.max(centerX - boxWidth / 2, 3),
        context.canvas.width - boxWidth - 3,
    );
    let boxY = headY - radius - boxHeight - 4;
    if (boxY < 3) {
        boxY = Math.min(context.canvas.height - boxHeight - 3, tipY + 4);
    }

    context.beginPath();
    if (typeof context.roundRect === 'function') {
        context.roundRect(boxX, boxY, boxWidth, boxHeight, 5);
    } else {
        context.rect(boxX, boxY, boxWidth, boxHeight);
    }
    context.fillStyle = DELIVERY_PIN_COLOR;
    context.fill();

    context.fillStyle = '#ffffff';
    context.fillText(label, boxX + boxWidth / 2, boxY + boxHeight / 2 + 0.5);

    context.restore();
}

function drawPathPreview(context) {
    if (state.path.length === 0) {
        return;
    }

    context.save();
    context.strokeStyle = 'rgba(37,99,235,.55)';
    context.fillStyle = 'rgba(37,99,235,.75)';
    context.lineWidth = 3;
    context.lineJoin = 'round';
    context.lineCap = 'round';
    context.setLineDash([5,4]);

    if (state.path.length > 1) {
        context.beginPath();
        state.path.forEach(([x, y], index) => {
            const centerX = x * CELL + CELL / 2;
            const centerY = y * CELL + CELL / 2;
            if (index === 0) {
                context.moveTo(centerX, centerY);
            } else {
                context.lineTo(centerX, centerY);
            }
        });
        context.stroke();
    }

    // 绘制完成后立即复位虚线
    context.setLineDash([]);

    const [endX, endY] = state.path[state.path.length - 1];
    context.beginPath();
    context.arc(endX * CELL + CELL / 2, endY * CELL + CELL / 2, 4.5, 0, Math.PI * 2);
    context.fill();
    context.restore();
}

function drawRobot(context, robot) {
    if (!isPlainObject(robot)) {
        return;
    }

    const robotX = Number(robot.x);
    const robotY = Number(robot.y);
    if (!Number.isFinite(robotX) || !Number.isFinite(robotY)) {
        return;
    }

    const centerX = robotX * CELL + CELL / 2;
    const centerY = robotY * CELL + CELL / 2;
    const color = STATE_COLORS[robot.state] || STATE_COLORS.idle;
    const [directionX, directionY] = HEADING_VECTORS[robot.heading] || HEADING_VECTORS.N;

    // 机器人阴影
    context.beginPath();
    context.arc(centerX + 1, centerY + 2, CELL * 0.32, 0, Math.PI * 2);
    context.fillStyle = 'rgba(15, 23, 42, .14)';
    context.fill();

    // 朝向短线先画，机身会覆盖短线内侧
    context.beginPath();
    context.moveTo(centerX, centerY);
    context.lineTo(centerX + directionX * CELL * 0.48, centerY + directionY * CELL * 0.48);
    context.strokeStyle = color;
    context.lineWidth = 3.5;
    context.lineCap = 'round';
    context.stroke();

    // 机器人圆点
    context.beginPath();
    context.arc(centerX, centerY, CELL * 0.3, 0, Math.PI * 2);
    context.fillStyle = color;
    context.fill();
    context.lineWidth = 2.5;
    context.strokeStyle = '#ffffff';
    context.stroke();

    context.beginPath();
    context.arc(centerX, centerY, 2.4, 0, Math.PI * 2);
    context.fillStyle = '#ffffff';
    context.fill();
}

function drawPlaceholder(context, canvas) {
    const pixelWidth = DEFAULT_MAP_SIZE.width * CELL;
    const pixelHeight = DEFAULT_MAP_SIZE.height * CELL;

    if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
        canvas.width = pixelWidth;
        canvas.height = pixelHeight;
    }

    drawBackgroundAndGrid(context, pixelWidth, pixelHeight, DEFAULT_MAP_SIZE.width, DEFAULT_MAP_SIZE.height);
}

function drawScene() {
    const canvas = elements.canvas;
    const context = canvas.getContext('2d');
    if (!context) {
        return;
    }

    const map = state.map;
    if (!map) {
        drawPlaceholder(context, canvas);
        return;
    }

    const pixelWidth = map.width * CELL;
    const pixelHeight = map.height * CELL;

    // 绘制顺序固定：背景 → 网格线 → 静态障碍 → 动态障碍 → 巡检点 → 揽收/收货点 → 路径预览 → 机器人 → 收货点图钉
    drawBackgroundAndGrid(context, pixelWidth, pixelHeight, map.width, map.height);
    drawObstacles(context, map.grid);
    drawDynamicObstacles(context, getDynamicObstacles());
    drawPatrolPoints(context, map.patrolPoints);
    drawDeliveryPoints(context, map.pickupPoint, map.deliveryPoints);
    drawPathPreview(context);
    drawRobot(context, state.robot);
    drawDeliveryTarget(context);
}

function normalizeRobot(rawRobot) {
    if (!isPlainObject(rawRobot)) {
        return rawRobot;
    }

    // 后端使用 dir/status，前端面板使用 heading/state，这里做一次兼容转换
    const robot = { ...rawRobot };
    if (typeof robot.heading !== 'string' && typeof robot.dir === 'string') {
        robot.heading = robot.dir;
    }
    if (typeof robot.state !== 'string' && typeof robot.status === 'string') {
        robot.state = robot.status;
    }
    return robot;
}

function getSensor(robot) {
    if (isPlainObject(robot.sensor)) {
        return robot.sensor;
    }
    if (!state.map || !Array.isArray(state.map.grid)) {
        return null;
    }

    const [dx, dy] = HEADING_VECTORS[robot.heading] || HEADING_VECTORS.N;
    const frontX = Number(robot.x) + dx;
    const frontY = Number(robot.y) + dy;

    if (!Number.isFinite(frontX) || !Number.isFinite(frontY)
        || frontX < 0 || frontY < 0
        || frontX >= state.map.width || frontY >= state.map.height) {
        return { front: 'boundary', distance: 1 };
    }
    if (state.map.grid[frontY][frontX] === 1) {
        return { front: 'obstacle', distance: 1 };
    }
    return { front: 'clear', distance: null };
}

function formatPoint(point) {
    return isValidPoint(point)
        ? `(${formatNumber(point[0])}, ${formatNumber(point[1])})`
        : '--';
}

function updateDeliveryPanel(delivery) {
    const data = isPlainObject(delivery) ? delivery : null;

    if (!data) {
        elements.deliveryStatus.textContent = '暂无订单';
        elements.deliveryStatus.dataset.status = 'none';
        elements.deliveryOrderId.textContent = '--';
        elements.deliveryPickup.textContent = '--';
        elements.deliveryTarget.textContent = '--';
        elements.deliveryProgress.textContent = '--';
        elements.deliveryFill.style.width = '0%';
        elements.deliveryTrack.setAttribute('aria-valuemax', '0');
        elements.deliveryTrack.setAttribute('aria-valuenow', '0');
        return;
    }

    const status = typeof data.status === 'string' ? data.status : '';
    elements.deliveryStatus.textContent = DELIVERY_STATUS_LABELS[status] || '未知';
    elements.deliveryStatus.dataset.status = status || 'unknown';
    elements.deliveryOrderId.textContent = typeof data.order_id === 'string' && data.order_id
        ? data.order_id
        : '--';
    elements.deliveryPickup.textContent = formatPoint(data.pickup_point);
    elements.deliveryTarget.textContent = formatPoint(data.delivery_point);

    const progress = isPlainObject(data.progress) ? data.progress : {};
    const current = Number(progress.current);
    const total = Number(progress.total);
    const hasProgress = Number.isFinite(current) && Number.isFinite(total) && total >= 0;
    const safeCurrent = hasProgress ? Math.max(0, current) : 0;
    const safeTotal = hasProgress ? Math.max(0, total) : 0;

    elements.deliveryProgress.textContent = hasProgress
        ? `${formatNumber(safeCurrent)}/${formatNumber(safeTotal)} 步`
        : '--';
    elements.deliveryFill.style.width = safeTotal > 0
        ? `${Math.min(100, Math.max(0, (safeCurrent / safeTotal) * 100))}%`
        : '0%';
    elements.deliveryTrack.setAttribute('aria-valuemax', String(safeTotal));
    elements.deliveryTrack.setAttribute('aria-valuenow', String(safeCurrent));
}

function updatePatrolStats(stats) {
    if (!isPlainObject(stats)) {
        elements.patrolStats.hidden = true;
        return;
    }

    elements.patrolStats.hidden = false;

    const mode = stats.order_mode === 'fixed' ? '固定顺序' : '优化顺序';
    elements.patrolOrderMode.textContent = mode;

    const order = Array.isArray(stats.order) ? stats.order : [];
    elements.patrolOrder.textContent = order.length > 0
        ? `访问顺序：${order.map((value) => formatNumber(value)).join(' → ')}`
        : '访问顺序：--';

    elements.patrolSteps.textContent = Number.isFinite(Number(stats.total_steps))
        ? `总步数：${formatNumber(stats.total_steps)} 步`
        : '总步数：--';

    const fixedSteps = Number(stats.fixed_steps);
    const optimizedSteps = Number(stats.optimized_steps);
    elements.patrolCompare.textContent = Number.isFinite(fixedSteps) && Number.isFinite(optimizedSteps)
        ? `顺序对比：固定 ${formatNumber(fixedSteps)} 步 / 优化 ${formatNumber(optimizedSteps)} 步`
        : '顺序对比：--';

    elements.patrolTiming.textContent = Number.isFinite(Number(stats.planning_ms))
        ? `规划耗时：${formatNumber(stats.planning_ms)} ms`
        : '规划耗时：--';

    elements.patrolReplans.textContent = Number.isFinite(Number(stats.replans))
        ? `重规划次数：${formatNumber(stats.replans)} 次`
        : '重规划次数：--';
}

function updateRobotPanel(robot) {
    const robotX = Number(robot.x);
    const robotY = Number(robot.y);
    elements.robotPosition.textContent = Number.isFinite(robotX) && Number.isFinite(robotY)
        ? `(${formatNumber(robotX)}, ${formatNumber(robotY)})`
        : '--';

    const heading = robot.heading || robot.dir || '';
    const robotState = robot.state || robot.status || 'idle';
    elements.robotHeading.textContent = HEADING_LABELS[heading] || '未知';
    elements.robotState.textContent = STATE_LABELS[robotState] || '未知';
    elements.robotState.dataset.state = robotState;

    const blocked = Boolean(robot.obstacle_blocked);
    elements.obstacleBlocked.textContent = blocked ? '是' : '否';
    elements.obstacleBlocked.dataset.blocked = String(blocked);

    const paused = Boolean(robot.obstacles_paused);
    elements.obstaclesStatus.textContent = paused ? '已暂停' : '移动中';
    elements.obstaclesStatus.dataset.paused = String(paused);
    elements.toggleObstaclesButton.textContent = paused ? '恢复障碍物' : '暂停障碍物';

    const battery = Number(robot.battery);
    if (Number.isFinite(battery)) {
        const clampedBattery = Math.min(100, Math.max(0, battery));
        elements.robotBattery.textContent = `${formatNumber(battery)}%`;
        elements.batteryFill.style.width = `${clampedBattery}%`;
        elements.batteryFill.dataset.level = clampedBattery <= 20 ? 'low' : clampedBattery <= 50 ? 'medium' : 'high';
        elements.batteryTrack.setAttribute('aria-valuenow', String(Math.round(clampedBattery)));
    } else {
        elements.robotBattery.textContent = '--';
        elements.batteryFill.style.width = '0%';
        elements.batteryFill.dataset.level = 'low';
        elements.batteryTrack.setAttribute('aria-valuenow', '0');
    }

    const progress = isPlainObject(robot.patrol_progress) ? robot.patrol_progress : {};
    const reached = Number(progress.reached);
    const total = Number(progress.total);
    const hasProgress = Number.isFinite(reached) && Number.isFinite(total);
    const safeReached = hasProgress ? Math.max(0, reached) : 0;
    const safeTotal = hasProgress ? Math.max(0, total) : 0;

    elements.patrolProgress.textContent = hasProgress
        ? `${formatNumber(safeReached)}/${formatNumber(safeTotal)} 个巡检点`
        : '--';
    elements.patrolFill.style.width = safeTotal > 0
        ? `${Math.min(100, Math.max(0, (safeReached / safeTotal) * 100))}%`
        : '0%';
    elements.patrolTrack.setAttribute('aria-valuemax', String(safeTotal));
    elements.patrolTrack.setAttribute('aria-valuenow', String(safeReached));

    const reason = typeof robot.reason === 'string' ? robot.reason.trim() : '';
    elements.robotReason.hidden = reason === '';
    elements.robotReason.textContent = reason ? `异常原因：${reason}` : '';

    const sensor = getSensor(robot) || {};
    elements.sensorFront.textContent = SENSOR_FRONT_LABELS[sensor.front] || '未知';
    elements.sensorFront.dataset.front = sensor.front || 'unknown';

    if (sensor.distance === null) {
        elements.sensorDistance.textContent = '畅通无阻';
    } else if (sensor.distance !== undefined && Number.isFinite(Number(sensor.distance))) {
        elements.sensorDistance.textContent = `${formatNumber(sensor.distance)} 格`;
    } else {
        elements.sensorDistance.textContent = '--';
    }

    updatePatrolStats(robot.patrol_stats);
    updateDeliveryPanel(robot.delivery);
}

function clearPathPreview(updateStatus = true) {
    state.path = [];
    state.pathRequestId += 1;
    if (updateStatus) {
        elements.pathStatus.textContent = '尚未选择目标点';
    }
    drawScene();
}

function applyRobotState(rawRobot) {
    const robot = normalizeRobot(rawRobot);
    if (!isPlainObject(robot)) {
        return;
    }

    const previous = state.robot;
    state.robot = robot;
    updateRobotPanel(robot);

    const moved = previous
        && (Number(previous.x) !== Number(robot.x) || Number(previous.y) !== Number(robot.y));

    if (moved) {
        clearPathPreview();
        return;
    }

    drawScene();
}

async function previewPath(x, y) {
    if (!state.map) {
        showToast('地图尚未加载完成，请稍后再试', 'error');
        return;
    }

    const requestId = state.pathRequestId + 1;
    state.pathRequestId = requestId;
    elements.pathStatus.textContent = `正在规划到 (${x}, ${y}) 的路径…`;

    try {
        const result = await apiRequest(API.path(x, y));
        if (requestId !== state.pathRequestId) {
            return;
        }

        const data = result.data;
        if (!isPlainObject(data) || data.reachable !== true) {
            state.path = [];
            const message = `目标 (${x}, ${y}) 不可达`;
            elements.pathStatus.textContent = message;
            showToast(message, 'error');
            drawScene();
            return;
        }

        const path = Array.isArray(data.path)
            ? data.path
                .filter(isValidPoint)
                .map((point) => [Math.trunc(Number(point[0])), Math.trunc(Number(point[1]))])
            : [];

        if (path.length === 0) {
            state.path = [];
            const message = `目标 (${x}, ${y}) 不可达`;
            elements.pathStatus.textContent = message;
            showToast(message, 'error');
            drawScene();
            return;
        }

        state.path = path;
        const steps = Math.max(path.length - 1, 0);
        const message = steps === 0
            ? `目标 (${x}, ${y}) 已在当前位置`
            : `路径可达，共 ${steps} 步`;

        elements.pathStatus.textContent = `目标 (${x}, ${y})：${message}`;
        showToast(message, 'success');
        drawScene();
    } catch (error) {
        if (requestId !== state.pathRequestId) {
            return;
        }

        state.path = [];
        const message = getErrorMessage(error);
        elements.pathStatus.textContent = message;
        showToast(message, 'error');
        if (error instanceof ApiError && error.code === 0) {
            setConnectionStatus('offline');
        }
        drawScene();
    }
}

async function sendCommand(payload, successMessage) {
    if (!state.map) {
        showToast('地图尚未加载完成，请稍后再试', 'error');
        return;
    }
    if (state.controlsDisabled) {
        return;
    }

    // 指令执行期间让轮询请求失效，避免旧状态覆盖刚返回的新状态
    state.commandVersion += 1;
    setControlsDisabled(true);

    try {
        const result = await apiRequest(API.command, { method: 'POST', body: payload });
        const data = result.data;
        const robot = isPlainObject(data) && isPlainObject(data.robot) ? data.robot : data;

        // 后端成功时可能直接返回 robot，也可能包在 data.robot 中
        if (isPlainObject(robot) && robot.x !== undefined && robot.y !== undefined) {
            applyRobotState(robot);
        }

        setConnectionStatus('online');
        clearPathPreview();

        const rawMessage = typeof result.message === 'string'
            ? result.message
            : typeof result.msg === 'string'
                ? result.msg
                : '';
        const backendMessage = rawMessage.trim();
        const message = backendMessage && !['ok', 'success'].includes(backendMessage.toLowerCase())
            ? backendMessage
            : successMessage;
        showToast(message, 'success');
    } catch (error) {
        const data = error instanceof ApiError ? error.data : null;
        const robot = isPlainObject(data)
            ? (isPlainObject(data.robot) ? data.robot : data)
            : null;

        // 失败时后端同样会带回机器人状态，保证面板与真实位置一致
        if (isPlainObject(robot) && robot.x !== undefined && robot.y !== undefined) {
            applyRobotState(robot);
        }
        if (error instanceof ApiError && error.code === 0) {
            setConnectionStatus('offline');
        }
        clearPathPreview();
        showToast(getErrorMessage(error), 'error');
    } finally {
        setControlsDisabled(false);
    }
}

function handleMove(direction) {
    const directionLabel = DIRECTION_LABELS[direction];
    if (!directionLabel) {
        return;
    }

    const steps = Number(elements.stepsInput.value.trim());
    if (!Number.isInteger(steps) || steps < 1 || steps > 20) {
        showToast('步数必须是 1-20 的整数', 'error');
        elements.stepsInput.focus();
        elements.stepsInput.select();
        return;
    }

    sendCommand(
        { command: 'move', direction, steps },
        `已向${directionLabel}移动 ${steps} 格`
    );
}

function handleStartPatrol() {
    sendCommand({ command: 'start_patrol' }, '已开始自动巡检');
}

function parseCoordinateInput(input) {
    const text = input.value.trim();
    if (text === '') {
        return null;
    }
    if (!INTEGER_PATTERN.test(text)) {
        return NaN;
    }
    return Number(text);
}

function validateDeliveryTarget(x, y) {
    if (!state.map) {
        return { ok: false, message: '地图尚未加载完成，请稍后再试' };
    }
    if (!Number.isInteger(x) || !Number.isInteger(y)) {
        return { ok: false, message: '收货点 x、y 必须是整数' };
    }
    if (x < 0 || y < 0 || x >= state.map.width || y >= state.map.height) {
        return {
            ok: false,
            message: `收货点 (${x}, ${y}) 越界：x 需在 0-${state.map.width - 1}，y 需在 0-${state.map.height - 1}`,
        };
    }
    if (state.map.grid[y][x] === 1) {
        return { ok: false, message: `收货点 (${x}, ${y}) 位于障碍格，请重新选择` };
    }
    if (getDynamicObstacles().some((obstacle) => Number(obstacle.x) === x && Number(obstacle.y) === y)) {
        return { ok: false, message: `收货点 (${x}, ${y}) 当前有移动障碍物，请稍后再试` };
    }
    return { ok: true, message: '' };
}

function setDeliveryError(message) {
    const text = typeof message === 'string' ? message.trim() : '';
    elements.deliveryTargetError.textContent = text;
    elements.deliveryTargetError.hidden = text === '';
}

function syncDeliverySelect() {
    if (!state.map || !state.deliveryTarget) {
        elements.deliveryPointSelect.value = '';
        return;
    }

    const index = state.map.deliveryPoints.findIndex(
        ([x, y]) => x === state.deliveryTarget.x && y === state.deliveryTarget.y
    );
    elements.deliveryPointSelect.value = index >= 0 ? String(index + 1) : '';
}

function applyDeliveryTarget(x, y, options = {}) {
    const updateInputs = options.updateInputs !== false;
    const result = validateDeliveryTarget(x, y);

    if (!result.ok) {
        state.deliveryTarget = null;
        syncDeliverySelect();
        setDeliveryError(result.message);
        drawScene();
        return false;
    }

    state.deliveryTarget = { x, y };
    if (updateInputs) {
        elements.deliveryXInput.value = String(x);
        elements.deliveryYInput.value = String(y);
    }
    syncDeliverySelect();
    setDeliveryError('');
    drawScene();
    return true;
}

function clearDeliveryTarget(options = {}) {
    state.deliveryTarget = null;
    if (options.keepInputs !== true) {
        elements.deliveryXInput.value = '';
        elements.deliveryYInput.value = '';
    }
    syncDeliverySelect();
    setDeliveryError('');
    drawScene();
}

function handleDeliveryCoordinateInput() {
    const x = parseCoordinateInput(elements.deliveryXInput);
    const y = parseCoordinateInput(elements.deliveryYInput);

    if (x === null || y === null) {
        state.deliveryTarget = null;
        syncDeliverySelect();
        setDeliveryError('');
        drawScene();
        return;
    }

    applyDeliveryTarget(x, y, { updateInputs: false });
}

function handleDeliverySelectChange() {
    const value = elements.deliveryPointSelect.value;
    if (value === '') {
        clearDeliveryTarget();
        return;
    }

    const index = Number(value);
    const point = state.map && state.map.deliveryPoints[index - 1];
    if (!point) {
        return;
    }
    applyDeliveryTarget(point[0], point[1]);
}

function setDeliveryPickMode(active) {
    state.deliveryPickMode = Boolean(active);
    elements.deliveryPickButton.classList.toggle('is-active', state.deliveryPickMode);
    elements.deliveryPickButton.setAttribute('aria-pressed', String(state.deliveryPickMode));
    elements.deliveryPickButton.textContent = state.deliveryPickMode ? '选点中…' : '地图选点';
    elements.canvas.classList.toggle('picking', state.deliveryPickMode);

    if (state.deliveryPickMode) {
        elements.pathStatus.textContent = '请在地图上点击一个可通行格子作为收货点';
    }
}

function handleDeliveryPickToggle() {
    const active = !state.deliveryPickMode;
    setDeliveryPickMode(active);
    if (active) {
        showToast('请点击地图上的可通行格子选择收货点', 'info');
    }
}

function handleCreateOrder() {
    if (!state.map) {
        showToast('地图尚未加载完成，请稍后再试', 'error');
        return;
    }

    const x = parseCoordinateInput(elements.deliveryXInput);
    const y = parseCoordinateInput(elements.deliveryYInput);

    if (x === null || y === null) {
        const message = '请输入收货点 x、y 坐标';
        setDeliveryError(message);
        showToast(message, 'error');
        (x === null ? elements.deliveryXInput : elements.deliveryYInput).focus();
        return;
    }

    const result = validateDeliveryTarget(x, y);
    if (!result.ok) {
        state.deliveryTarget = null;
        syncDeliverySelect();
        setDeliveryError(result.message);
        drawScene();
        showToast(result.message, 'error');
        if (x < 0 || x >= state.map.width) {
            elements.deliveryXInput.focus();
        } else {
            elements.deliveryYInput.focus();
        }
        return;
    }

    applyDeliveryTarget(x, y);
    sendCommand(
        { command: 'deliver', x, y },
        `已下单：配送至 (${x}, ${y})`
    );
}

function handleToggleObstacles() {
    const paused = Boolean(state.robot && state.robot.obstacles_paused);
    sendCommand(
        { command: paused ? 'resume_obstacles' : 'pause_obstacles' },
        paused ? '动态障碍已恢复移动' : '动态障碍已暂停'
    );
}

function handleStopPatrol() {
    sendCommand({ command: 'stop' }, '已停止当前任务');
}

function handleResetRobot() {
    sendCommand({ command: 'reset' }, '机器人已复位');
}

function handleCanvasClick(event) {
    if (!state.map) {
        showToast('地图尚未加载完成，请稍后再试', 'error');
        return;
    }

    const rect = elements.canvas.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) {
        return;
    }

    // 使用画布实际像素与显示尺寸的比例换算，避免 CSS 缩放造成坐标偏移
    const scaleX = elements.canvas.width / rect.width;
    const scaleY = elements.canvas.height / rect.height;
    const pixelX = (event.clientX - rect.left) * scaleX;
    const pixelY = (event.clientY - rect.top) * scaleY;
    const gridX = Math.floor(pixelX / CELL);
    const gridY = Math.floor(pixelY / CELL);

    if (gridX < 0 || gridY < 0 || gridX >= state.map.width || gridY >= state.map.height) {
        return;
    }

    // 选点模式下点击地图直接设置收货点，避免与路径预览冲突
    if (state.deliveryPickMode) {
        const result = validateDeliveryTarget(gridX, gridY);
        if (!result.ok) {
            setDeliveryError(result.message);
            showToast(result.message, 'error');
            return;
        }

        applyDeliveryTarget(gridX, gridY);
        setDeliveryPickMode(false);
        elements.pathStatus.textContent = `已选择收货点 (${gridX}, ${gridY})`;
        showToast(`已选择收货点 (${gridX}, ${gridY})`, 'success');
        return;
    }

    previewPath(gridX, gridY);
}

function handleClearPath() {
    clearPathPreview();
    showToast('路径预览已清除', 'success');
}

function populateDeliveryOptions(map) {
    const select = elements.deliveryPointSelect;
    select.textContent = '';

    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = '快捷选择收货点…';
    select.appendChild(placeholder);

    const points = Array.isArray(map.deliveryPoints) ? map.deliveryPoints : [];
    if (points.length === 0) {
        placeholder.textContent = '暂无收货点';
        return;
    }

    points.forEach(([x, y], index) => {
        const option = document.createElement('option');
        option.value = String(index + 1);
        option.textContent = `收货点 ${index + 1} (${formatNumber(x)}, ${formatNumber(y)})`;
        select.appendChild(option);
    });
}

async function pollRobot() {
    if (state.pollInFlight) {
        return;
    }

    state.pollInFlight = true;
    const versionAtStart = state.commandVersion;

    try {
        const result = await apiRequest(API.robot);
        if (versionAtStart !== state.commandVersion) {
            return;
        }
        applyRobotState(result.data);
        if (state.connection !== 'online') {
            setConnectionStatus('online');
        }
    } catch (error) {
        if (versionAtStart !== state.commandVersion) {
            return;
        }
        const wasOffline = state.connection === 'offline';
        setConnectionStatus('offline');
        if (!wasOffline) {
            showToast(getErrorMessage(error), 'error');
        }
    } finally {
        state.pollInFlight = false;
    }
}

function startPolling() {
    stopPolling();
    state.pollTimer = window.setInterval(pollRobot, POLL_INTERVAL);
}

function stopPolling() {
    if (state.pollTimer !== null) {
        window.clearInterval(state.pollTimer);
        state.pollTimer = null;
    }
}

async function init() {
    stopPolling();
    window.clearTimeout(state.toastTimer);
    elements.toast.classList.remove('show');
    elements.toast.textContent = '';
    state.map = null;
    state.robot = null;
    state.path = [];
    state.deliveryTarget = null;
    state.deliveryPickMode = false;
    state.pathRequestId += 1;
    state.commandVersion += 1;
    elements.deliveryXInput.value = '';
    elements.deliveryYInput.value = '';
    setDeliveryError('');
    setDeliveryPickMode(false);
    elements.pathStatus.textContent = '尚未选择目标点';
    elements.patrolStats.hidden = true;
    elements.toggleObstaclesButton.textContent = '暂停障碍物';
    elements.mapMeta.textContent = '正在读取地图信息…';
    setControlsDisabled(true);
    setConnectionStatus('loading');
    showMapOverlay('正在加载地图…', false);
    drawScene();

    // 第一步：获取地图
    try {
        const result = await apiRequest(API.map);
        const map = normalizeMap(result.data);
        state.map = map;
        initializeCanvas(map);
        populateDeliveryOptions(map);
        hideMapOverlay();
        setConnectionStatus('online');
        drawScene();
    } catch (error) {
        const message = getErrorMessage(error);
        elements.mapMeta.textContent = '地图加载失败';
        setConnectionStatus('offline');
        showMapOverlay(message, true);
        showToast(message, 'error');
        return;
    }

    setControlsDisabled(false);

    // 第二步：获取机器人状态
    try {
        const result = await apiRequest(API.robot);
        applyRobotState(result.data);
        setConnectionStatus('online');
    } catch (error) {
        setConnectionStatus('offline');
        showToast(getErrorMessage(error), 'error');
    }

    // 第三步：启动状态轮询
    startPolling();
}

function bindEvents() {
    elements.directionButtons.forEach((button) => {
        button.addEventListener('click', () => {
            handleMove(button.dataset.direction);
        });
    });

    elements.startPatrolButton.addEventListener('click', handleStartPatrol);
    elements.toggleObstaclesButton.addEventListener('click', handleToggleObstacles);
    elements.deliveryPointSelect.addEventListener('change', handleDeliverySelectChange);
    elements.deliveryXInput.addEventListener('input', handleDeliveryCoordinateInput);
    elements.deliveryYInput.addEventListener('input', handleDeliveryCoordinateInput);
    elements.deliveryPickButton.addEventListener('click', handleDeliveryPickToggle);
    elements.createOrderButton.addEventListener('click', handleCreateOrder);
    elements.stopPatrolButton.addEventListener('click', handleStopPatrol);
    elements.resetRobotButton.addEventListener('click', handleResetRobot);
    elements.canvas.addEventListener('click', handleCanvasClick);
    elements.clearPathButton.addEventListener('click', handleClearPath);
    elements.retryButton.addEventListener('click', () => {
        init();
    });

    // 淡出结束后再清空提示文字，避免下一条提示被旧定时器误清空
    elements.toast.addEventListener('transitionend', (event) => {
        if (event.propertyName === 'opacity' && !elements.toast.classList.contains('show')) {
            elements.toast.textContent = '';
        }
    });
}

bindEvents();
init();
