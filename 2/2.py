import random
from dataclasses import dataclass
from typing import List, Tuple
import numpy as np
import math

@dataclass
class ProcessParams:
    cpu_mean: float
    cpu_std: float
    io_mean: float
    io_std: float

@dataclass
class ProcessStats:
    total_waiting: float = 0.0
    total_turnaround: float = 0.0
    bursts: int = 0

def sample_positive_normal(mu: float, sigma: float) -> float:
    if sigma <= 0:
        return max(mu, 0.0001)
    return max(np.random.normal(mu, sigma), 0.0001)

def simulate_scheduler(processes: List[ProcessParams], num_iterations: int,
                       policy: str = "FIFO", seed: int = 42) -> List[ProcessStats]:
    # seed both RNGs
    random.seed(seed)
    np.random.seed(seed)

    n = len(processes)
    stats = [ProcessStats() for _ in range(n)]

    current_time = 0.0
    bursts_done = 0

    # ready_events: список будущих готовностей (ready_time, pid, cpu_burst)
    # вначале все процессы готовы в t=0 — генерируем их первый CPU-burst
    ready_events: List[Tuple[float, int, float]] = []
    for pid in range(n):
        cpu_b = sample_positive_normal(processes[pid].cpu_mean, processes[pid].cpu_std)
        ready_events.append((0.0, pid, cpu_b))

    # сортируем события по времени (необязательно при инициализации, но полезно)
    ready_events.sort(key=lambda e: e[0])

    # ready_queue: очередь готовых процессов в порядке прихода
    # элементы: (pid, arrival_time, cpu_burst)
    ready_queue: List[Tuple[int, float, float]] = []

    while bursts_done < num_iterations:
        # перемещаем все события, готовые к current_time, в ready_queue (в порядке ready_time)
        while ready_events and ready_events[0][0] <= current_time:
            t_ready, pid_ready, cpu_b_ready = ready_events.pop(0)
            ready_queue.append((pid_ready, t_ready, cpu_b_ready))

        # если очередь пуста — прыгаем к ближайшему событию
        if not ready_queue:
            if not ready_events:
                # нет ни событий, ни готовых — завершаем
                break
            # прыгнуть к первому событию
            current_time = ready_events[0][0]
            # и перенести все события с этим временем (или меньшим) в очередь
            while ready_events and ready_events[0][0] <= current_time:
                t_ready, pid_ready, cpu_b_ready = ready_events.pop(0)
                ready_queue.append((pid_ready, t_ready, cpu_b_ready))

        # выбор процесса
        if policy == "FIFO":
            # Наиболее важное: FIFO обслуживает в порядке прихода -> pop(0)
            pid, arrival_time, cpu_burst = ready_queue.pop(0)
        elif policy == "SJF":
            # Выбираем среди готовых тот с минимальным cpu_burst
            idx = min(range(len(ready_queue)), key=lambda i: ready_queue[i][2])
            pid, arrival_time, cpu_burst = ready_queue.pop(idx)
        else:
            raise ValueError("Unknown policy: " + str(policy))

        # Если CPU освободился раньше прихода (теоретически arrival_time <= current_time)
        if current_time < arrival_time:
            current_time = arrival_time

        waiting = current_time - arrival_time
        finish_time = current_time + cpu_burst
        turnaround = waiting + cpu_burst

        stats[pid].total_waiting += waiting
        stats[pid].total_turnaround += turnaround
        stats[pid].bursts += 1
        bursts_done += 1

        current_time = finish_time

        # генерируем I/O и следующий CPU-burst заранее, и создаём событие готовности
        io_time = sample_positive_normal(processes[pid].io_mean, processes[pid].io_std)
        next_ready_time = current_time + io_time
        next_cpu_burst = sample_positive_normal(processes[pid].cpu_mean, processes[pid].cpu_std)

        # вставляем событие в ready_events, сохраняя упорядоченность по времени
        # (простая вставка в список; для больших N можно использовать heapq)
        inserted = False
        for i, ev in enumerate(ready_events):
            if next_ready_time < ev[0]:
                ready_events.insert(i, (next_ready_time, pid, next_cpu_burst))
                inserted = True
                break
        if not inserted:
            ready_events.append((next_ready_time, pid, next_cpu_burst))

    return stats

def main():
    print("Моделирование планировщиков процессов SJF и FIFO")
    print("="*80)

    num_processes = int(input("Введите количество процессов: "))
    num_iterations = int(input("Введите количество итераций планирования (>=1000): "))

    if num_iterations < 1000:
        print("Предупреждение: количество итераций должно быть >=1000. Установлено значение 1000.")
        num_iterations = 1000

    process_params = []

    print("\nВведите параметры для каждого процесса:")
    for i in range(num_processes):
        print(f"\nПроцесс {i}:")
        cpu_mean = float(input("  Математическое ожидание времени CPU: "))
        cpu_std = float(input("  Среднее квадратичное отклонение времени CPU: "))
        io_mean = float(input("  Математическое ожидание времени I/O: "))
        io_std = float(input("  Среднее квадратичное отклонение времени I/O: "))

        process_params.append(ProcessParams(cpu_mean, cpu_std, io_mean, io_std))

    print("\nЗапуск симуляции...")
    fifo_stats = simulate_scheduler(process_params, num_iterations, policy="FIFO", seed=42)
    sjf_stats = simulate_scheduler(process_params, num_iterations, policy="SJF", seed=42)

    print("\n" + "="*80)
    print("РЕЗУЛЬТАТЫ СИМУЛЯЦИИ ПЛАНИРОВЩИКОВ ПРОЦЕССОВ")
    print("="*80)

    # FIFO
    print("\n" + "="*80)
    print("ПЛАНИРОВЩИК: FIFO")
    print("="*80)
    print(f"{'ID процесса':<12} {'Среднее время выполнения':<30} {'Среднее время простоя':<30}")
    print("-"*80)

    for pid, st in enumerate(fifo_stats):
        avg_exec = st.total_turnaround / st.bursts if st.bursts else 0.0
        avg_wait = st.total_waiting / st.bursts if st.bursts else 0.0
        print(f"{pid:<12} {avg_exec:<30.4f} {avg_wait:<30.4f}")

    # SJF
    print("\n" + "="*80)
    print("ПЛАНИРОВЩИК: SJF")
    print("="*80)
    print(f"{'ID процесса':<12} {'Среднее время выполнения':<30} {'Среднее время простоя':<30}")
    print("-"*80)

    for pid, st in enumerate(sjf_stats):
        avg_exec = st.total_turnaround / st.bursts if st.bursts else 0.0
        avg_wait = st.total_waiting / st.bursts if st.bursts else 0.0
        print(f"{pid:<12} {avg_exec:<30.4f} {avg_wait:<30.4f}")

if __name__ == "__main__":
    main()
