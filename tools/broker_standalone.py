"""独立 amqtt broker 进程（e2e 联调用）。

用法：python broker_standalone.py [port]
"""
import asyncio
import sys

from amqtt.broker import Broker


async def main() -> None:
    port = sys.argv[1] if len(sys.argv) > 1 else "18830"
    config = {
        "listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{port}"}},
        "auth": {"allow-anonymous": True},
        "topic-check": {"enabled": False},
    }
    broker = Broker(config)
    await broker.start()
    print(f"[broker] listening 127.0.0.1:{port}", flush=True)
    try:
        await asyncio.Event().wait()  # run forever
    finally:
        await broker.shutdown()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
