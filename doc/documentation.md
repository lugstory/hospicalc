# Doctor Shift Scheduling – Documentation

| | |
|---|---|
| Project name | Doctor shift scheduling in a hospital |
| Author | Lukas Hess |
| Contact | hess@spsejecna.cz |
| School | SPSE Jecna |
| Date | December 2026 |
| Type | School project |

## 1. Requirements

Summary of the functional requirements:

| ID | Requirement | Where it is met |
|---|---|---|
| F1 | Find valid schedules of 12h day/night shifts | `solver.search`, classes in `rules.py` |
| F2 | Universal: any number of doctors, days, qualifications, rules | JSON configuration, class `Config` |
| F3 | Real parallel computation | `multiprocessing` processes, class `Worker` |
| F4 | Modes NO LIMIT / LIMIT N / TIMEOUT X | `mode` = `all` / `limit` / `timeout` |
| F5 | Inputs and settings given before the computation, which only starts on request | commands `load`, `start` |
| F6 | Interactive control even during the computation: start, status, pause, resume, restart, quit | class `App` |
| F7 | Record of the activity for later analysis, even after an OS crash | logs with `fsync` |
| F8 | No work done twice, no deadlocks | non-overlapping tasks, no endless waiting |
| F9 | Something extra | the `why` command – explains why no schedule exists |

```mermaid
flowchart LR
  U((User)) --> A[Load configuration]
  U --> B[Start computation]
  U --> C[Show status]
  U --> D[Pause / resume]
  U --> E[Restart]
  U --> F[Show solution]
  U --> G[Explain why there is no solution]
  U --> H[Quit application]
```

## 2. Architecture

| File | Responsibility |
|---|---|
| `src/config.py` | class `Config`: loading JSON, default values, error checks, turning days into numbers, creating slots |
| `src/rules.py` | class `Rule` and 9 small subclasses, one for each rule type, plus the factory `create` |
| `src/solver.py` | backtracking (generator `search`), checking the rules (`is_valid`), splitting the work (`split`), quick availability check |
| `src/main.py` | `App` (console), `Run` (one computation), `Worker` (process), `Shared` (synchronization primitives), logs, output, the `why` command |

```mermaid
classDiagram
  class App {
    commands: dict
    main()
    load() start() status()
    pause() resume() restart()
    show() why() quit()
  }
  class Run {
    shared: Shared
    processes: list
    start()
    collect() thread
    pause() resume()
    stop()
  }
  class Shared {
    tasks: Queue
    results: Queue
    running: Event
    stop: Event
    total: Value
    state, task, tasks_done, nodes, solutions: Array
  }
  class Worker {
    run()
    process()
    count()
    check()
  }
  class Config {
    from_file()$
    expand_days()
    without_rule()
  }
  class Rule {
    applies()
    check()
    ok()
  }
  App --> Run
  App --> Config
  Run --> Shared
  Run ..> Worker : starts in processes
  Worker --> Shared
  Config --> Rule
  Rule <|-- Cannot
  Rule <|-- NotTogether
  Rule <|-- OnlyWith
  Rule <|-- Qualification
  Rule <|-- NoDayAfterNight
  Rule <|-- MaxInARow
  Rule <|-- ShiftCount
  ShiftCount <|-- Max
  ShiftCount <|-- Min
  Rule <|-- Preference
```

### Design patterns used
- **Factory:** `rules.create(data, cfg)` creates an object of the right class according to the `type` key. `Config.from_file()` creates a configuration from a file.
- **Polymorphism / strategy:** every rule type is its own class with its own `ok()` method. The solver calls the same method on all rules and does not care which type it is. A new rule type = a new small class + one line in the `TYPES` dictionary.
- **Template method:** `Rule.check()` finds out whether the rule applies to the last slot and only then calls `ok()`. `Min` overrides the whole `check()`, because it is checked in every step.
- **Commands in a dictionary:** `App.commands` maps the command text to a method, so there is no long `if/elif` chain.

