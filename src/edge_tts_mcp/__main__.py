"""Entry point for `uvx edge-tts-mcp` and `python -m edge_tts_mcp`."""

from edge_tts_mcp.server import mcp


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
