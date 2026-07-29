const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

const ui = {
  canvas: $("#mapCanvas"),
  canvasWrap: $("#canvasWrap"),
  mapEmpty: $("#mapEmpty"),
  eventList: $("#eventList"),
  topicList: $("#topicList"),
  waypointList: $("#waypointList"),
  mapSelect: $("#mapSelect"),
};

let state = null;
let visualEventsClearedBefore = 0;
let teleopTimer = null;
let activeMotion = null;

const mapView = {
  scale: 48,
  offsetX: 0,
  offsetY: 0,
  initialized: false,
  dragging: false,
  dragOrigin: null,
};

const UI_SCALES = [1, 1.15, 1.25];
let uiScale = 1;

function preferredUiScale() {
  try {
    const stored = Number(localStorage.getItem("docent-ui-scale"));
    if (UI_SCALES.includes(stored)) return stored;
  } catch (_error) {
    // Storage can be disabled without affecting the console.
  }
  return window.innerWidth >= 1200 ? 1.15 : 1;
}

function applyUiScale(scale, persist = true) {
  uiScale = UI_SCALES.includes(scale) ? scale : 1.15;
  const shell = $(".shell");
  shell.style.zoom = String(uiScale);
  shell.style.width = "100%";
  shell.style.minHeight = `${100 / uiScale}vh`;
  shell.classList.toggle("ui-scale-large", uiScale >= 1.25);
  document.documentElement.style.setProperty(
    "--scaled-vh",
    `${100 / uiScale}vh`,
  );
  $("#displayScale").textContent = `UI ${Math.round(uiScale * 100)}%`;
  if (persist) {
    try {
      localStorage.setItem("docent-ui-scale", String(uiScale));
    } catch (_error) {
      // Storage can be disabled without affecting the console.
    }
  }
  window.scrollTo(0, 0);
  requestAnimationFrame(resizeCanvas);
}

$("#displayScale").addEventListener("click", () => {
  const current = UI_SCALES.indexOf(uiScale);
  applyUiScale(UI_SCALES[(current + 1) % UI_SCALES.length]);
});

applyUiScale(preferredUiScale(), false);

const motionVectors = {
  forward: { vx: 0.25, vy: 0, omega: 0 },
  backward: { vx: -0.18, vy: 0, omega: 0 },
  left: { vx: 0, vy: 0.15, omega: 0 },
  right: { vx: 0, vy: -0.15, omega: 0 },
  "turn-left": { vx: 0, vy: 0, omega: 0.4 },
  "turn-right": { vx: 0, vy: 0, omega: -0.4 },
};

