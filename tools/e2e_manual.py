"""全链路 e2e 联调脚本 v2：三个独立进程（broker/cloud/edge）+ 大屏 API 验证。

用法：.venv64/Scripts/python.exe -X utf8 tools/e2e_manual.py
"""
import datetime
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

BROKER_PORT = "18830"
BOARD_PORT = "8301"


def wait_port(port: int, timeout: float = 10.0, path: str = "/") -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=1)
            return True
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    return False


def wait_tcp(port: int, timeout: float = 10.0) -> bool:
    import socket
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            s = socket.create_connection(("127.0.0.1", int(port)), timeout=1)
            s.close()
            return True
        except OSError:
            time.sleep(0.2)
    return False


def main() -> None:
    # 1. broker 独立进程
    broker_py = os.path.join(ROOT, "tools", "broker_standalone.py")
    broker = subprocess.Popen(
        [PY, "-X", "utf8", broker_py, BROKER_PORT],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", cwd=ROOT)
    assert wait_tcp(int(BROKER_PORT)), "broker 没起来"
    print(f"[broker] up :{BROKER_PORT} (pid {broker.pid})")

    # 2. cloud 独立进程
    env = dict(os.environ, SF_BROKER_PORT=BROKER_PORT, SF_BOARD_PORT=BOARD_PORT,
               PYTHONIOENCODING="utf-8")
    cloud = subprocess.Popen(
        [PY, "-X", "utf8", "-m", "cloud.main"], env=env, cwd=ROOT,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8")
    assert wait_port(int(BOARD_PORT), path="/api/health"), "cloud/board 没起来"
    print(f"[cloud] up :{BOARD_PORT} (pid {cloud.pid})")

    # 3. edge 回放 100 帧（60 检测 + 40 空帧）
    sys.path.insert(0, ROOT)
    from edge.mqtt_bus import Bus

    bus = Bus(site="testbed", sensor_id="eo-ir-01", port=int(BROKER_PORT))
    received: dict[str, int] = {}

    def on_msg(client, userdata, msg):
        try:
            p = json.loads(msg.payload.decode())
            received[p["type"]] = received.get(p["type"], 0) + 1
        except Exception:  # noqa: BLE001
            pass

    bus.subscribe("sf/testbed/cloud/#", on_msg)
    for i in range(100):
        x, y = 100 + i * 3.0, 200 + i * 1.5
        t = datetime.datetime(2026, 1, 1, 0, 0, 0, tzinfo=datetime.UTC) + \
            datetime.timedelta(seconds=i / 25)
        ts = t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"
        dets = [{"track_id": "1", "bbox": [x - 6, y - 5, 12, 10], "cls": "uav",
                 "conf": 0.9, "tracker_status": "confirmed"}] if i < 60 else []
        bus.publish_detect(frame_id=i, frame_ts=ts, detections=dets)
        time.sleep(1 / 25 / 4)  # 4x 回放
    time.sleep(2)
    print(f"[edge] sent 100 frames; received: {received}")
    bus.close()

    # 4. 大屏 API
    try:
        sit = json.load(urllib.request.urlopen(
            f"http://127.0.0.1:{BOARD_PORT}/api/situation"))
        print("[board] situation:", json.dumps(sit, ensure_ascii=False)[:400])
        al = json.load(urllib.request.urlopen(
            f"http://127.0.0.1:{BOARD_PORT}/api/alerts"))
        print("[board] alerts n =", len(al),
              (al[-1]["level"] if al else "none"))
    except Exception as e:  # noqa: BLE001
        print(f"[board] API FAILED: {type(e).__name__}: {e}")

    # 5. 清理 + cloud 日志
    cloud.terminate()
    broker.terminate()
    try:
        out, _ = cloud.communicate(timeout=8)
        print("[cloud log] tail:")
        for line in (out or "").splitlines()[-12:]:
            print("   ", line)
    except subprocess.TimeoutExpired:
        cloud.kill()
    try:
        broker.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        broker.kill()


if __name__ == "__main__":
    main()
