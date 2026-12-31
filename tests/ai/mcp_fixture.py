"""Child process for test_mcp_server: the real server with the offline embedder."""
import sys

import support
from relens.ai.mcp_server import create_server
from relens.service import Service

if __name__ == "__main__":
    create_server(Service.load(sys.argv[1], support.HashEmbedder())).run("stdio")
