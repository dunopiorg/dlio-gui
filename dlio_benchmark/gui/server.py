"""
Local web GUI server for DLIO Benchmark.

This module intentionally uses only the Python standard library so the GUI can run
inside the same venv as DLIO without extra web-framework dependencies.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import threading
import time
import uuid
import shutil
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse, parse_qs

ROOT_DIR = Path(__file__).resolve().parents[2]
WORKLOAD_DIR = ROOT_DIR / "dlio_benchmark" / "configs" / "workload"
STATIC_DIR = Path(__file__).resolve().parent / "static"


@dataclass
class RunState:
    id: str
    command: list[str]
    cwd: str
    status: str = "queued"
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    ended_at: float | None = None
    returncode: int | None = None
    logs: list[str] = field(default_factory=list)


RUNS: dict[str, RunState] = {}
RUNS_LOCK = threading.Lock()


def _json_response(handler: BaseHTTPRequestHandler, payload: Any, status: int = 200) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _text_response(handler: BaseHTTPRequestHandler, body: str, content_type: str = "text/plain; charset=utf-8") -> None:
    data = body.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _read_request_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length <= 0:
        return {}
    return json.loads(handler.rfile.read(length).decode("utf-8"))


def _list_workloads() -> list[str]:
    return sorted(path.stem for path in WORKLOAD_DIR.glob("*.yaml"))


def _health() -> dict[str, Any]:
    in_venv = bool(os.environ.get("VIRTUAL_ENV")) or sys.prefix != sys.base_prefix
    return {
        "python": sys.executable,
        "in_venv": in_venv,
        "virtual_env": os.environ.get("VIRTUAL_ENV", ""),
        "dlio_benchmark": shutil.which("dlio_benchmark"),
        "dlio_postprocessor": shutil.which("dlio_postprocessor"),
        "mpirun": shutil.which("mpirun"),
        "root_dir": str(ROOT_DIR),
        "workload_dir": str(WORKLOAD_DIR),
    }


def _build_command(payload: dict[str, Any]) -> list[str]:
    action = payload.get("action", "run")
    output_folder = str(payload.get("output_folder", "")).strip()

    if action == "postprocess":
        if not output_folder:
            raise ValueError("postprocess에는 output_folder가 필요합니다.")
        return [sys.executable, "-m", "dlio_benchmark.postprocessor", f"--output_folder={output_folder}"]

    workload = str(payload.get("workload", "default")).strip() or "default"
    if workload not in _list_workloads():
        raise ValueError(f"알 수 없는 workload: {workload}")

    cmd = [sys.executable, "-m", "dlio_benchmark.main", f"workload={workload}"]
    mode = payload.get("mode", "benchmark")
    if mode == "generate":
        cmd += ["++workload.workflow.generate_data=True", "++workload.workflow.train=False"]
    elif mode == "benchmark":
        cmd += ["++workload.workflow.generate_data=False", "++workload.workflow.train=True"]
    elif mode == "generate_and_benchmark":
        cmd += ["++workload.workflow.generate_data=True", "++workload.workflow.train=True"]
    elif mode == "custom":
        pass
    else:
        raise ValueError(f"알 수 없는 실행 모드: {mode}")

    if output_folder:
        cmd.append(f"--hydra.run.dir={output_folder}")

    overrides = payload.get("overrides", [])
    if isinstance(overrides, str):
        overrides = [line.strip() for line in overrides.splitlines() if line.strip()]
    cmd += [str(item).strip() for item in overrides if str(item).strip()]

    mpi_processes = int(payload.get("mpi_processes", 1) or 1)
    mpi_launcher = str(payload.get("mpi_launcher", "mpirun")).strip() or "mpirun"
    if mpi_processes > 1:
        cmd = [mpi_launcher, "-np", str(mpi_processes)] + cmd
    return cmd


def _run_process(run: RunState) -> None:
    run.status = "running"
    run.started_at = time.time()
    run.logs.append("$ " + " ".join(shlex.quote(part) for part in run.command))
    try:
        proc = subprocess.Popen(
            run.command,
            cwd=run.cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=os.environ.copy(),
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            with RUNS_LOCK:
                run.logs.append(line.rstrip("\n"))
        run.returncode = proc.wait()
        run.status = "succeeded" if run.returncode == 0 else "failed"
    except FileNotFoundError as exc:
        run.returncode = 127
        run.status = "failed"
        run.logs.append(f"실행 파일을 찾을 수 없습니다: {exc}")
    except Exception as exc:  # pragma: no cover - defensive logging for GUI runtime
        run.returncode = 1
        run.status = "failed"
        run.logs.append(f"예외 발생: {exc}")
    finally:
        run.ended_at = time.time()


def _serialize_run(run: RunState) -> dict[str, Any]:
    return {
        "id": run.id,
        "command": run.command,
        "command_text": " ".join(shlex.quote(part) for part in run.command),
        "cwd": run.cwd,
        "status": run.status,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "ended_at": run.ended_at,
        "returncode": run.returncode,
        "logs": run.logs,
    }


class DLIOGUIHandler(BaseHTTPRequestHandler):
    server_version = "DLIOGUI/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[dlio-gui] " + fmt % args + "\n")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/":
            return _text_response(self, (STATIC_DIR / "index.html").read_text(encoding="utf-8"), "text/html; charset=utf-8")
        if path == "/api/health":
            return _json_response(self, _health())
        if path == "/api/workloads":
            return _json_response(self, {"workloads": _list_workloads()})
        if path.startswith("/api/workloads/"):
            name = unquote(path.rsplit("/", 1)[-1])
            workload_path = WORKLOAD_DIR / f"{name}.yaml"
            if not workload_path.exists():
                return _json_response(self, {"error": "workload not found"}, 404)
            return _json_response(self, {"name": name, "yaml": workload_path.read_text(encoding="utf-8")})
        if path == "/api/results":
            folder = parse_qs(parsed.query).get("path", ["./output"])[0]
            folder_path = Path(folder)
            if not folder_path.is_absolute():
                folder_path = ROOT_DIR / folder_path
            summary_path = folder_path / "summary.json"
            if not summary_path.exists():
                return _json_response(self, {"error": f"summary.json not found in {folder}"}, 404)
            result: dict[str, Any] = {"summary": json.loads(summary_path.read_text(encoding="utf-8"))}
            epoch_path = folder_path / "per_epoch_stats.json"
            if epoch_path.exists():
                result["per_epoch_stats"] = json.loads(epoch_path.read_text(encoding="utf-8"))
            return _json_response(self, result)
        if path == "/api/runs":
            with RUNS_LOCK:
                runs = [_serialize_run(run) for run in sorted(RUNS.values(), key=lambda item: item.created_at, reverse=True)]
            return _json_response(self, {"runs": runs})
        if path.startswith("/api/runs/"):
            run_id = unquote(path.rsplit("/", 1)[-1])
            with RUNS_LOCK:
                run = RUNS.get(run_id)
                if run is None:
                    return _json_response(self, {"error": "run not found"}, 404)
                return _json_response(self, _serialize_run(run))
        return _json_response(self, {"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/preview":
            try:
                command = _build_command(_read_request_json(self))
                return _json_response(self, {"command": command, "command_text": " ".join(shlex.quote(part) for part in command)})
            except Exception as exc:
                return _json_response(self, {"error": str(exc)}, 400)
        if parsed.path == "/api/runs":
            try:
                command = _build_command(_read_request_json(self))
            except Exception as exc:
                return _json_response(self, {"error": str(exc)}, 400)
            run = RunState(id=str(uuid.uuid4()), command=command, cwd=str(ROOT_DIR))
            with RUNS_LOCK:
                RUNS[run.id] = run
            threading.Thread(target=_run_process, args=(run,), daemon=True).start()
            return _json_response(self, _serialize_run(run), 201)
        return _json_response(self, {"error": "not found"}, 404)


def serve(host: str = "0.0.0.0", port: int = 7860, open_browser: bool = False) -> None:
    url = f"http://{host}:{port}"
    print(f"DLIO GUI: {url}")
    print("venv 활성화 후 실행하는 것을 권장합니다: source .venv/bin/activate")
    if open_browser:
        webbrowser.open(url)
    ThreadingHTTPServer((host, port), DLIOGUIHandler).serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the local DLIO GUI simulator")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", default=7860, type=int)
    parser.add_argument("--open", action="store_true", help="Open browser automatically")
    args = parser.parse_args()
    serve(args.host, args.port, args.open)


if __name__ == "__main__":
    main()