async function api(path, body = {}) {
  const response = await fetch(`/api/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const payload = await response.json();
  if (!response.ok || !payload.ok) {
    throw new Error(payload.error || "요청에 실패했습니다.");
  }
  if (
    payload.result
    && typeof payload.result.code === "number"
    && payload.result.code !== 0
  ) {
    const detail = payload.result.data?.message;
    throw new Error(
      detail || `로봇 API 요청에 실패했습니다. (code ${payload.result.code})`,
    );
  }
  return payload.result;
}

function toast(message, type = "success") {
  const element = document.createElement("div");
  element.className = `toast ${type}`;
  element.textContent = message;
  $("#toastRegion").append(element);
  setTimeout(() => element.remove(), 3200);
}

function setBusy(button, busy, label) {
  if (!button) return;
  if (busy) {
    button.dataset.label = button.textContent;
    button.disabled = true;
    button.textContent = label || "처리 중…";
  } else {
    button.disabled = false;
    button.textContent = button.dataset.label || button.textContent;
  }
}

async function command(button, path, body, successMessage) {
  setBusy(button, true);
  try {
    const result = await api(path, body);
    const response = await fetch("/api/state", { cache: "no-store" });
    if (response.ok) updateState(await response.json());
    toast(successMessage);
    return result;
  } catch (error) {
    toast(error.message, "error");
  } finally {
    setBusy(button, false);
  }
}

function numeric(id) {
  return Number.parseFloat($(id).value || "0");
}

$("#startMapping").addEventListener("click", (event) =>
  command(event.currentTarget, "mapping/start", {}, "실내 매핑을 시작했습니다."),
);

$("#saveMap").addEventListener("click", (event) =>
  command(
    event.currentTarget,
    "mapping/save",
    { name: $("#mapName").value.trim() },
    "맵 저장 요청을 전송했습니다.",
  ),
);

$("#startRelocation").addEventListener("click", (event) =>
  command(
    event.currentTarget,
    "relocate",
    {
      map_name: ui.mapSelect.value,
      x: numeric("#initialX"),
      y: numeric("#initialY"),
      yaw: numeric("#initialYaw"),
    },
    "재위치 추정을 시작했습니다.",
  ),
);

$("#startNavigation").addEventListener("click", (event) =>
  command(
    event.currentTarget,
    "navigation/goal",
    {
      x: numeric("#goalX"),
      y: numeric("#goalY"),
      yaw: numeric("#goalYaw"),
    },
    "목적지를 전송했습니다.",
  ),
);

$("#pauseNavigation").addEventListener("click", async (event) => {
  const isPaused = state?.navigation?.status === "paused";
  command(
    event.currentTarget,
    isPaused ? "navigation/resume" : "navigation/pause",
    {},
    isPaused ? "이동을 재개했습니다." : "이동을 일시정지했습니다.",
  );
});

$("#saveWaypoint").addEventListener("click", (event) =>
  command(
    event.currentTarget,
    "waypoints",
    {
      name: $("#waypointName").value.trim(),
      x: numeric("#goalX"),
      y: numeric("#goalY"),
      yaw: numeric("#goalYaw"),
    },
    "Waypoint를 저장했습니다.",
  ),
);

$("#stopSlam").addEventListener("click", () => {
  $("#stopModal").classList.add("open");
  $("#stopModal").setAttribute("aria-hidden", "false");
});
$("#cancelStop").addEventListener("click", closeStopModal);
$("#confirmStop").addEventListener("click", async (event) => {
  await command(event.currentTarget, "slam/stop", {}, "SLAM 노드를 종료했습니다.");
  closeStopModal();
});
function closeStopModal() {
  $("#stopModal").classList.remove("open");
  $("#stopModal").setAttribute("aria-hidden", "true");
}

$$(".workflow-step .step-heading").forEach((button) => {
  button.addEventListener("click", () => {
    const section = button.closest(".workflow-step");
    $$(".workflow-step").forEach((item) => item.classList.toggle("active", item === section));
  });
});

$$(".module-tab").forEach((button) => {
  button.addEventListener("click", () => {
    const view = button.dataset.view;
    $$(".module-tab").forEach((tab) => tab.classList.toggle("active", tab === button));
    $$(".view").forEach((element) => element.classList.remove("active"));
    $(`#${view}View`).classList.add("active");
    if (view === "spatial") setTimeout(resizeCanvas, 0);
  });
});

function beginTeleop(motion, button) {
  if (motion === "stop") {
    stopTeleop();
    return;
  }
  if (!motionVectors[motion] || activeMotion === motion) return;
  stopTeleop(false);
  activeMotion = motion;
  button.classList.add("pressed");
  const send = () => api("teleop", motionVectors[motion]).catch((error) => {
    toast(error.message, "error");
    stopTeleop();
  });
  send();
  teleopTimer = setInterval(send, 180);
}

function stopTeleop(sendStop = true) {
  if (teleopTimer) clearInterval(teleopTimer);
  teleopTimer = null;
  activeMotion = null;
  $$("[data-motion]").forEach((button) => button.classList.remove("pressed"));
  if (sendStop) api("teleop/stop").catch(() => {});
}

$$("[data-motion]").forEach((button) => {
  const start = (event) => {
    event.preventDefault();
    beginTeleop(button.dataset.motion, button);
  };
  button.addEventListener("pointerdown", start);
  button.addEventListener("pointerup", () => stopTeleop());
  button.addEventListener("pointerleave", () => {
    if (activeMotion === button.dataset.motion) stopTeleop();
  });
  button.addEventListener("pointercancel", () => stopTeleop());
});
window.addEventListener("blur", () => stopTeleop());

