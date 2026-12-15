import asyncio
import json
import sys

from app.services.codex_runner import _observed
from app.services.turn_metrics import Metrics


def test_observed_only_reports_completed_steps(tmp_path):
    phases = []

    async def record(phase):
        phases.append(phase)

    async def run():
        events = [
            {"type": "item.completed", "item": {"type": kind, "status": status, "text": "private"}}
            for kind, status in [
                ("reasoning", "completed"),
                ("command_execution", "failed"),
                ("command_execution", "completed"),
                ("file_change", "completed"),
            ]
        ]
        events.append({"type": "item.completed", "item": {"type": "web_search"}})
        events.append({"type": "turn.completed"})
        trace = Metrics(0)
        trace.notify = record
        trace.loop = asyncio.get_running_loop()
        return await asyncio.to_thread(
            _observed,
            [sys.executable, "-c", "import sys; print(sys.stdin.read())"],
            "\n".join(map(json.dumps, events)),
            tmp_path, None, 10, trace,
        )

    output = asyncio.run(run())
    assert phases == ["command", "changed"]
    assert [json.loads(line) for line in output.stdout.splitlines()] == [
        {"type": "item.completed", "item": {"type": "web_search"}},
        {"type": "turn.completed"},
    ]
