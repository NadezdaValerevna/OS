"""
Процесс 3: сервер, принимает пары (X, Y) и строит график sin(x).
"""
from __future__ import annotations

import socket
from typing import List, Tuple

import matplotlib.pyplot as plt


HOST = "127.0.0.1"
PORT = 9991


def main() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((HOST, PORT))
        server.listen(1)
        print(f"Process3: ожидание подключения на {HOST}:{PORT}")
        conn, addr = server.accept()
        with conn:
            print(f"Process3: клиент {addr} подключился")
            xs: List[float] = []
            ys: List[float] = []
            buffer = b""
            finished = False
            while not finished:
                chunk = conn.recv(1024)
                if not chunk:
                    break
                buffer += chunk
                buffer, finished = _collect_points(buffer, xs, ys)
            if not finished:
                _collect_points(buffer + b"\n", xs, ys)
    _show_plot(xs, ys)


def _collect_points(buffer: bytes, xs: List[float], ys: List[float]) -> Tuple[bytes, bool]:
    while b"\n" in buffer:
        line, buffer = buffer.split(b"\n", 1)
        entry = line.decode("utf-8").strip()
        if not entry:
            continue
        if entry == "END":
            return buffer, True
        x_str, y_str = entry.split(",")
        xs.append(float(x_str))
        ys.append(float(y_str))
    return buffer, False


def _show_plot(xs: List[float], ys: List[float]) -> None:
    if not xs:
        print("Process3: не получены данные для построения графика")
        return
    plt.figure(figsize=(8, 4))
    plt.plot(xs, ys, label="y = sin(x)")
    plt.title("График функции y = sin(x)")
    plt.xlabel("x")
    plt.ylabel("y")
    plt.grid(True)
    plt.legend()
    plt.tight_layout()
    print("Process3: закрыть окно графика для завершения программы")
    plt.show()


if __name__ == "__main__":
    main()

