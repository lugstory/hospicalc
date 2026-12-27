# Doctor Shift Scheduling

School project PV – SPSE Jecna, author Lukas Hess (hess@spsejecna.cz), 2026.

A console application in Python that uses several processes (real parallel computation) to search for valid schedules of 12-hour day and night shifts for doctors. The hospital, its doctors and the rules are described in a JSON configuration file. The full documentation is in [doc/documentation.md](doc/documentation.md).

## Requirements
- Python 3.8 or newer, standard library only (nothing to install)
- Windows, Linux or macOS

## Running (without an IDE)
```
bin\run.bat config\VO1.json          (Windows)
bin/run.sh config/VO1.json           (Linux)
python src/main.py config/VO1.json   (anywhere)
```
The configuration file is optional, it can also be loaded with the `load` command. Nothing is computed after start-up until you type `start`.

## Commands
| Command | Meaning |
|---|---|
| `load <file>` | loads a configuration |
| `start` | starts the computation |
| `status` | state of the computation and of every process |
| `pause` / `resume` | pauses or resumes the computation |
| `restart` | stops the computation, reloads the file (including changes) and starts again |
| `show [i]` | prints the i-th solution found |
| `why` | explains why no schedule exists |
| `quit` | quits the application and all processes immediately |

## Small configuration example
```json
{
  "days": 7, "first_day": "Mo", "processes": 4, "mode": "limit", "n": 10,
  "doctors": {"Adam": ["surgery"], "Barbora": [], "Cyril": []},
  "staffing": [{"count": 1}],
  "rules": [
    {"type": "cannot", "who": ["Adam"], "days": ["Mo", "We"]},
    {"type": "no_day_after_night"}
  ]
}
```
The examples from the assignment are ready in the `config/` folder (VO1, VT2, VU3, O4V, R5X). Results and logs are saved into `output/<date_time>_<pid>_<number>/`.

## Tests
```
python -m unittest discover -s test -v
```

## Structure
`src/` source code · `test/` tests · `config/` example configurations · `doc/` documentation · `bin/` start scripts

License: MIT (see `LICENSE`).