### Schedule representation
A schedule is a list of **slots** in the order D1, N1, D2, N2, … Slot `i` is day `i // 2` and shift `"DN"[i % 2]`. Each slot holds a tuple of doctor names. All combinations (`itertools.combinations`) of the required number of doctors are tried for each slot. Combinations (not permutations) make sure the same schedule is never found twice.

### Algorithm
Backtracking: a slot is filled in and `solver.is_valid` checks the fixed rule and all the rules from the configuration. If the schedule can still be valid, the next slot follows, otherwise the whole branch is dropped (pruning). The minimum number of shifts (`Min`) is watched all the time: a branch is dropped as soon as a doctor can no longer reach the minimum.

### Parallel processing and synchronization
- **Processes, not threads.** In Python the GIL lets only one thread run Python code at a time. Physical parallelism therefore comes only from processes (`multiprocessing.Process`).
- **Splitting the work:** the main process expands the tree breadth-first until it has at least `processes × 8` prefixes. Each prefix is one task. The prefixes do not overlap and together cover the whole tree, so no work is done twice and nothing is skipped (verified by a test). Having more tasks than processes balances the load: a faster process simply takes the next task.
- **Synchronization primitives** (all of them are together in the `Shared` class, which every process receives):

| Primitive | What for | Why this one |
|---|---|---|
| `Queue tasks` | handing out tasks, at the end a `None` sentinel for each process | a safe queue between processes, each task goes to exactly one process |
| `Queue results` | sending solutions to the main process to be saved | only the first `save_max` solutions are sent, so the main process is not a bottleneck |
| `Event running` | pause (clear) and resume (set) | processes wait on it without using the CPU |
| `Event stop` | stopping (limit, timeout, restart) | a simple flag that all processes can see |
| `Value total` (with a lock) | shared number of solutions | the lock makes sure LIMIT N returns exactly N |
| `Array state, task, tasks_done, nodes, solutions` (no lock) | state of each process for the `status` command | each process writes only to its own index, so no lock is needed |

- **No deadlocks:** waiting for results, a pause or the end of a process has a timeout (`get(timeout=0.2)`, `wait(0.2)`, `join(timeout=5)`). Workers wait for a task without a timeout, but the queue always ends with one `None` for each process, so nobody waits forever. Processes check pause and stop every 1000 nodes (a node = one combination tried) and they are `daemon` processes.
- **Restart** does not kill processes by force (`terminate` while a process works with a queue can break the queue). It sets `stop`, waits for the processes and creates brand new queues and events. `quit`, on the other hand, ends the processes immediately (`terminate`, `os._exit`).
- **Windows (spawn):** the console is under `if __name__ == "__main__"`, the process entry point `start_worker` is a module-level function, and the configuration and `Shared` are passed to the process as arguments. Every process sets up its own logging.

## 3. Application flow

```mermaid
sequenceDiagram
  actor U as User
  participant A as Console (main thread)
  participant C as Collector (thread)
  participant W as Workers (processes)
  U->>A: load config.json
  U->>A: start
  A->>A: split() → tasks into the queue
  A->>W: start processes
  A->>C: start thread
  loop while there are tasks
    W->>W: tasks.get(), search()
    W-->>C: results.put(solution)
    C->>C: write to solutions.txt, watch the timeout
  end
  U->>A: pause
  A->>W: running.clear()
  U->>A: resume
  A->>W: running.set()
  W-->>C: processes end
  C->>U: summary (COMPLETE / INCOMPLETE)
```

```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> Running: start
  Running --> Paused: pause
  Paused --> Running: resume
  Running --> Finished: all searched / limit / timeout
  Running --> Running: restart
  Paused --> Running: restart
  Finished --> Running: start / restart
  Idle --> [*]: quit
  Running --> [*]: quit
  Paused --> [*]: quit
  Finished --> [*]: quit
```

At the end a summary is printed: the number of solutions, the time and above all the **completeness**. The result is COMPLETE only if all tasks were finished. A result after a limit or a timeout is INCOMPLETE, so 0 solutions after a timeout does not prove that no schedule exists.

## 4. Configuration

A JSON file (UTF-8). It can be edited in any text editor. An unknown key is reported as an error, so a typo cannot change the result unnoticed. Your own remarks can be written under the key `"note"`.

