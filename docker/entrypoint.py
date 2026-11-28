#!/usr/bin/env python3
"""容器入口：在同一进程组内拉起 Node.js WAF 代理与三个 Python 协议代理。

一个镜像、一条 `docker run` 即可同时提供：
  :9998  Anthropic 协议
  :9999  OpenAI 协议
  :9996  Codex / OpenAI Responses + Web 管理端
  4000   仅容器内部使用（Node.js WAF 层）

可用 RUN_MODE 选择要启动的子集：all（默认）/ node,anthropic,openai,codex
"""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import urllib.error
import urllib.request

APP_DIR = "/app"
NODE_HEALTH_URL = os.getenv("NODE_PROXY_HEALTH_URL", "http://127.0.0.1:4000/health")
STARTUP_TIMEOUT = float(os.getenv("NODE_PROXY_STARTUP_TIMEOUT", "60"))
RESTART_DELAY = float(os.getenv("SUPERVISOR_RESTART_DELAY", "3"))
STOP_TIMEOUT = float(os.getenv("SUPERVISOR_STOP_TIMEOUT", "10"))
LOG_PREFIX = os.getenv("SUPERVISOR_LOG_PREFIX", "1") not in ("0", "false", "no")


def log(name: str, message: str) -> None:
    prefix = f"[{name}] " if LOG_PREFIX else ""
    sys.stdout.write(f"{prefix}{message}\n")
    sys.stdout.flush()


def build_services() -> list[dict]:
    raw_mode = os.getenv("RUN_MODE", "all").strip().lower()
    modes = {item.strip() for item in raw_mode.split(",") if item.strip()}
    if not modes or "all" in modes:
        modes = {"node", "anthropic", "openai", "codex"}

    services: list[dict] = []
    if "node" in modes:
        services.append(
            {
                "name": "node",
                "cmd": ["node", f"{APP_DIR}/node-proxy/server.mjs"],
                "env": {
                    "NODE_PROXY_PORT": os.getenv("NODE_PROXY_PORT", "4000"),
                    # WAF 层只在容器内可见，不对外暴露
                    "NODE_PROXY_HOST": os.getenv("NODE_PROXY_HOST", "127.0.0.1"),
                },
                "critical": True,
            }
        )
    if "anthropic" in modes:
        services.append(
            {
                "name": "anthropic",
                "cmd": [sys.executable, f"{APP_DIR}/anyrouter2anthropic.py"],
                "env": {"PORT": os.getenv("PORT", "9998"), "HOST": "0.0.0.0"},
                "critical": False,
            }
        )
    if "openai" in modes:
        services.append(
            {
                "name": "openai",
                "cmd": [sys.executable, f"{APP_DIR}/anyrouter2openai.py"],
                "env": {"OPENAI_PROXY_PORT": os.getenv("OPENAI_PROXY_PORT", "9999"), "HOST": "0.0.0.0"},
                "critical": False,
            }
        )
    if "codex" in modes:
        services.append(
            {
                "name": "codex",
                "cmd": [sys.executable, f"{APP_DIR}/codex_anyrouter_proxy.py"],
                "env": {"CODEX_PROXY_PORT": os.getenv("CODEX_PROXY_PORT", "9996"), "HOST": "0.0.0.0"},
                "critical": False,
            }
        )
    return services


class Supervisor:
    def __init__(self, services: list[dict]):
        self.services = services
        self.processes: dict[str, asyncio.subprocess.Process] = {}
        self.stop_event = asyncio.Event()
        self.exit_code = 0

    async def pump(self, name: str, stream: asyncio.StreamReader) -> None:
        while True:
            line = await stream.readline()
            if not line:
                return
            log(name, line.decode("utf-8", errors="replace").rstrip("\n"))

    async def start(self, service: dict) -> None:
        name = service["name"]
        env = {**os.environ, **service["env"]}
        log("supervisor", f"启动 {name}: {' '.join(service['cmd'])}")
        process = await asyncio.create_subprocess_exec(
            *service["cmd"],
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
            cwd=APP_DIR,
        )
        self.processes[name] = process
        assert process.stdout is not None
        asyncio.create_task(self.pump(name, process.stdout))

    async def wait_for_node(self) -> bool:
        if "node" not in {service["name"] for service in self.services}:
            return True

        deadline = asyncio.get_running_loop().time() + STARTUP_TIMEOUT
        while not self.stop_event.is_set():
            if asyncio.get_running_loop().time() > deadline:
                log("supervisor", f"等待 Node.js 代理就绪超时（{STARTUP_TIMEOUT:.0f}s），继续启动其它服务")
                return False
            try:
                with urllib.request.urlopen(NODE_HEALTH_URL, timeout=2) as response:
                    if response.status == 200:
                        log("supervisor", "Node.js 代理已就绪")
                        return True
            except (urllib.error.URLError, OSError, TimeoutError):
                pass
            await asyncio.sleep(0.5)
        return False

    async def restart_loop(self, service: dict) -> None:
        name = service["name"]
        while not self.stop_event.is_set():
            process = self.processes.get(name)
            if process is None:
                return
            return_code = await process.wait()
            if self.stop_event.is_set():
                return
            log("supervisor", f"{name} 退出（code={return_code}），{RESTART_DELAY:.0f}s 后重启")
            if service.get("critical") and return_code != 0:
                log("supervisor", f"{name} 是关键服务，容器退出")
                self.exit_code = return_code or 1
                self.stop_event.set()
                return
            await asyncio.sleep(RESTART_DELAY)
            if self.stop_event.is_set():
                return
            await self.start(service)

    async def run(self) -> int:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, self.stop_event.set)
            except NotImplementedError:
                pass

        node_service = next((s for s in self.services if s["name"] == "node"), None)
        others = [s for s in self.services if s["name"] != "node"]

        if node_service:
            await self.start(node_service)
            await self.wait_for_node()

        for service in others:
            if self.stop_event.is_set():
                break
            await self.start(service)

        if self.stop_event.is_set():
            await self.shutdown()
            return self.exit_code

        log("supervisor", "全部服务已启动：" + ", ".join(s["name"] for s in self.services))
        tasks = [asyncio.create_task(self.restart_loop(s)) for s in self.services]
        tasks.append(asyncio.create_task(self.stop_event.wait()))
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()

        await self.shutdown()
        return self.exit_code

    async def shutdown(self) -> None:
        log("supervisor", "收到退出信号，正在停止子进程...")
        for name, process in self.processes.items():
            if process.returncode is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
        deadline = asyncio.get_running_loop().time() + STOP_TIMEOUT
        for name, process in self.processes.items():
            if process.returncode is not None:
                continue
            try:
                await asyncio.wait_for(process.wait(), timeout=max(0.1, deadline - asyncio.get_running_loop().time()))
            except asyncio.TimeoutError:
                log("supervisor", f"{name} 未在 {STOP_TIMEOUT:.0f}s 内退出，强制结束")
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        log("supervisor", "已退出")


def main() -> int:
    services = build_services()
    if not services:
        sys.stderr.write(f"RUN_MODE={os.getenv('RUN_MODE')} 没有匹配任何服务\n")
        return 1
    return asyncio.run(Supervisor(services).run())


if __name__ == "__main__":
    sys.exit(main())
