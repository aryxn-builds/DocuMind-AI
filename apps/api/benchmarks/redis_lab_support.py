"""Own and clean up disposable loopback-only lab servers."""

import os
import socket
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import redis


def unused_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class LabServer:
    def __init__(self, command, directory: Path, ready, *, env=None):
        self.command = command
        self.directory = directory
        self.ready = ready
        self.env = env
        self.process = None

    def start(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / "server.log").open("ab") as log:
            self.process = subprocess.Popen(
                self.command,
                cwd=self.directory,
                env=self.env,
                stdout=log,
                stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        for _ in range(300):
            if self.process.poll() is not None:
                break
            if self.ready():
                return self
            time.sleep(0.05)
        self.stop()
        raise RuntimeError(f"Lab server failed to start. See {self.directory / 'server.log'}")

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


class LabRedis(LabServer):
    def __init__(self, directory: Path, *, executable=None, image=None, memory_bytes=16 * 1024**2):
        if bool(executable) == bool(image):
            raise ValueError("Provide a Redis executable or Docker image")
        port = unused_port()
        self.url = f"redis://127.0.0.1:{port}/0"
        self.client = redis.Redis.from_url(self.url, socket_timeout=0.2, socket_connect_timeout=0.2)
        self.container = f"documind-redis-lab-{uuid4().hex}" if image else None
        command = (
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "host",
                "--name",
                self.container,
                image,
                "redis-server",
            ]
            if image
            else [executable]
        )
        super().__init__(
            command
            + [
                "--bind",
                "127.0.0.1",
                "--protected-mode",
                "yes",
                "--port",
                str(port),
                "--save",
                "",
                "--appendonly",
                "no",
                "--maxmemory",
                str(memory_bytes),
                "--maxmemory-policy",
                "allkeys-lru",
            ],
            directory,
            self._ping,
        )

    def _ping(self):
        try:
            return self.client.ping()
        except redis.RedisError:
            return False

    def stop(self):
        if self.container and self.process and self.process.poll() is None:
            subprocess.run(
                ["docker", "stop", "--time", "2", self.container],
                check=False,
                timeout=10,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        super().stop()
