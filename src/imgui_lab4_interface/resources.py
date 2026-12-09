"""This computer's CPU, memory and GPUs, and the programs the Studio and mbo started on it."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

import psutil

from imgui_lab4_interface.config import data_dir

QUERY_GPUS = "index,name,memory.used,memory.total,utilization.gpu,temperature.gpu"


def path_launched() -> Path:
    """The programs the Studio started, one record per launch."""
    return data_dir() / "launched.json"


def path_mbo_processes() -> Path:
    """mbo's background tasks, as its ProcessManager writes them: under MBO_DIR, MBO_USER/.mbo or ~/.mbo."""
    if os.environ.get("MBO_DIR"):
        base = Path(os.environ["MBO_DIR"]).expanduser()
    elif os.environ.get("MBO_USER"):
        base = Path(os.environ["MBO_USER"]).expanduser() / ".mbo"
    else:
        base = Path.home() / ".mbo"
    return base / "cache" / "running_processes.json"


def record_launch(pid: int, argv: list[str], log: Path) -> None:
    """Add a launched program to launched.json, dropping records of programs that have exited."""
    records = [r for r in read_json_list(path_launched(), "launched") if is_alive(r)]
    records.append(
        {
            "pid": pid,
            "created": psutil.Process(pid).create_time(),
            "argv": argv,
            "log": str(log),
        }
    )
    path_launched().write_text(json.dumps({"launched": records}, indent=2))


def read_json_list(path: Path, key: str) -> list[dict]:
    """The list under key in a JSON file; empty when the file is missing."""
    if not path.is_file():
        return []
    return json.loads(path.read_text())[key]


def is_alive(record: dict) -> bool:
    """Whether record's pid still runs the same process; a pid the system reused for another process does not count."""
    try:
        created = psutil.Process(record["pid"]).create_time()
    except psutil.NoSuchProcess:
        return False
    return "created" not in record or abs(created - record["created"]) < 1.0


def read_machine() -> dict:
    """CPU cores and use, and memory in GB."""
    memory = psutil.virtual_memory()
    return {
        "cores": psutil.cpu_count(logical=True),
        "cpu_pct": psutil.cpu_percent(interval=None),
        "memory_used_gb": (memory.total - memory.available) / 1e9,
        "memory_total_gb": memory.total / 1e9,
    }


def parse_gpus(text: str) -> list[dict]:
    """nvidia-smi --query-gpu rows (QUERY_GPUS, csv, noheader, nounits) as dicts."""
    gpus = []
    for line in text.strip().splitlines():
        index, name, used, total, util, temp = [f.strip() for f in line.split(",")]
        gpus.append(
            {
                "index": int(index),
                "name": name,
                "used_mb": float(used),
                "total_mb": float(total),
                "util_pct": float(util),
                "temp_c": float(temp),
            }
        )
    return gpus


def parse_gpu_memory(text: str) -> dict[int, float]:
    """nvidia-smi --query-compute-apps=pid,used_memory rows as MB by pid."""
    memory = {}
    for line in text.strip().splitlines():
        pid, used = [f.strip() for f in line.split(",")]
        memory[int(pid)] = memory.get(int(pid), 0.0) + float(used)
    return memory


def read_gpus() -> tuple[list[dict], dict[int, float]]:
    """Each NVIDIA GPU's memory, use and temperature, and GPU memory by pid; empty without nvidia-smi."""
    if shutil.which("nvidia-smi") is None:
        return [], {}
    gpus = subprocess.run(
        ["nvidia-smi", f"--query-gpu={QUERY_GPUS}", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    apps = subprocess.run(
        [
            "nvidia-smi",
            "--query-compute-apps=pid,used_memory",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return parse_gpus(gpus), parse_gpu_memory(apps)


def read_gpu_roles(executable_mbo: str) -> dict:
    """`mbo gpu --json`: the GPU the viewer renders with and the one suite2p and cellpose compute on."""
    output = subprocess.run(
        [executable_mbo, "gpu", "--json"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout
    found = json.loads(output)
    return {"render": found["render_gpu"], "compute": found["compute_gpu"]}


def describe(pid: int, cache: dict[int, psutil.Process]) -> dict:
    """
    CPU use and resident memory of pid; zeros once it has exited. cache keeps one psutil.Process per pid, since a
    Process's first cpu_percent is always 0.0 and later ones measure since the call before.
    """
    process = cache.get(pid)
    if process is None:
        process = cache[pid] = psutil.Process(pid)
    try:
        with process.oneshot():
            return {
                "cpu_pct": process.cpu_percent(interval=None),
                "rss_gb": process.memory_info().rss / 1e9,
            }
    except psutil.NoSuchProcess:
        return {"cpu_pct": 0.0, "rss_gb": 0.0}


def read_processes(cache: dict[int, psutil.Process]) -> list[dict]:
    """Running programs the Studio started and mbo's background tasks, oldest first; cache as describe takes it."""
    rows = []
    for record in read_json_list(path_launched(), "launched"):
        if is_alive(record):
            rows.append(
                {
                    "pid": record["pid"],
                    "source": "studio",
                    "name": Path(record["argv"][0]).stem,
                    "what": " ".join(record["argv"][1:]),
                    "started": record["created"],
                    "status": "running",
                    "progress": None,
                    "log": record["log"],
                }
            )
    for task in read_json_list(path_mbo_processes(), "processes"):
        if is_alive(task):
            rows.append(
                {
                    "pid": task["pid"],
                    "source": "mbo",
                    "name": task["task_type"],
                    "what": task["description"],
                    "started": task["start_time"],
                    "status": task["status_message"] or task["status"],
                    "progress": task["progress"],
                    "log": None,
                }
            )
    for row in rows:
        row.update(describe(pid=row["pid"], cache=cache))
    return sorted(rows, key=lambda row: row["started"])


def stop(row: dict, executable_mbo: Optional[str]) -> None:
    """Stop a row of read_processes: mbo's tasks through `mbo processes --kill`, which also ends their workers."""
    if row["source"] == "mbo" and executable_mbo is not None:
        subprocess.run(
            [executable_mbo, "processes", "--kill", str(row["pid"])],
            capture_output=True,
            check=True,
            timeout=30,
        )
        return
    psutil.Process(row["pid"]).terminate()


def format_age(started: float) -> str:
    """Seconds since started as e.g. 45 s, 12 min or 3.4 h."""
    seconds = time.time() - started
    if seconds < 60:
        return f"{seconds:.0f} s"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def read_use(cache: dict[int, psutil.Process]) -> dict:
    """read_machine, read_gpus and read_processes together, plus the GPU processes neither the Studio nor mbo started."""
    gpus, gpu_memory = read_gpus()
    processes = read_processes(cache)
    for row in processes:
        row["gpu_mb"] = gpu_memory.get(row["pid"], 0.0)
    known = {row["pid"] for row in processes}
    others = []
    for pid, used_mb in sorted(gpu_memory.items(), key=lambda item: -item[1]):
        if pid in known:
            continue
        try:
            name = psutil.Process(pid).name()
        except psutil.Error:
            name = "?"
        others.append({"pid": pid, "name": name, "gpu_mb": used_mb})
    return {
        "machine": read_machine(),
        "gpus": gpus,
        "processes": processes,
        "gpu_others": others,
    }