function updateState(nextState) {
  const first = !state;
  state = nextState;
  $("#connectionLabel").textContent =
    state.connection === "online"
      ? "연결됨"
      : state.connection === "degraded"
        ? "서비스 확인 필요"
        : state.connection === "error"
          ? "오류"
          : "연결 중";
  $("#connectionDot").classList.toggle("online", state.connection === "online");
  $("#runtimeMode").textContent = state.runtime_mode.toUpperCase();
  $("#phaseLabel").textContent = state.phase_label;
  $("#mapTitle").textContent = state.map_name
    ? `${state.map_name}.pcd`
    : state.phase === "mapping"
      ? "새 맵 · 매핑 중"
      : "새 맵 · 저장되지 않음";

  $("#metricPoints").textContent = Number(state.metrics.points || 0).toLocaleString();
  $("#metricPose").textContent = `${state.robot_pose.x.toFixed(2)}, ${state.robot_pose.y.toFixed(2)}`;
  $("#metricDistance").textContent = `${Number(state.metrics.distance_m || 0).toFixed(2)} m`;
  $("#metricTime").textContent = formatDuration(state.metrics.mapping_seconds || 0);
  $("#poseX").textContent = state.robot_pose.x.toFixed(3);
  $("#poseY").textContent = state.robot_pose.y.toFixed(3);
  $("#poseYaw").textContent = ((state.robot_pose.yaw * 180) / Math.PI).toFixed(1);
  $("#rosBridgeStatus").textContent =
    state.metrics.ros_bridge === "direct_dds"
      ? "DDS DIRECT"
      : state.metrics.ros_bridge === "online"
        ? "ROS ONLINE"
        : "MAP OFFLINE";
  $("#rosBridgeStatus").classList.toggle(
    "live-badge",
    ["online", "direct_dds"].includes(state.metrics.ros_bridge),
  );

  const mapping = state.phase === "mapping";
  $("#mappingStepState").textContent = mapping ? "ACTIVE" : state.map_name ? "DONE" : "READY";
  $("#localizeStepState").textContent = ["localized", "navigating", "paused", "arrived"].includes(state.phase)
    ? "DONE"
    : state.phase === "relocating"
      ? "ACTIVE"
      : "WAIT";
  $("#navigationStepState").textContent =
    state.navigation.status === "moving"
      ? "ACTIVE"
      : state.navigation.status === "arrived"
        ? "ARRIVED"
        : "WAIT";
  $("#pauseNavigation").textContent =
    state.navigation.status === "paused" ? "이동 재개" : "일시정지";

  $$("[data-motion]").forEach((button) => {
    button.disabled = !mapping;
  });
  const hasAvailableMap = state.saved_maps.some(
    (map) => map.available !== false,
  );
  $("#startRelocation").disabled = mapping || !hasAvailableMap;

  renderTopics();
  renderEvents();
  renderMaps();
  renderWaypoints();
  ui.mapEmpty.classList.toggle("hidden", state.map_points.length > 0);
  if (first) fitMap();
  drawMap();
}

function formatDuration(seconds) {
  const minutes = Math.floor(seconds / 60).toString().padStart(2, "0");
  const rest = Math.floor(seconds % 60).toString().padStart(2, "0");
  return `${minutes}:${rest}`;
}

function renderTopics() {
  ui.topicList.innerHTML = Object.values(state.topics)
    .map(
      (topic) => `
        <div class="topic-row">
          <i class="${escapeHtml(topic.status)}"></i>
          <strong title="${escapeHtml(topic.name)}">${escapeHtml(topic.name)}</strong>
          <small>${escapeHtml(topic.status)}</small>
        </div>`,
    )
    .join("");
}

function renderEvents() {
  const events = state.events.filter((event) => event.time_ms > visualEventsClearedBefore);
  if (!events.length) {
    ui.eventList.innerHTML = '<p class="empty-events">이벤트를 기다리는 중입니다.</p>';
    return;
  }
  ui.eventList.innerHTML = events
    .slice(0, 40)
    .map((event) => {
      const time = new Date(event.time_ms).toLocaleTimeString("ko-KR", {
        hour12: false,
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      });
      return `
        <div class="event-row ${escapeHtml(event.level)}">
          <time>${time}</time>
          <div><strong>${escapeHtml(event.source)}</strong><p>${escapeHtml(event.message)}</p></div>
        </div>`;
    })
    .join("");
}

