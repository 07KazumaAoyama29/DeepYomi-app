"""Local HTTP listeners for the reader and its OAuth callback."""
from http.server import HTTPServer
import socket
from socketserver import TCPServer, ThreadingMixIn


class LoopbackServer(HTTPServer):
    def __init__(self, port, handler):
        super().__init__(("127.0.0.1", port), handler)

    def server_bind(self):
        # HTTPServer normally looks up the host name here. Reverse DNS can
        # stall on macOS, and we only use a numeric loopback address.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class ThreadingLoopbackServer(ThreadingMixIn, LoopbackServer):
    daemon_threads = True

    # A Windows HTTPServer with SO_REUSEADDR can share an active reader's port.
    # Restrict this to the reader, keeping the OAuth callback independent.
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        allow_reuse_address = False

        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()
