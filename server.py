import asyncio
import json
import logging
import math
import random
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("server")

# =========================
# Конфигурация
# =========================
HOST = "0.0.0.0"
PORT = 8765
MAX_PLAYERS = 10
TICK_RATE = 20
TICK_INTERVAL = 1.0 / TICK_RATE

SPEED = 4.0
BOOST_MULT = 2.0
TURN_SPEED = 3.5

WORLD_CX = 0.0
WORLD_CY = 0.0
WORLD_R = 1200.0
SPAWN_R = WORLD_R * 0.8

MAX_FOOD = 400
FOOD_RADIUS = 5.0
HEAD_RADIUS = 15.0

START_LENGTH = 5.0
BASE_RADIUS = 10.0
MAX_RADIUS = 22.0
WIDTH_GROWTH = 0.05
SEGMENT_SPACING = 8

players = {}
food_items = []
next_id = 1
_last_state_str = None


def clamp_to_circle(x, y):
    dx = x - WORLD_CX
    dy = y - WORLD_CY
    dist = math.hypot(dx, dy)
    if dist <= WORLD_R:
        return x, y
    k = WORLD_R / dist
    return WORLD_CX + dx * k, WORLD_CY + dy * k


def spawn_position():
    angle = random.uniform(0, 2 * math.pi)
    dist = random.uniform(0, SPAWN_R)
    return WORLD_CX + math.cos(angle) * dist, WORLD_CY + math.sin(angle) * dist


def spawn_food_at(x, y):
    food_items.append({
        "x": x + random.uniform(-10, 10),
        "y": y + random.uniform(-10, 10)
    })


def spawn_food():
    angle = random.uniform(0, 2 * math.pi)
    dist = random.uniform(0, WORLD_R * 0.95)
    return {"x": WORLD_CX + math.cos(angle) * dist, "y": WORLD_CY + math.sin(angle) * dist}


def build_state_str():
    global _last_state_str
    state = {
        "type": "state",
        "p": [
            {
                "i": p["id"],
                "n": p["name"],
                "s": int(p["score"]),
                "l": round(p["length"], 2),
                "w": round(min(MAX_RADIUS, BASE_RADIUS + p["score"] * WIDTH_GROWTH), 1),
                "b": 1 if (p["boost"] and p["score"] >= 1 and not p["is_dead"]) else 0,
                "d": 1 if p["is_dead"] else 0,
                "sg": [{"x": round(s["x"], 1), "y": round(s["y"], 1)} for s in p["segments"]]
            }
            for p in players.values()
        ],
        "f": [{"x": round(f["x"], 1), "y": round(f["y"], 1)} for f in food_items]
    }
    s = json.dumps(state, separators=(",", ":"))
    if s == _last_state_str:
        return None
    _last_state_str = s
    return s


async def send_json(ws, obj):
    try:
        await ws.send(json.dumps(obj, separators=(",", ":")))
    except ConnectionClosed:
        pass


async def broadcast_state(state_str):
    if not state_str or not players:
        return
    await asyncio.gather(
        *[ws.send(state_str) for ws in list(players.keys())],
        return_exceptions=True,
    )


async def handler(ws):
    global next_id, _last_state_str
    if len(players) >= MAX_PLAYERS:
        await send_json(ws, {"type": "error", "message": "Сервер заполнен"})
        await ws.close()
        return

    player_id = next_id
    next_id += 1

    sx, sy = spawn_position()
    players[ws] = {
        "id": player_id,
        "x": sx, "y": sy,
        "angle": random.uniform(0, 2 * math.pi),
        "name": f"Player{player_id}",
        "turn": 0,
        "boost": False,
        "score": 0,
        "length": START_LENGTH,
        "boost_tick": 0,
        "is_dead": False,
        "segments": [{"x": sx, "y": sy} for _ in range(int(START_LENGTH))]
    }
    _last_state_str = None
    log.info("Игрок %s подключился", player_id)

    await send_json(ws, {
        "type": "welcome",
        "id": player_id,
        "world": {"cx": WORLD_CX, "cy": WORLD_CY, "r": WORLD_R},
    })

    try:
        async for raw in ws:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            mtype = data.get("type")
            p = players.get(ws)
            if p is None: break

            if mtype == "join":
                name = (data.get("name") or "").strip()
                if name: p["name"] = name[:32]

            elif mtype == "input":
                if p["is_dead"]: continue
                if "turn" in data:
                    try:
                        t = int(data["turn"])
                        p["turn"] = -1 if t < 0 else (1 if t > 0 else 0)
                    except:
                        pass
                if "boost" in data:
                    p["boost"] = bool(data["boost"])

            elif mtype == "respawn":
                if p["is_dead"]:
                    sx, sy = spawn_position()
                    p["x"], p["y"] = sx, sy
                    p["angle"] = random.uniform(0, 2 * math.pi)
                    p["score"] = 0
                    p["length"] = START_LENGTH
                    p["boost"] = False
                    p["turn"] = 0
                    p["is_dead"] = False
                    p["segments"] = [{"x": sx, "y": sy} for _ in range(int(START_LENGTH))]
                    _last_state_str = None
                    log.info("Игрок %s возродился", p["id"])

    except ConnectionClosed:
        pass
    finally:
        removed = players.pop(ws, None)
        if removed:
            _last_state_str = None
            log.info("Игрок %s отключился", removed["id"])


