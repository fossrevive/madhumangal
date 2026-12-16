"""Pluggable DRY executors for Telegram AGY relay (works with or without an LLM)."""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class ExecutionRequest:
    """Normalized execution payload created after staging a relay session."""

    task_id: str
    session_id: str
    chat_id: str
    project_key: str
    project_dir: Path
    stage_dir: Path
    manifest_path: Path
    prompt_path: Path
    prompt_text: str
    effort: str
    guard_mode: str
    reply_to_message_id: int | None = None
    telegram_rules: dict[str, Any] = field(default_factory=dict)
    attachments: list[dict[str, Any]] = field(default_factory=list)
    compiled_ask: dict[str, Any] | None = None


@dataclass(frozen=True)
class ExecutionResult:
    """Structured outcome returned by any RelayExecutor."""

    ok: bool
    status: str
    executor_name: str
    task_id: str
    summary: str
    details: str = ""
    exit_code: int = 0
    artifacts: list[str] = field(default_factory=list)
    report_path: str = ""
    error: str = ""


class RelayExecutor(ABC):
    """Abstract executor interface for AGY outbox, dry-run, or local script runs."""

    name: str = "base"

    @abstractmethod
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        """Execute or queue the staged request and return structured result."""


class OutboxAgyExecutor(RelayExecutor):
    """Queues validated AGY task specs into Madhumangal Drive bridge outbox/."""

    name = "outbox_agy"

    def __init__(
        self,
        outbox_dir: Path,
        *,
        runner: str | None = None,
        model: str = "",
    ) -> None:
        self.outbox_dir = Path(outbox_dir)
        self.runner = runner
        self.model = model

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        self.outbox_dir.mkdir(parents=True, exist_ok=True)
        outbox_file = self.outbox_dir / f"{request.task_id}.json"
        if outbox_file.exists():
            return ExecutionResult(
                ok=False,
                status="FAIL",
                executor_name=self.name,
                task_id=request.task_id,
                summary=f"Outbox task already exists: {outbox_file.name}",
                exit_code=1,
                error="duplicate_outbox_task",
            )

        spec = {
            "task_id": request.task_id,
            "project": request.project_key,
            "create_if_missing": False,
            "effort": request.effort,
            "prompt": (
                f"Staged Telegram relay session `{request.session_id}`.\n"
                f"Read `{request.manifest_path}` and `{request.prompt_path}` for full instructions and attachments.\n\n"
                + request.prompt_text
            ),
            "runner": self.runner,
            "model": self.model,
            "guard_mode": request.guard_mode,
            "staged_dir": str(request.stage_dir),
            "manifest_path": str(request.manifest_path),
            "prompt_path": str(request.prompt_path),
            "compiled_ask": request.compiled_ask,
            "telegram_relay": {
                "source": "tg_agy_relay",
                "session_id": request.session_id,
                "chat_id": request.chat_id,
                "reply_to_message_id": request.reply_to_message_id,
                "attachments_count": len(request.attachments),
                "rules": request.telegram_rules,
            },
        }
        tmp = outbox_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, outbox_file)

        return ExecutionResult(
            ok=True,
            status="QUEUED",
            executor_name=self.name,
            task_id=request.task_id,
            summary=f"Queued AGY task `{request.task_id}` ({request.project_key}, effort={request.effort}).",
            details=(
                f"Stage: {request.stage_dir}\n"
                f"Outbox: {outbox_file.name}\n"
                f"Guard Mode: {request.guard_mode}\n"
                f"Attachments: {len(request.attachments)}"
            ),
            artifacts=[str(outbox_file), str(request.manifest_path)],
        )


