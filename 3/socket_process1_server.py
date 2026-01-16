"""
Процесс 1: сервер, генерирует значения X и отправляет их процессу 2.
"""
from __future__ import annotations

import socket
from typing import Iterator


HOST = "127.0.0.1"
PORT = 9990
START = -10.0
END = 10.0
STEP = 0.1


def generate_x_values() -> Iterator[float]:
    total = int(round((END - START) / STEP)) + 1
    for idx in range(total):
        yield START + idx * STEP


def main() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((HOST, PORT))
        server.listen(1)
        print(f"Process1: ожидание подключения на {HOST}:{PORT}")
        conn, addr = server.accept()
        with conn:
            print(f"Process1: клиент подключился {addr}")
            for x in generate_x_values():
                conn.sendall(f"{x:.6f}\n".encode("utf-8"))
            conn.sendall(b"END\n")
            print("Process1: все значения отправлены, соединение закрыто")


if __name__ == "__main__":
    main()
