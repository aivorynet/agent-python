# Changelog

All notable changes to the AIVory Monitor Python Agent will be documented in this file.

This project adheres to [Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-23

### Fixed
- At most 100 reports wait. When more come, repeats of a waiting error go first, so a flood of one error hides no other error
- The process no longer hangs after an uncaught exception. Variable capture has a limit of 1000 values, does not follow modules, classes or functions, and does not run properties
- An uncaught exception reaches the backend: the agent waits up to 3 seconds at exit (`AIVORY_FLUSH_TIMEOUT`)
- Errors during a lost connection wait in a queue, and a failed send does not lose them
- The agent works after a fork (gunicorn, uwsgi)
- Ctrl+C is not reported, and the agent keeps the signal handlers of the program

### Added
- Each log record of level ERROR or higher is reported (`capture_logs`, `ignore_loggers`, `AIVORY_CAPTURE_LOGS`)
- Secrets are removed from messages, variables and context before they leave the process
- `flush()`, and the causes of an exception in the context

### Changed
- The default depth for variable capture is 3, as documented

## [1.0.2] - 2026-02-27

### Fixed
- WebSocket connection stability: replaced `socket.settimeout()` with `recv(timeout=1.0)` to prevent the websockets internal thread from terminating on idle timeouts
- Restored `send_exception` payload construction (regression caused silent JSON serialization failure)
- Restored `send_breakpoint_hit` breakpoint ID and agent ID in payload
- Restored exponential backoff reconnect counter increment
- Restored auth error handling to correctly stop reconnection on `auth_error`/`invalid_api_key`

## [1.0.1] - 2026-02-27

### Changed
- Updated WebSocket endpoint to `wss://api.aivory.net/monitor/agent`

## [1.0.0] - 2026-02-16

### Added
- sys.excepthook integration for automatic uncaught exception capture
- sys.settrace hooks for non-breaking breakpoint support
- Local variable capture at each stack frame
- Django, Flask, and FastAPI framework integrations
- Manual exception capture via `aivory_monitor.capture_exception()`
- User and custom context enrichment
- WebSocket connection to AIVory backend with automatic reconnection
- Configurable sampling rate, capture depth, and string/collection limits
- asyncio integration for async application support
- Python 3.8 through 3.12 support
