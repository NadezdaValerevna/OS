"""
Процесс 2: клиент для процесса 1, серверный клиент для процесса 3.
Получает X, вычисляет Y = sin(X) и отправляет пары.
"""
from __future__ import annotations

import math
import socket
import time
from typing import Tuple


HOST = "127.0.0.1"
PORT_FROM_P1 = 9990
PORT_TO_P3 = 9991
RETRY_DELAY = 0.5
RETRY_LIMIT = 100


def connect_with_retry(port: int) -> socket.socket:
    attempt = 0
    while True:
        try:
            sock = socket.create_connection((HOST, port))
            print(f"Process2: подключение к {HOST}:{port} установлено")
            return sock
        except OSError as exc:
            attempt += 1
            if attempt >= RETRY_LIMIT:
                raise RuntimeError(f"Process2: не удалось подключиться к порту {port}") from exc
            print(f"Process2: порт {port} недоступен, повтор через {RETRY_DELAY}s")
            time.sleep(RETRY_DELAY)


def main() -> None:
    with connect_with_retry(PORT_FROM_P1) as upstream, connect_with_retry(PORT_TO_P3) as downstream:
        buffer = b""
        finished = False
        while not finished:
            chunk = upstream.recv(1024)
            if not chunk:
                break
            buffer += chunk
            buffer, finished = _process_buffer(buffer, downstream)
        if not finished:
            downstream.sendall(b"END\n")
    print("Process2: работа завершена")


def _process_buffer(buffer: bytes, downstream: socket.socket) -> Tuple[bytes, bool]:
    while b"\n" in buffer:
        line, buffer = buffer.split(b"\n", 1)
        entry = line.decode("utf-8").strip()
        if not entry:
            continue
        if entry == "END":
            downstream.sendall(b"END\n")
            return buffer, True
        x_value = float(entry)
        y_value = math.sin(x_value)
        downstream.sendall(f"{x_value:.6f},{y_value:.6f}\n".encode("utf-8"))
    return buffer, False


if __name__ == "__main__":
    main()

