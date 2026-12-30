# Author: Lukas Hess (hess@spsejecna.cz), SPSE Jecna – school project PV, 2026
"""Console application: runs the parallel schedule search in processes, handles logs and output."""
import logging
import multiprocessing as mp
import os
import queue
import signal
import sys
import threading
import time

import solver
from config import Config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # project folder
STATES = ["waiting", "working", "paused", "done", "stopped"]
WAITING, WORKING, PAUSED, DONE, STOPPED = 0, 1, 2, 3, 4
HELP = """Commands:
  load <file>   loads a configuration (JSON), used by the next start/restart
  start         starts the computation with the loaded configuration
  status        state of the computation and of each process
  pause         pauses the computation
  resume        resumes a paused computation
  restart       stops the computation, reloads the configuration file and starts again
  show [i]      prints the i-th saved solution (default 1)
  why           explains why no schedule exists (after a complete run with no solution)
  help          this help
  quit          quits the application immediately, including all processes"""


class FsyncHandler(logging.FileHandler):
    """Log handler that forces every record to be physically written to disk."""

    def emit(self, record):
        super().emit(record)  # writes the line and flushes it, but only into the OS buffer
        os.fsync(self.stream.fileno())  # the OS writes it to disk => it survives even a system crash


def setup_log(name, file):
    """Creates a logger that writes into a file (each process creates its own)."""
    log = logging.getLogger(name)
    for handler in log.handlers:
        handler.close()  # closes the file from the previous run
    log.handlers.clear()
    log.propagate = False
    log.setLevel(logging.INFO)
    handler = FsyncHandler(file, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(processName)s pid=%(process)d %(levelname)s %(message)s"))
    log.addHandler(handler)
    return log


def table(cfg, schedule):
    """A schedule as a table that doctors can read: day | day shift | night shift."""
    lines = []
    for day in range(cfg.days):
        day_shift = ", ".join(schedule[2 * day]) or "-"
        night_shift = ", ".join(schedule[2 * day + 1]) or "-"
        lines.append(f"{day + 1:>3}. {cfg.day_name(day)} | day: {day_shift:<30} | night: {night_shift}")
    points = sum(rule.points(cfg, schedule) for rule in cfg.rules)
    if points > 0:
        lines.append(f"     fulfilled preferences: {points} shifts")
    return "\n".join(lines)


class Shared:
    """Everything the main process shares with the workers: queues, events and shared memory."""

    def __init__(self, processes):
        self.tasks = mp.Queue()  # tasks (schedule prefixes) for the workers
        self.results = mp.Queue()  # solutions that should be saved
        self.running = mp.Event()  # set = computing, cleared = paused
        self.running.set()
        self.stop = mp.Event()  # set = everyone stops (limit, timeout, restart)
        self.total = mp.Value("q", 0)  # number of all solutions, has its own lock
        # Worker state for the status command. Each worker writes only to its own index => no lock needed.
        self.state = mp.Array("i", processes, lock=False)
        self.task = mp.Array("q", processes, lock=False)
        self.tasks_done = mp.Array("q", processes, lock=False)
        self.nodes = mp.Array("q", processes, lock=False)
        self.solutions = mp.Array("q", processes, lock=False)


def start_worker(number, cfg, folder, shared):
    """Entry point of a process. It must be a module-level function, otherwise it does not work on Windows."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C is handled by the main process only
    log = setup_log(f"worker{number}", os.path.join(folder, f"worker_{number}.log"))
    Worker(number, cfg, shared, log).run()


class Worker:
    """A computing process: takes tasks from the queue and searches them depth-first."""

    def __init__(self, number, cfg, shared, log):
        self.number = number  # worker number = its index in the shared arrays
        self.cfg = cfg
        self.shared = shared
        self.log = log
        self.nodes = 0

    def run(self):
        self.log.info("start")
        try:
            while not self.shared.stop.is_set():
                task = self.shared.tasks.get()
                if task is None:
                    break  # sentinel: no more tasks
                self.process(*task)
            self.finish(STOPPED if self.shared.stop.is_set() else DONE)
        except solver.Stopped:
            self.finish(STOPPED)
        except Exception:
            self.log.exception("error in worker")
            self.finish(STOPPED)

    def finish(self, state):
        self.shared.state[self.number] = state
        self.shared.nodes[self.number] = self.nodes
        self.log.info(f"end: {STATES[state]}")

    def process(self, number, prefix):
        self.shared.state[self.number] = WORKING
        self.shared.task[self.number] = number
        self.log.info(f"task {number} starts, prefix {prefix}")
        before = self.shared.solutions[self.number]
        for schedule in solver.search(self.cfg, prefix, self.check):
            self.count(schedule)
        self.shared.tasks_done[self.number] += 1
        self.log.info(f"task {number} done, found {self.shared.solutions[self.number] - before} solutions")

    def count(self, schedule):
        """Adds the solution to the shared total and sends it to be saved if needed."""
        limit = self.cfg.mode == "limit"
        with self.shared.total.get_lock():  # lock: two processes must not get the same order number
            if limit and self.shared.total.value >= self.cfg.n:
                raise solver.Stopped  # another process has already reached the limit
            self.shared.total.value += 1
            order = self.shared.total.value
        self.shared.solutions[self.number] += 1
        if order <= self.cfg.save_max:
            self.shared.results.put(schedule)
        if limit and order == self.cfg.n:
            self.shared.stop.set()

    def check(self):
        """Called for every combination tried (= node of the tree); once every 1000 nodes it handles pause and stop."""
        self.nodes += 1
        if self.nodes % 1000 != 0:
            return
        self.shared.nodes[self.number] = self.nodes
        if not self.shared.running.is_set():
            self.wait()
        if self.shared.stop.is_set():
            raise solver.Stopped

    def wait(self):
        """Pause: waits until the running event is set again (or stop comes)."""
        self.shared.state[self.number] = PAUSED
        self.log.info("paused")
        while not self.shared.running.wait(0.2):
            if self.shared.stop.is_set():
                return
        self.shared.state[self.number] = WORKING
        self.log.info("resumed")


class Run:
    """One computation: processes, shared data and a thread that collects the results."""
    counter = 0  # counts runs, so that each one gets its own folder

    def __init__(self, cfg, output=print):
        Run.counter += 1
        self.cfg = cfg
        self.output = output
        name = time.strftime("%Y%m%d_%H%M%S") + f"_{os.getpid()}_{Run.counter}"
        self.folder = os.path.join(ROOT, "output", name)
        os.makedirs(self.folder)
        self.log = setup_log("main", os.path.join(self.folder, "main.log"))
        self.shared = Shared(cfg.processes)
        self.processes = []
        self.solutions = []  # saved solutions (at most save_max)
        self.time = 0.0  # computation time without pauses
        self.task_count = 0
        self.finished = False
        self.complete = False
        self.reason = ""  # why the computation ended early

    def start(self):
        tasks = solver.split(self.cfg, self.cfg.processes * 8)
        self.task_count = len(tasks)
        for number, prefix in enumerate(tasks):
            self.shared.tasks.put((number, prefix))
        for _ in range(self.cfg.processes):
            self.shared.tasks.put(None)  # a sentinel for each process
        self.shared.tasks.cancel_join_thread()  # on exit, do not wait for tasks nobody picked up
        self.log.info(f"start: mode {self.cfg.mode}, processes {self.cfg.processes}, tasks {self.task_count}")
        for number in range(self.cfg.processes):
            p = mp.Process(target=start_worker, args=(number, self.cfg, self.folder, self.shared),
                           name=f"worker{number}", daemon=True)
            p.start()
            self.processes.append(p)
        self.collector = threading.Thread(target=self.collect, daemon=True)
        self.collector.start()
        self.output(f"Computation started: {self.cfg.processes} processes, {self.task_count} tasks, output in {self.folder}")

    def collect(self):
        """Thread of the main process: saves solutions, watches the time and notices the end."""
        with open(os.path.join(self.folder, "solutions.txt"), "w", encoding="utf-8") as file:
            last = time.monotonic()
            while True:
                try:
                    self.save(file, self.shared.results.get(timeout=0.2))
                except queue.Empty:
                    if not self.any_alive():
                        break
                last = self.watch_time(last)
            self.save_rest(file)
        self.finish()

    def any_alive(self):
        for p in self.processes:
            if p.is_alive():
                return True
        return False

    def watch_time(self, last):
        """Adds the elapsed time (except pauses) and stops the computation after the timeout."""
        now = time.monotonic()
        if self.shared.running.is_set():
            self.time += now - last
        if self.cfg.mode == "timeout" and self.time >= self.cfg.timeout and not self.shared.stop.is_set():
            self.reason = "timeout expired"
            self.log.info(self.reason)
            self.shared.stop.set()
        return now

    def save(self, file, schedule):
        """Saves a solution into memory (for the show command) and into solutions.txt."""
        self.solutions.append(schedule)
        file.write(f"Solution {len(self.solutions)}\n{table(self.cfg, schedule)}\n\n")

    def save_rest(self, file):
        """Saves the solutions the workers sent just before they ended."""
        while True:
            try:
                self.save(file, self.shared.results.get_nowait())
            except queue.Empty:
                return

    def finish(self):
        self.complete = self.tasks_done() == self.task_count
        self.finished = True
        with open(os.path.join(self.folder, "summary.txt"), "w", encoding="utf-8") as f:
            f.write(self.summary() + "\n")
        self.log.info(self.summary())
        self.output(f"\n{self.summary()}\nResults: {self.folder}")

    def solution_count(self):
        return self.shared.total.value

    def tasks_done(self):
        return sum(self.shared.tasks_done)

    def completeness(self):
        """Is the result complete? 0 solutions after a timeout does not prove that no schedule exists."""
        if not self.finished:
            return "the computation is still running"
        if self.complete:
            return "COMPLETE result – every possibility was searched"
        if self.cfg.mode == "limit" and self.solution_count() >= self.cfg.n:
            return f"INCOMPLETE result – limit of {self.cfg.n} solutions reached"
        return f"INCOMPLETE result – {self.reason or 'interrupted'}"

    def summary(self):
        return (f"Found {self.solution_count()} solutions (saved {len(self.solutions)}), "
                f"computation time {self.time:.1f} s, tasks done {self.tasks_done()}/{self.task_count}. "
                f"{self.completeness()}.")

    def print_status(self):
        if not self.shared.running.is_set() and not self.finished:
            self.output("PAUSED")
        self.output(self.summary())
        for i in range(self.cfg.processes):
            self.output(f"  worker {i}: {STATES[self.shared.state[i]]:<8} task {self.shared.task[i]:>4}, "
                        f"tasks done {self.shared.tasks_done[i]:>4}, nodes {self.shared.nodes[i]:>10}, "
                        f"solutions {self.shared.solutions[i]}")

    def pause(self):
        self.shared.running.clear()  # workers see the cleared event and start waiting
        self.log.info("paused")

    def resume(self):
        self.shared.running.set()
        self.log.info("resumed")

    def stop(self):
        """Controlled stop (for restart): processes finish their step and end on their own.
        We do not kill them right away, because killing a process while it uses a queue can break the queue."""
        self.reason = self.reason or "interrupted by the user"
        self.shared.stop.set()
        self.shared.running.set()  # so that paused processes do not keep waiting
        for p in self.processes:
            p.join(timeout=5)
            if p.is_alive():
                p.terminate()  # safety net in case a process does not respond
        self.collector.join(timeout=5)


class Timer:
    """For the why command: stops the search when the time limit runs out."""

    def __init__(self, seconds):
        self.end = time.monotonic() + seconds

    def check(self):
        if time.monotonic() > self.end:
            raise solver.Stopped


def try_without(arguments):
    """For the why command (runs in a Pool): does a schedule exist without the rule at the given index?
    Returns True / False, or None when the time ran out."""
    cfg, index = arguments
    cfg = cfg.without_rule(index)
    if len(solver.missing_doctors(cfg)) > 0:
        return False
    try:
        first = next(solver.search(cfg, [], Timer(cfg.why_timeout).check), None)
    except solver.Stopped:
        return None
    return first is not None


class App:
    """Console control: reads commands and passes them on to the computation."""

    def __init__(self):
        self.file = None
        self.cfg = None
        self.run = None
        self.commands = {"load": self.load, "start": self.start, "status": self.status, "pause": self.pause,
                         "resume": self.resume, "restart": self.restart, "show": self.show,
                         "why": self.why, "help": self.help, "quit": self.quit}

    def main(self, arguments):
        print("Doctor shift scheduling – school project PV")
        print(HELP)
        if arguments:
            self.execute(["load", arguments[0]])
        while True:
            self.execute(self.read())

    def read(self):
        try:
            return input("> ").split()
        except (EOFError, KeyboardInterrupt):
            return ["quit"]

    def execute(self, words):
        if len(words) == 0:
            return
        command = self.commands.get(words[0], self.help)  # unknown command => help
        try:
            command(words[1:])
        except (ValueError, OSError) as e:
            print(f"Error: {e}")

    def has_run(self):
        if self.run is None:
            print("No computation has run yet (use start).")
            return False
        return True

    def load(self, arguments):
        if len(arguments) == 0:
            print("Usage: load <file>")
            return
        self.cfg = Config.from_file(arguments[0])
        self.file = arguments[0]
        print(f"Loaded configuration {self.file}: {len(self.cfg.names)} doctors, {self.cfg.days} days, "
              f"{len(self.cfg.rules)} rules, mode {self.cfg.mode}.")

    def start(self, arguments):
        if self.run is not None and not self.run.finished:
            print("The computation is already running (use restart).")
        elif self.cfg is None:
            print("Load a configuration first: load <file>")
        else:
            self.run = Run(self.cfg)
            self.run.start()

    def status(self, arguments):
        if self.has_run():
            self.run.print_status()

    def pause(self, arguments):
        if self.has_run():
            self.run.pause()
            print("Computation paused.")

    def resume(self, arguments):
        if self.has_run():
            self.run.resume()
            print("Computation resumed.")

    def restart(self, arguments):
        if not self.has_run():
            return
        if self.file:
            self.cfg = Config.from_file(self.file)  # on an error the old computation keeps running
        self.run.stop()
        self.run = Run(self.cfg)
        self.run.start()

    def show(self, arguments):
        if not self.has_run():
            return
        i = int(arguments[0]) if arguments else 1
        if 1 <= i <= len(self.run.solutions):
            print(f"Solution {i}:\n{table(self.run.cfg, self.run.solutions[i - 1])}")
        else:
            print(f"{len(self.run.solutions)} solutions are saved.")

    def why(self, arguments):
        """Something extra: explains why no schedule exists."""
        run = self.run
        if run is None or not run.complete or run.solution_count() > 0:
            print("The explanation only makes sense after a COMPLETE run that found no schedule.")
            return
        cfg = run.cfg
        for day, available, needed in solver.missing_doctors(cfg):
            print(f"Day {day + 1} ({cfg.day_name(day)}): only {len(available)} doctors available "
                  f"({', '.join(available) or 'nobody'}), {needed} needed.")
        print(f"Trying to leave out the rules one by one (at most {cfg.why_timeout} s per rule)...")
        with mp.Pool(cfg.processes) as pool:
            results = pool.map(try_without, [(cfg, i) for i in range(len(cfg.rules))])
        for rule, result in zip(cfg.rules, results):
            if result is True:
                print(f"  Without rule {rule.description} a schedule EXISTS => this rule prevents a solution.")
            elif result is None:
                print(f"  Without rule {rule.description}: undecided (time ran out).")
        if True not in results:
            print("No single rule causes it on its own: the problem is a combination of rules or the staffing.")

    def help(self, arguments):
        print(HELP)

    def quit(self, arguments):
        """Quits the application immediately, including all processes."""
        if self.run is not None:
            self.run.log.info("application quit")
            for p in self.run.processes:
                p.terminate()
        sys.stdout.flush()  # os._exit does not flush the output buffer, so do it by hand
        os._exit(0)


if __name__ == "__main__":  # needed on Windows: processes are started by importing this file
    App().main(sys.argv[1:])