function visibleEvents() {
  return state.events
    .filter((event) => event.time_ms > visualEventsClearedBefore)
    .slice(0, 40);
}

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }

  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.append(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  if (!copied) throw new Error("브라우저가 클립보드 복사를 허용하지 않습니다.");
}

$("#copyVisualLog").addEventListener("click", async () => {
  const events = visibleEvents();
  if (!events.length) {
    toast("복사할 이벤트가 없습니다.", "error");
    return;
  }

  const text = events
    .map((event) => {
      const timestamp = new Date(event.time_ms)
        .toLocaleString("sv-SE", { hour12: false });
      return `[${timestamp}] [${event.level.toUpperCase()}] ${event.source} ${event.message}`;
    })
    .join("\n");

  try {
    await copyText(text);
    toast(`이벤트 ${events.length}개를 복사했습니다.`);
  } catch (error) {
    toast(error.message, "error");
  }
});

$("#clearVisualLog").addEventListener("click", () => {
  visualEventsClearedBefore = Date.now();
  renderEvents();
});

$("#collapseWorkflow").addEventListener("click", (event) => {
  const collapsed = $("#spatialView").classList.toggle("workflow-collapsed");
  event.currentTarget.textContent = collapsed ? "›" : "‹";
  event.currentTarget.setAttribute(
    "aria-label",
    collapsed ? "워크플로 패널 펼치기" : "워크플로 패널 접기",
  );
  setTimeout(resizeCanvas, 180);
});

function renderMaps() {
  const current = ui.mapSelect.value;
  const options = state.saved_maps
    .map((map) => {
      const unavailable = map.available === false;
      const label = unavailable ? `${map.name} · PCD 없음` : map.name;
      return `<option value="${escapeHtml(map.name)}"${unavailable ? " disabled" : ""}>${escapeHtml(label)}</option>`;
    })
    .join("");
  const signature = state.saved_maps.map((map) => map.name).join("|");
  if (ui.mapSelect.dataset.signature !== signature) {
    ui.mapSelect.innerHTML = `<option value="">저장된 맵 선택</option>${options}`;
    ui.mapSelect.dataset.signature = signature;
    if (state.saved_maps.some((map) => map.name === current)) ui.mapSelect.value = current;
    else {
      const firstAvailable = state.saved_maps.find((map) => map.available !== false);
      ui.mapSelect.value = firstAvailable?.name || "";
    }
  }
}

