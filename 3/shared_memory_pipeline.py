"""
Конвейер из трёх процессов использует общую память (multiprocessing.Array)
для построения графика y = sin(x) без сохранения в файл.
"""
from __future__ import annotations

import math
from multiprocessing import Array, Event, Process, set_start_method
from typing import Sequence

import matplotlib.pyplot as plt


START = -10.0
END = 10.0
STEP = 0.1


def num_points() -> int:
    return int(round((END - START) / STEP)) + 1


def process1_generator(x_array: Array, ready_event: Event) -> None:
    for idx in range(num_points()):
        x_array[idx] = START + idx * STEP
    ready_event.set()


def process2_calculator(x_array: Array, y_array: Array, ready_in: Event, ready_out: Event) -> None:
    ready_in.wait()
    for idx in range(num_points()):
        y_array[idx] = math.sin(x_array[idx])
    ready_out.set()


def process3_plotter(x_array: Array, y_array: Array, ready_event: Event) -> None:
    ready_event.wait()
    xs = _array_to_list(x_array)
    ys = _array_to_list(y_array)
    _show_plot(xs, ys)


def _array_to_list(array: Array) -> Sequence[float]:
    return [array[idx] for idx in range(num_points())]


def _show_plot(xs: Sequence[float], ys: Sequence[float]) -> None:
    plt.figure(figsize=(8, 4))
    plt.plot(xs, ys, label="y = sin(x)")
    plt.title("График функции y = sin(x) (общая память)")
    plt.xlabel("x")
    plt.ylabel("y")
    plt.grid(True)
    plt.legend()
    plt.tight_layout()
    print("Shared memory: закройте окно графика для завершения программы")
    plt.show()


def main() -> None:
    set_start_method("spawn", force=True)

    total = num_points()
    x_array = Array("d", total, lock=True)
    y_array = Array("d", total, lock=True)

    x_ready = Event()
    y_ready = Event()

    plotter = Process(target=process3_plotter, args=(x_array, y_array, y_ready), name="Plotter")
    calculator = Process(
        target=process2_calculator, args=(x_array, y_array, x_ready, y_ready), name="Calculator"
    )
    generator = Process(target=process1_generator, args=(x_array, x_ready), name="Generator")

    plotter.start()
    calculator.start()
    generator.start()

    generator.join()
    calculator.join()
    plotter.join()


if __name__ == "__main__":
    main()