| Key | Default | Meaning |
|---|---|---|
| `days` | required | length of the plan in days (≥ 1) |
| `first_day` | `"Mo"` | weekday of the first day: `Mo Tu We Th Fr Sa Su` |
| `processes` | number of cores | number of computing processes |
| `mode` | `"all"` | `all` = all solutions, `limit` = at most `n` solutions, `timeout` = at most `timeout` seconds |
| `n` | 1 | the limit on the number of solutions for the `limit` mode |
| `timeout` | 60 | the limit in seconds for the `timeout` mode (time spent paused does not count) |
| `save_max` | 1000 | how many solutions are saved to the file and memory (all of them are counted) |
| `why_timeout` | 10 | time limit per rule for the `why` command |
| `doctors` | required | `{"name": ["qualification", ...]}` |
| `staffing` | required | a list of `{"count": N, "shift": "D"/"N", "days": [...]}`, how many doctors a shift needs. Without `shift`/`days` it applies to all. A later item overrides an earlier one. |
| `rules` | `[]` | a list of rules, see below |

**Days** (`days` in a rule): plan day numbers from 1, the names `Mo`–`Su`, `weekend`, `weekday`, e.g. `["Mo", "weekend", 12]`. Ranges are written out (2nd week = `[8, 9, 10, 11, 12, 13, 14]`).
**Common rule filters:** `who` (a list of doctors, missing = everybody), `days` (missing = all days), `shift` (`D`/`N`, missing = both).
**A week** (`"period": "week"`) is counted in blocks of 7 days from the start of the plan, `"all"` means the whole plan.

| Type | Extra keys | Meaning |
|---|---|---|
| `cannot` | – | doctors in `who` must not work on the given days/shifts (holiday, "nights only" = cannot `D`) |
| `max` | `count`, `period` | at most `count` shifts (only shifts matching `days`/`shift` are counted) |
| `min` | `count`, `period` | at least `count` shifts |
| `qualification` | `qualification`, `count` | at least `count` doctors with the qualification in each affected shift |
| `not_together` | – | at most one of `who` in the same shift |
| `only_with` | `with` | each doctor in `who` may only work together with someone from `with` |
| `max_in_a_row` | `count` | at most `count` working days in a row (with `shift: "N"` = nights in a row) |
| `no_day_after_night` | – | after a night shift a doctor must not work the day shift the next day |
| `preference` | – | soft rule: rules nothing out, the number of fulfilled preferences is shown with each solution |

**Fixed rule:** a doctor has at most one shift a day. It cannot be turned off, because a 24h shift would not be ethical.

**The assignment examples translated** – see the files in `config/`:
- VO1: 2 doctors, `staffing` 1, no rules (the fixed rule is enough).
- VT2: `cannot` (Adam Mo, We; Barbora weekend; Cyril shift D), `min` David 2/week, `max` Eva 3/week, `no_day_after_night`.
- VU3: `staffing` 2, `qualification` surgery 1, `only_with` David with Adam/Gabriela, `not_together` Barbora+Cyril, `cannot` Eva Tu/Th, Filip weekend, Hana shift N, `max_in_a_row` Gabriela 1 shift N.
- O4V: staffing D 3 on weekdays / 2 at weekends, N 2; Adam on holiday days 8–14; Barbora Mondays 1, 8, 15 (she may work the last Monday, 22); Cyril N days 1–14; David `max` 8 for the whole plan; Eva+Filip `not_together` on `weekday`; Gabriela `max_in_a_row` 3; Hana `min` 1 D/week; Ivan, Jana `preference`.
- R5X: `cannot` on Friday for 3 doctors (conference) and 1 doctor (holiday).

## 5. Installation and running
See [README.md](../README.md). Only Python 3.8+ is needed, nothing is installed. Run: `python src/main.py [configuration.json]` or `bin\run.bat`.

## 6. Output and logs
Each computation has its own folder `output/<date_time>_<pid>_<number>/`, so several programs can run at the same time without overwriting each other's data.

