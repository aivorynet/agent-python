"""Exception handler installation and management."""

from __future__ import annotations

import logging
import sys
import threading
from types import TracebackType
from typing import TYPE_CHECKING, Callable

from .capture import ExceptionCaptureBuilder

if TYPE_CHECKING:
    from ..config import AgentConfig
    from ..transport.connection import BackendConnection


ExceptHookType = Callable[[type[BaseException], BaseException, TracebackType | None], None]


# The agent must not report its own transport.
OWN_LOGGERS = ('aivory_monitor', 'websockets')


def _first_report(exception: BaseException) -> bool:
    """False when this exception object was already sent, for example by a log call before the crash."""
    try:
        if getattr(exception, '_aivory_reported', False):
            return False
        exception._aivory_reported = True  # type: ignore[attr-defined]
    except Exception:
        pass
    return True


class ExceptionHandler:
    """Handles exception capture and reporting."""

    def __init__(self, config: 'AgentConfig', connection: 'BackendConnection') -> None:
        self.config = config
        self.connection = connection
        self._capture_builder = ExceptionCaptureBuilder(config)
        self._installed = False
        self._original_excepthook: ExceptHookType | None = None
        self._original_unraisablehook: Callable | None = None
        self._original_threading_excepthook: Callable | None = None
        self._original_call_handlers: Callable | None = None
        self._active = threading.local()

    def install(self) -> None:
        """Install exception hooks."""
        if self._installed:
            return

        # Save original hooks
        self._original_excepthook = sys.excepthook
        if hasattr(sys, 'unraisablehook'):
            self._original_unraisablehook = sys.unraisablehook

        # Install our hooks
        sys.excepthook = self._excepthook
        if hasattr(sys, 'unraisablehook'):
            sys.unraisablehook = self._unraisablehook

        if self.config.capture_logs:
            self._install_log_hook()

        # Hook threading exceptions (Python 3.8+)
        if hasattr(threading, 'excepthook'):
            self._original_threading_excepthook = threading.excepthook
            threading.excepthook = self._threading_excepthook

        self._installed = True

        if self.config.debug:
            print('[AIVory Monitor] Exception handlers installed')

    def uninstall(self) -> None:
        """Uninstall exception hooks."""
        if not self._installed:
            return

        # Restore original hooks
        if self._original_excepthook:
            sys.excepthook = self._original_excepthook

        if self._original_unraisablehook and hasattr(sys, 'unraisablehook'):
            sys.unraisablehook = self._original_unraisablehook

        if self._original_call_handlers:
            logging.Logger.callHandlers = self._original_call_handlers  # type: ignore[method-assign]
            self._original_call_handlers = None

        if self._original_threading_excepthook and hasattr(threading, 'excepthook'):
            threading.excepthook = self._original_threading_excepthook

        self._installed = False

    def capture(
        self,
        exception: BaseException,
        context: dict | None = None,
    ) -> None:
        """Manually capture an exception."""
        if not self.config.should_sample() or not _first_report(exception):
            return

        # Get the frame where the exception occurred
        frame = None
        tb = exception.__traceback__
        while tb is not None:
            frame = tb.tb_frame
            tb = tb.tb_next

        capture = self._capture_builder.capture(exception, context, frame)
        self.connection.send_exception(capture)

    def _install_log_hook(self) -> None:
        """See each log record, also from a logger that does not pass its records to the root logger."""
        original = logging.Logger.callHandlers
        self._original_call_handlers = original

        def call_handlers(logger: logging.Logger, record: logging.LogRecord) -> None:
            self._on_log(record)
            original(logger, record)

        logging.Logger.callHandlers = call_handlers  # type: ignore[method-assign]

    def _on_log(self, record: logging.LogRecord) -> None:
        if record.levelno < logging.ERROR or getattr(self._active, 'on', False):
            return
        ignored = OWN_LOGGERS + tuple(self.config.ignore_loggers or ())
        if any(record.name == name or record.name.startswith(name + '.') for name in ignored):
            return
        self._active.on = True
        try:
            exception = record.exc_info[1] if record.exc_info and record.exc_info is not True else None
            if exception is not None:
                self.capture(exception, {'origin': 'log', 'logger': record.name, 'level': record.levelname,
                                         'log_message': record.getMessage()})
            elif self.config.should_sample():
                self.connection.send_exception(self._capture_builder.capture_log(record))
        except Exception as e:
            if self.config.debug:
                print(f'[AIVory Monitor] Error capturing log record: {e}')
        finally:
            self._active.on = False

    def _excepthook(
        self,
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: TracebackType | None,
    ) -> None:
        """Handle uncaught exceptions."""
        try:
            # Ctrl+C is not an error.
            if issubclass(exc_type, KeyboardInterrupt):
                pass
            elif self.config.should_sample() and _first_report(exc_value):
                # Create exception with traceback attached
                if exc_tb is not None:
                    exc_value.__traceback__ = exc_tb

                frame = None
                tb = exc_tb
                while tb is not None:
                    frame = tb.tb_frame
                    tb = tb.tb_next

                capture = self._capture_builder.capture(
                    exc_value,
                    context={'origin': 'uncaught'},
                    frame=frame,
                )
                self.connection.send_exception(capture)
        except Exception as e:
            if self.config.debug:
                print(f'[AIVory Monitor] Error capturing exception: {e}')

        # Call original hook
        if self._original_excepthook:
            self._original_excepthook(exc_type, exc_value, exc_tb)

    def _unraisablehook(self, unraisable: object) -> None:
        """Handle unraisable exceptions (e.g., in __del__)."""
        try:
            if self.config.should_sample() and hasattr(unraisable, 'exc_value'):
                exc_value = getattr(unraisable, 'exc_value')
                if exc_value is not None:
                    capture = self._capture_builder.capture(
                        exc_value,
                        context={
                            'origin': 'unraisable',
                            'err_msg': getattr(unraisable, 'err_msg', None),
                            'object': str(getattr(unraisable, 'object', None)),
                        },
                    )
                    self.connection.send_exception(capture)
        except Exception as e:
            if self.config.debug:
                print(f'[AIVory Monitor] Error capturing unraisable: {e}')

        # Call original hook
        if self._original_unraisablehook:
            self._original_unraisablehook(unraisable)

    def _threading_excepthook(self, args: object) -> None:
        """Handle uncaught exceptions in threads (Python 3.8+)."""
        try:
            exc_value = getattr(args, 'exc_value', None)
            if exc_value is not None and self.config.should_sample() and _first_report(exc_value):
                exc_tb = getattr(args, 'exc_traceback', None)
                if exc_tb is not None:
                    exc_value.__traceback__ = exc_tb

                frame = None
                tb = exc_tb
                while tb is not None:
                    frame = tb.tb_frame
                    tb = tb.tb_next

                capture = self._capture_builder.capture(
                    exc_value,
                    context={
                        'origin': 'thread',
                        'thread': str(getattr(args, 'thread', None)),
                    },
                    frame=frame,
                )
                self.connection.send_exception(capture)
        except Exception as e:
            if self.config.debug:
                print(f'[AIVory Monitor] Error capturing thread exception: {e}')

        # Call original hook
        if self._original_threading_excepthook:
            self._original_threading_excepthook(args)