function renderWaypoints() {
  ui.waypointList.innerHTML = state.waypoints
    .map(
      (waypoint) =>
        `<button class="waypoint-chip" data-waypoint="${escapeHtml(waypoint.name)}">${escapeHtml(waypoint.name)}</button>`,
    )
    .join("");
  $$(".waypoint-chip").forEach((button) => {
    button.addEventListener("click", () => {
      const waypoint = state.waypoints.find((item) => item.name === button.dataset.waypoint);
      if (!waypoint) return;
      $("#goalX").value = waypoint.x;
      $("#goalY").value = waypoint.y;
      $("#goalYaw").value = waypoint.yaw;
      toast(`${waypoint.name} 좌표를 불러왔습니다.`);
    });
  });
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function resizeCanvas() {
  const rect = ui.canvasWrap.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const cssWidth = rect.width / uiScale;
  const cssHeight = rect.height / uiScale;
  ui.canvas.width = Math.max(1, Math.floor(rect.width * dpr));
  ui.canvas.height = Math.max(1, Math.floor(rect.height * dpr));
  ui.canvas.style.width = `${cssWidth}px`;
  ui.canvas.style.height = `${cssHeight}px`;
  if (!mapView.initialized) {
    mapView.offsetX = rect.width / 2;
    mapView.offsetY = rect.height / 2;
    mapView.initialized = true;
  }
  drawMap();
}

function worldToScreen(x, y) {
  return [mapView.offsetX + x * mapView.scale, mapView.offsetY - y * mapView.scale];
}

function screenToWorld(x, y) {
  return [(x - mapView.offsetX) / mapView.scale, (mapView.offsetY - y) / mapView.scale];
}

function drawMap() {
  if (!state || !ui.canvas.width) return;
  const ctx = ui.canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const width = ui.canvas.width / dpr;
  const height = ui.canvas.height / dpr;
  ctx.clearRect(0, 0, width, height);
  drawGrid(ctx, width, height);

  ctx.fillStyle = "rgba(180, 199, 185, .66)";
  for (const point of state.map_points) {
    const [x, y] = worldToScreen(point[0], point[1]);
    if (x < 0 || y < 0 || x > width || y > height) continue;
    const heightValue = Number(point[2] ?? 0);
    ctx.globalAlpha = Math.max(0.3, Math.min(0.95, 0.5 + heightValue * 0.15));
    ctx.fillRect(x, y, 1.35, 1.35);
  }
  ctx.globalAlpha = 1;

  if (state.trajectory.length > 1) {
    ctx.beginPath();
    state.trajectory.forEach((point, index) => {
      const [x, y] = worldToScreen(point[0], point[1]);
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "rgba(99, 217, 201, .72)";
    ctx.lineWidth = 1.4;
    ctx.stroke();
  }

  for (const waypoint of state.waypoints) {
    const [x, y] = worldToScreen(waypoint.x, waypoint.y);
    ctx.strokeStyle = "rgba(240, 179, 91, .7)";
    ctx.lineWidth = 1;
    ctx.strokeRect(x - 4, y - 4, 8, 8);
    ctx.fillStyle = "rgba(240, 179, 91, .9)";
    ctx.font = "8px ui-monospace, monospace";
    ctx.fillText(waypoint.name, x + 7, y - 7);
  }

  if (state.goal) drawGoal(ctx, state.goal);
  drawRobot(ctx, state.robot_pose);
  updateScale();
}

function drawGrid(ctx, width, height) {
  const spacing = mapView.scale;
  if (spacing < 12) return;
  const origin = worldToScreen(0, 0);
  ctx.lineWidth = 1;
  for (let x = origin[0] % spacing; x < width; x += spacing) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, height);
    ctx.strokeStyle = Math.abs(x - origin[0]) < 1 ? "rgba(183,238,72,.13)" : "rgba(130,151,135,.055)";
    ctx.stroke();
  }
  for (let y = origin[1] % spacing; y < height; y += spacing) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.strokeStyle = Math.abs(y - origin[1]) < 1 ? "rgba(183,238,72,.13)" : "rgba(130,151,135,.055)";
    ctx.stroke();
  }
}

function drawRobot(ctx, pose) {
  const [x, y] = worldToScreen(pose.x, pose.y);
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(-pose.yaw);
  ctx.beginPath();
  ctx.moveTo(12, 0);
  ctx.lineTo(-8, -7);
  ctx.lineTo(-5, 0);
  ctx.lineTo(-8, 7);
  ctx.closePath();
  ctx.fillStyle = "#b7ee48";
  ctx.shadowColor = "rgba(183,238,72,.7)";
  ctx.shadowBlur = 10;
  ctx.fill();
  ctx.restore();
  ctx.shadowBlur = 0;
}

function drawGoal(ctx, goal) {
  const [x, y] = worldToScreen(goal.x, goal.y);
  ctx.beginPath();
  ctx.arc(x, y, 10, 0, Math.PI * 2);
  ctx.strokeStyle = "#f0b35b";
  ctx.lineWidth = 1.5;
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(x - 14, y);
  ctx.lineTo(x + 14, y);
  ctx.moveTo(x, y - 14);
  ctx.lineTo(x, y + 14);
  ctx.stroke();
}

function fitMap() {
  if (!state) return;
  const points = state.map_points.length
    ? state.map_points
    : [[state.robot_pose.x - 3, state.robot_pose.y - 3], [state.robot_pose.x + 3, state.robot_pose.y + 3]];
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const point of points) {
    minX = Math.min(minX, point[0]);
    maxX = Math.max(maxX, point[0]);
    minY = Math.min(minY, point[1]);
    maxY = Math.max(maxY, point[1]);
  }
  const rect = ui.canvasWrap.getBoundingClientRect();
  const spanX = Math.max(2, maxX - minX);
  const spanY = Math.max(2, maxY - minY);
  mapView.scale = Math.max(12, Math.min(100, Math.min((rect.width - 80) / spanX, (rect.height - 80) / spanY)));
  mapView.offsetX = rect.width / 2 - ((minX + maxX) / 2) * mapView.scale;
  mapView.offsetY = rect.height / 2 + ((minY + maxY) / 2) * mapView.scale;
  updateZoom();
  drawMap();
}

