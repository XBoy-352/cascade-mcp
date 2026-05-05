"""Wrapper around `claude -p` subprocess invocations.

All tier calls (planner, worker, escalator, reviewer) go through here.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SubprocessResult:
    ok: bool
    stdout: str
    stderr: str
    returncode: int
    parsed: dict | None = None
    duration_s: float = 0.0
    cmd: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        """Best-effort textual response from the model.

        With `--output-format json`, claude -p emits a JSON object whose
        `result` field holds the assistant's final text. Fall back to
        raw stdout if parsing failed.
        """
        if self.parsed and isinstance(self.parsed, dict):
            for key in ("result", "response", "output"):
                v = self.parsed.get(key)
                if isinstance(v, str):
                    return v
        return self.stdout

    @property
    def usage(self) -> "TokenUsage":
        from cascade_mcp.cost import TokenUsage
        return TokenUsage.from_parsed(self.parsed)


async def run_claude_subprocess(
    prompt: str,
    model: str,
    cwd: Path,
    allowed_tools: list[str] | None = None,
    add_dirs: list[Path] | None = None,
    timeout: int = 300,
    extra_args: list[str] | None = None,
) -> SubprocessResult:
    """Spawn `claude -p` with the given prompt and model.

    Pipes the prompt to stdin to avoid argv length limits and quoting
    pitfalls. Requests JSON output and parses it; falls back to text
    on parse failure.
    """
    cwd.mkdir(parents=True, exist_ok=True)

    cmd: list[str] = [
        "claude",
        "-p",
        "--model",
        model,
        "--output-format",
        "json",
    ]

    if allowed_tools:
        cmd += ["--allowedTools", ",".join(allowed_tools)]

    if add_dirs:
        cmd += ["--add-dir", *[str(p) for p in add_dirs]]

    if extra_args:
        cmd += extra_args

    # Strip CLAUDE_CODE_* env vars that would leak orchestrator session
    # state into the child. The child must boot fresh.
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_CODE_")}

    loop = asyncio.get_running_loop()
    started = loop.time()

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(cwd),
        env=env,
    )

    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(input=prompt.encode("utf-8")),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return SubprocessResult(
            ok=False,
            stdout="",
            stderr=f"timeout after {timeout}s",
            returncode=-1,
            duration_s=loop.time() - started,
            cmd=cmd,
        )

    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace")

    parsed: dict | None = None
    try:
        parsed = json.loads(stdout)
    except (json.JSONDecodeError, ValueError):
        parsed = None

    return SubprocessResult(
        ok=proc.returncode == 0,
        stdout=stdout,
        stderr=stderr,
        returncode=proc.returncode or 0,
        parsed=parsed,
        duration_s=loop.time() - started,
        cmd=cmd,
    )
