"""Local API launcher; no authentication, one worker and loopback by default."""

from settings import ServerSettings


def main():
    import uvicorn

    settings = ServerSettings.from_env()
    uvicorn.run("api.app:create_app", factory=True, host=settings.host, port=settings.port,
                workers=1, reload=False, timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()