| File | Contents |
|---|---|
| `solutions.txt` | the first `save_max` solutions as tables: day, day shift, night shift (readable for doctors too) |
| `summary.txt` | number of solutions, time, number of tasks done, COMPLETE/INCOMPLETE |
| `main.log` | start, mode, number of tasks, pauses, timeout, summary |
| `worker_<i>.log` | process start, start and end of each task (with the prefix and the number of solutions), pauses, stop, errors with a traceback |

Log line format: `date time process pid=PID LEVEL message`. After every line `flush()` and `os.fsync()` are called. `flush` alone only hands the data over to the operating system's buffer, which is lost when the OS crashes. `fsync` forces the physical write to disk. After a crash the logs show which tasks each process finished ("task X done" lines) and which task it was working on when it stopped.

## 7. Something extra: explaining why there is no solution (`why`)
After a COMPLETE computation with no solution, the `why` command:
1. prints the days when fewer doctors are available than the shifts of that day need,
2. tries in parallel (`multiprocessing.Pool`) to find a schedule without each rule, and prints the rules whose removal would make a schedule possible.

If no single rule is enough, it says the problem is a combination of rules or the staffing. Example R5X: "Day 5 (Fr): only 2 doctors available (Eva, Filip), 4 needed" and "Without rule 1 (conference) a schedule EXISTS".

## 8. Error states

| Situation | Behaviour |
|---|---|
| The file does not exist / is not valid JSON | `Error: ...`, the application keeps running |
| Invalid configuration (unknown key, wrong value type, unknown doctor, day, rule type, negative count, staffing larger than the number of doctors) | `Error: Rule 3 {...}: unknown doctor 'X'.` – a clear message with the rule number |
| Configuration error during `restart` | the computation keeps running with the old configuration |
| `start` during a computation | a warning, `restart` has to be used |
| Exception inside a process | written to `worker_<i>.log` with a traceback, the process ends, the result will be INCOMPLETE |
| A schedule provably does not exist (too few doctors) | 0 tasks, immediately a COMPLETE result with 0 solutions, see `why` |
| Unknown command | the help is printed |
| Ctrl+C / end of input | same as `quit` |

## 9. Testing
`python -m unittest discover -s test -v` (`test/test_solver.py`):
- VO1 has exactly 4 solutions (2 options per day × 2 days), same as brute force.
- **Correctness and completeness:** 40 random configurations (4 doctors, 3 days, random rules of all types) compare the solver with brute force, i.e. with a list of all assignments and an independent check of the whole schedule written differently from the solver.
- Splitting into tasks neither loses nor doubles any solution.
- R5X has no solution, the problem is on Friday.
- Invalid configurations raise `ValueError`.
- Parallel run: VO1 with 4 processes (more processes than tasks), parallel = serial, LIMIT returns exactly N, TIMEOUT ends in time (also with 20 doctors and 4 per shift).
- The tests also pass with `spawn` forced (behaves like Windows).

Results (8-core PC, 4 processes): VO1 4 solutions (complete), VT2 4 066 278 solutions (complete, 166 s), VU3 10 solutions (limit), O4V 1 solution in under 1 s, R5X 0 solutions (complete) and `why` points to the conference rule. Checked by hand: pause stops the processes, resume, restart (a new run in a new folder) and quit (no process is left running).

## 10. Dependencies, interfaces, license
- Only Python 3.8+ and its standard library (`multiprocessing`, `threading`, `logging`, `json`, `itertools`). No third-party libraries, no external services, no network and no database.
- Interfaces: console commands (README) and the JSON format (chapter 4). Output: text files (chapter 6).
- MIT license (file `LICENSE`). All code is the author's own work. The scheduling rules are a model only and do not follow real regulations.

## 11. Known issues
- The `all` mode takes a very long time for inputs with billions of solutions (Python handles tens of thousands of solutions per second per process). Use `limit` or `timeout` for large inputs.
- The `why` command blocks the console for at most `why_timeout` × number of rules / processes.
- The search takes doctors in alphabetical order, so the first solutions found are not "balanced" and preferences are not optimized (only shown).
- After `quit`, Python on Linux may print the warning `resource_tracker ... leaked semaphore` – it is harmless, a result of quitting immediately.
