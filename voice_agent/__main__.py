"""`python -m voice_agent`. Imports stay inside the guard: speech workers re-import this file and need none of the server."""

if __name__ == "__main__":
    from voice_agent.server import main

    main()
