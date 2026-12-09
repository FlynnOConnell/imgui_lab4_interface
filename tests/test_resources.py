import json
import os
import subprocess
import sys

import psutil

from imgui_lab4_interface import resources


def test_nvidia_smi_rows_parse():
    gpus = resources.parse_gpus(
        "0, NVIDIA GeForce RTX 4070, 6832, 12282, 99, 80\n1, NVIDIA A100, 0, 40960, 0, 31\n"
    )
    memory = resources.parse_gpu_memory("2597, 474\n45811, 3600\n2597, 26\n")
    assert [g["name"] for g in gpus] == ["NVIDIA GeForce RTX 4070", "NVIDIA A100"]
    assert (gpus[0]["used_mb"], gpus[0]["total_mb"], gpus[1]["temp_c"]) == (
        6832.0,
        12282.0,
        31.0,
    )
    assert memory == {2597: 500.0, 45811: 3600.0}


def test_running_launches_and_mbo_tasks_are_listed_and_stopped(tmp_path, monkeypatch):
    monkeypatch.setenv("IMGUI_LAB4_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MBO_DIR", str(tmp_path / "mbo"))
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        resources.record_launch(
            pid=sleeper.pid,
            argv=["/env/bin/mbo", "view", "/data/a.tif"],
            log=tmp_path / "a.log",
        )
        (tmp_path / "mbo" / "cache").mkdir(parents=True)
        tasks = [
            {
                "pid": os.getpid(),
                "description": "suite2p on plane 3",
                "start_time": 0.0,
                "task_type": "suite2p",
                "status": "running",
                "progress": 0.4,
                "status_message": "registration",
            },
            {
                "pid": 2**22 + 1,
                "description": "exited",
                "start_time": 0.0,
                "task_type": "save_as",
                "status": "running",
                "progress": 0.0,
                "status_message": "",
            },
        ]
        resources.path_mbo_processes().write_text(json.dumps({"processes": tasks}))

        rows = resources.read_processes(cache={})
        assert [(r["source"], r["name"], r["what"], r["status"]) for r in rows] == [
            ("mbo", "suite2p", "suite2p on plane 3", "registration"),
            ("studio", "mbo", "view /data/a.tif", "running"),
        ]

        resources.stop(rows[1], executable_mbo=None)
        sleeper.wait(timeout=10)
        assert [r["source"] for r in resources.read_processes(cache={})] == ["mbo"]
    finally:
        sleeper.kill()


def test_a_reused_pid_is_not_the_launched_program():
    created = psutil.Process(os.getpid()).create_time()
    assert resources.is_alive({"pid": os.getpid(), "created": created})
    assert not resources.is_alive({"pid": os.getpid(), "created": created - 100})