class DryRunExecutor(RelayExecutor):
    """Zero-LLM deterministic executor that validates staged artifacts and writes a receipt."""

    name = "dry_run"

    def __init__(self, receipt_dir: Path | None = None) -> None:
        self.receipt_dir = Path(receipt_dir) if receipt_dir is not None else None

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        if not request.manifest_path.is_file() or not request.prompt_path.is_file():
            return ExecutionResult(
                ok=False,
                status="FAIL",
                executor_name=self.name,
                task_id=request.task_id,
                summary="Staged manifest.json or prompt.md missing.",
                exit_code=2,
                error="missing_staged_files",
            )
        target_dir = self.receipt_dir or request.stage_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        receipt = target_dir / f"{request.task_id}_dry_run_receipt.json"
        payload = {
            "task_id": request.task_id,
            "session_id": request.session_id,
            "project_key": request.project_key,
            "effort": request.effort,
            "guard_mode": request.guard_mode,
            "attachments_count": len(request.attachments),
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        tmp = receipt.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, receipt)
        return ExecutionResult(
            ok=True,
            status="DRY_RUN",
            executor_name=self.name,
            task_id=request.task_id,
            summary=f"Dry-run validated `{request.session_id}` (0% LLM quota).",
            details=f"Manifest: {request.manifest_path.name}\nGuard: {request.guard_mode}\nReceipt: {receipt.name}",
            artifacts=[str(receipt), str(request.manifest_path)],
        )


class LocalScriptExecutor(RelayExecutor):
    """Zero-LLM executor running deterministic local argv command or Python callable."""

    name = "local_script"

    def __init__(
        self,
        argv_template: list[str] | None = None,
        *,
        timeout_sec: int = 120,
        callable_handler: Callable[[ExecutionRequest], tuple[int, str]] | None = None,
    ) -> None:
        if not argv_template and callable_handler is None:
            raise ValueError("LocalScriptExecutor requires argv_template or callable_handler.")
        self.argv_template = list(argv_template or [])
        self.timeout_sec = max(5, int(timeout_sec))
        self.callable_handler = callable_handler

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        if self.callable_handler is not None:
            try:
                rc, out = self.callable_handler(request)
                return ExecutionResult(
                    ok=(rc == 0),
                    status="PASS" if rc == 0 else "FAIL",
                    executor_name=self.name,
                    task_id=request.task_id,
                    summary=f"Local script {'passed' if rc == 0 else f'failed (exit {rc})'} for `{request.session_id}`.",
                    details=str(out or "").strip(),
                    exit_code=rc,
                    error="" if rc == 0 else f"exit_{rc}",
                )
            except Exception as exc:
                return ExecutionResult(
                    ok=False,
                    status="FAIL",
                    executor_name=self.name,
                    task_id=request.task_id,
                    summary=f"Local callable failed: {exc}",
                    exit_code=1,
                    error=str(exc),
                )

        subs = {
            "prompt_path": str(request.prompt_path),
            "manifest_path": str(request.manifest_path),
            "stage_dir": str(request.stage_dir),
            "project_dir": str(request.project_dir),
            "task_id": request.task_id,
            "session_id": request.session_id,
            "guard_mode": request.guard_mode,
            "effort": request.effort,
        }
        argv = [part.format(**subs) for part in self.argv_template]
        env = os.environ.copy()
        env.update({
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "MADHU_TG_STAGE_DIR": str(request.stage_dir),
            "MADHU_TG_MANIFEST": str(request.manifest_path),
            "MADHU_TG_PROMPT": str(request.prompt_path),
            "MADHU_GUARD_MODE": request.guard_mode,
        })
        try:
            proc = subprocess.run(
                argv,
                cwd=str(request.project_dir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_sec,
                shell=False,
                check=False,
            )
            combined = "\n".join(p for p in (proc.stdout.strip(), proc.stderr.strip()) if p).strip()
            ok = proc.returncode == 0
            return ExecutionResult(
                ok=ok,
                status="PASS" if ok else "FAIL",
                executor_name=self.name,
                task_id=request.task_id,
                summary=f"Local script `{Path(argv[0]).name}` {'passed' if ok else f'failed (exit {proc.returncode})'}.",
                details=combined[-3000:] if combined else "(no output)",
                exit_code=proc.returncode,
                error="" if ok else f"exit_{proc.returncode}",
            )
        except Exception as exc:
            return ExecutionResult(
                ok=False,
                status="FAIL",
                executor_name=self.name,
                task_id=request.task_id,
                summary=f"Local script execution error: {exc}",
                exit_code=1,
                error=str(exc),
            )