def step_world():
    global food_items

    while len(food_items) < MAX_FOOD:
        food_items.append(spawn_food())

    if not players:
        return
    dt = TICK_INTERVAL

    for p in players.values():
        if p["is_dead"]:
            continue

        is_boosting = p["boost"] and (p["score"] >= 1)
        if is_boosting:
            p["boost_tick"] += 1
            if p["boost_tick"] >= 5:
                p["score"] = max(0, p["score"] - 1)
                p["length"] = max(START_LENGTH, p["length"] - 1.0)
                p["boost_tick"] = 0
        else:
            p["boost_tick"] = 0

        current_speed = SPEED * (BOOST_MULT if is_boosting else 1.0)

        if p["turn"]:
            p["angle"] += p["turn"] * TURN_SPEED * dt

        p["x"] += math.cos(p["angle"]) * current_speed
        p["y"] += math.sin(p["angle"]) * current_speed
        p["x"], p["y"] = clamp_to_circle(p["x"], p["y"])

        # Физика сегментов
        p["segments"][0] = {"x": p["x"], "y": p["y"]}
        for i in range(1, len(p["segments"])):
            prev_seg = p["segments"][i - 1]
            cur_seg = p["segments"][i]
            dx = prev_seg["x"] - cur_seg["x"]
            dy = prev_seg["y"] - cur_seg["y"]
            dist = math.hypot(dx, dy)

            if dist > SEGMENT_SPACING:
                cur_seg["x"] = prev_seg["x"] - (dx / dist) * SEGMENT_SPACING
                cur_seg["y"] = prev_seg["y"] - (dy / dist) * SEGMENT_SPACING

        # Синхронизация длины
        target_len = int(p["length"])
        while len(p["segments"]) < target_len:
            p["segments"].append({"x": p["segments"][-1]["x"], "y": p["segments"][-1]["y"]})
        while len(p["segments"]) > target_len:
            p["segments"].pop()

        # Поедание
        for f in list(food_items):
            dist = math.hypot(f["x"] - p["x"], f["y"] - p["y"])
            if dist < (HEAD_RADIUS + FOOD_RADIUS):
                p["score"] += 1
                p["length"] += 1.0
                food_items.remove(f)
                break

    # ПРОВЕРКА СМЕРТЕЙ (ТОЛЬКО ЧУЖИЕ ТЕЛА)
    for p_a in list(players.values()):
        if p_a["is_dead"]: continue

        head = p_a["segments"][0]
        dead = False

        for p_b in list(players.values()):
            if p_b["is_dead"]: continue
            if p_a["id"] == p_b["id"]: continue  # ИСПРАВЛЕНО: Пропускаем себя, смерть об себя отключена

            for i in range(len(p_b["segments"])):
                seg = p_b["segments"][i]
                dist = math.hypot(head["x"] - seg["x"], head["y"] - seg["y"])

                if dist < (BASE_RADIUS + p_b["score"] * WIDTH_GROWTH) * 0.9:
                    dead = True
                    break
            if dead: break

        if dead:
            p_a["is_dead"] = True
            loot_count = max(1, len(p_a["segments"]) // 2)
            for i in range(loot_count):
                idx = random.randint(0, len(p_a["segments"]) - 1)
                spawn_food_at(p_a["segments"][idx]["x"], p_a["segments"][idx]["y"])
            _last_state_str = None
            log.info("Игрок %s погиб", p_a["id"])


async def game_loop():
    while True:
        step_world()
        state_str = build_state_str()
        await broadcast_state(state_str)
        await asyncio.sleep(TICK_INTERVAL)


async def main():
    async with serve(handler, HOST, PORT):
        log.info("Сервер слушает ws://%s:%d", HOST, PORT)
        await game_loop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass