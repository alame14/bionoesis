"""Local API launcher; no authentication, one worker and loopback by default."""

import argparse
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from uuid import uuid4

from settings import ServerSettings


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the local BioNoesis API with one worker.")
    parser.add_argument("--log-file", metavar="auto|PATH",
                        help="Also write application logs to a new file (auto: experiments/logs/). "
                             "Overrides BIONOESIS_LOG_FILE. Relative paths use the working directory.")
    args = parser.parse_args(argv)
    log_file = None
    if args.log_file == "auto":
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        log_file = Path("experiments/logs") / f"server-{stamp}-{uuid4().hex}.log"
    elif args.log_file is not None:
        if not args.log_file.strip():
            parser.error("--log-file must be auto or a nonempty path")
        log_file = Path(args.log_file)
    try:
        settings = ServerSettings.from_env(log_file=log_file)
    except (OSError, ValueError):
        parser.error("Invalid BioNoesis server configuration.")

    import uvicorn
    from api.app import create_app

    uvicorn.run(partial(create_app, settings), factory=True, host=settings.host, port=settings.port,
                workers=1, reload=False, timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()
