"""Main AIVory Monitor agent."""

from __future__ import annotations

import atexit
import os
import signal
import threading
from typing import TYPE_CHECKING

from .config import AgentConfig
from .exceptions.handler import ExceptionHandler
from .tracer.trace_manager import TraceManager
from .transport.connection import BackendConnection

if TYPE_CHECKING:
    pass


class AIVoryAgent:
    """Main agent that coordinates all monitoring components."""

    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self._started = False

        # Initialize components
        self._connection = BackendConnection(config)
        self._exception_handler = ExceptionHandler(config, self._connection)
        self._trace_manager = TraceManager(config, self._connection) if config.enable_breakpoints else None

    def start(self) -> None:
        """Start the agent and all its components."""
        if self._started:
            return

        # Connect to backend
        self._connection.connect()

        # Install exception handlers
        self._exception_handler.install()

        # Enable tracing for breakpoints
        if self._trace_manager:
            self._trace_manager.enable()

        # Register cleanup handlers
        atexit.register(self._cleanup)
        # Ctrl+C ends the program in the normal way, so atexit covers it. SIGTERM does not.
        # A program or a server with its own handler keeps it.
        if threading.current_thread() is threading.main_thread() and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:
            signal.signal(signal.SIGTERM, self._signal_handler)
        # A server that forks its workers (gunicorn, uwsgi) copies the agent without its threads.
        if hasattr(os, 'register_at_fork'):
            os.register_at_fork(after_in_child=self._after_fork)

        self._started = True

        if self.config.debug:
            print('[AIVory Monitor] Agent started')

    def stop(self) -> None:
        """Stop the agent and cleanup all resources."""
        if not self._started:
            return

        self._cleanup()
        self._started = False

    def capture_exception(
        self,
        exception: BaseException,
        context: dict | None = None,
    ) -> None:
        """Manually capture an exception."""
        if not self._started:
            return

        self._exception_handler.capture(exception, context)

    def _cleanup(self) -> None:
        """Cleanup all resources."""
        if self._trace_manager:
            self._trace_manager.disable()

        self._exception_handler.uninstall()
        self._connection.flush()
        self._connection.disconnect()

        if self.config.debug:
            print('[AIVory Monitor] Agent stopped')

    def _signal_handler(self, signum: int, frame: object) -> None:
        """Send what is left, then end with the normal effect of the signal."""
        self.stop()
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    def flush(self, timeout: float | None = None) -> bool:
        """Wait until each captured error is sent."""
        return self._connection.flush(timeout)

    def _after_fork(self) -> None:
        if self._started:
            self._connection.reset_after_fork()