function zoom(factor, centerX, centerY) {
  const rect = ui.canvasWrap.getBoundingClientRect();
  const cx = centerX ?? rect.width / 2;
  const cy = centerY ?? rect.height / 2;
  const before = screenToWorld(cx, cy);
  mapView.scale = Math.max(8, Math.min(180, mapView.scale * factor));
  mapView.offsetX = cx - before[0] * mapView.scale;
  mapView.offsetY = cy + before[1] * mapView.scale;
  updateZoom();
  drawMap();
}

function updateZoom() {
  $("#zoomLabel").textContent = `${Math.round((mapView.scale / 48) * 100)}%`;
}

function updateScale() {
  const targetPixels = 64;
  const meters = targetPixels / mapView.scale;
  const nice = meters < 0.5 ? 0.5 : meters < 1 ? 1 : meters < 2 ? 2 : meters < 5 ? 5 : 10;
  $("#scaleBar").style.width = `${nice * mapView.scale}px`;
  $("#scaleLabel").textContent = `${nice} m`;
}

$("#fitMap").addEventListener("click", fitMap);
$("#zoomIn").addEventListener("click", () => zoom(1.25));
$("#zoomOut").addEventListener("click", () => zoom(0.8));
ui.canvas.addEventListener("wheel", (event) => {
  event.preventDefault();
  const rect = ui.canvas.getBoundingClientRect();
  zoom(event.deltaY < 0 ? 1.12 : 0.89, event.clientX - rect.left, event.clientY - rect.top);
}, { passive: false });
ui.canvas.addEventListener("pointerdown", (event) => {
  if (event.button !== 1 && !event.shiftKey) return;
  mapView.dragging = true;
  mapView.dragOrigin = [event.clientX - mapView.offsetX, event.clientY - mapView.offsetY];
  ui.canvas.setPointerCapture(event.pointerId);
});
ui.canvas.addEventListener("pointermove", (event) => {
  const rect = ui.canvas.getBoundingClientRect();
  const localX = event.clientX - rect.left;
  const localY = event.clientY - rect.top;
  const [x, y] = screenToWorld(localX, localY);
  $("#cursorCoordinate").textContent = `X ${x.toFixed(2)} · Y ${y.toFixed(2)}`;
  if (mapView.dragging) {
    mapView.offsetX = event.clientX - mapView.dragOrigin[0];
    mapView.offsetY = event.clientY - mapView.dragOrigin[1];
    drawMap();
  }
});
ui.canvas.addEventListener("pointerup", (event) => {
  if (mapView.dragging) {
    mapView.dragging = false;
    return;
  }
  if (event.button !== 0 || event.shiftKey) return;
  const rect = ui.canvas.getBoundingClientRect();
  const [x, y] = screenToWorld(event.clientX - rect.left, event.clientY - rect.top);
  $("#goalX").value = x.toFixed(2);
  $("#goalY").value = y.toFixed(2);
  toast(`목표 좌표 ${x.toFixed(2)}, ${y.toFixed(2)} 선택`);
});

window.addEventListener("resize", resizeCanvas);

function connectEvents() {
  const stream = new EventSource("/api/events");
  stream.onmessage = (event) => {
    try {
      updateState(JSON.parse(event.data));
    } catch (error) {
      console.error("State parse failed", error);
    }
  };
  stream.onerror = () => {
    $("#connectionLabel").textContent = "재연결 중";
    $("#connectionDot").classList.remove("online");
  };
}

fetch("/api/state")
  .then((response) => response.json())
  .then((initialState) => {
    updateState(initialState);
    resizeCanvas();
    connectEvents();
  })
  .catch((error) => toast(`서버 연결 실패: ${error.message}`, "error"));
