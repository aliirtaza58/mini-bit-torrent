# Name: Behzad Tariq
# Roll Number: 24P-0616
# Section: BCS-5B
#
# Peer-to-peer connections, chunk request/upload, threading.

import threading
import time

from minitorrent.metadata import reassemble_file, validate_metadata, verify_chunk
from minitorrent.protocol import (
    TIMEOUT, get_file_id, read_message, send_message, start_server,
)
from minitorrent.tracker_client import TrackerClient


class Peer:
    """One peer = both a client (downloads) and a server (uploads)."""

    def __init__(self, port, upload_limit=0):
        self.port = port
        self.upload_limit = upload_limit          # Mbps, 0 = no limit
        self.have = set()                         # chunks I currently own
        self.meta = None
        self.file_path = None
        self.file_data = None                     # whole file in memory (simple)
        self.chunk_sources = {}                   # chunk -> (ip, port)
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.tracker = None
        self.server = None
        # rate limiter for uploads
        self._bytes_sent = 0
        self._window_start = time.monotonic()

    # ---------------------------------------------------------------- share
    def share(self, meta, file_path):
        """Start serving an existing file and register with the tracker."""
        validate_metadata(meta)
        self.meta = meta
        self.file_path = file_path
        with open(file_path, "rb") as f:
            self.file_data = f.read()

        if len(self.file_data) != meta["size"]:
            raise ValueError("shared file size differs from metadata")
        for index in range(meta["num_chunks"]):
            if not verify_chunk(meta, index, self._read_chunk(index)):
                raise ValueError(f"shared chunk {index} differs from metadata")
        self.have = set(range(meta["num_chunks"]))

        # start TCP server for incoming chunk requests
        self.server = start_server(self.port, self._handle_connection)

        # register with tracker and keep reporting
        self.tracker = TrackerClient(meta, self.port, sorted(self.have))
        self.tracker.start()

    # -------------------------------------------------------------- download
    def download(self, meta, out_dir):
        """Block until the whole file is downloaded, then save it."""
        validate_metadata(meta)
        self.meta = meta
        file_id = get_file_id(meta)
        num_chunks = meta["num_chunks"]
        self.buffers = {}

        # start server so I can also upload while downloading
        self.server = start_server(self.port, self._handle_connection)

        # register with tracker (with 0 chunks initially)
        self.tracker = TrackerClient(meta, self.port, [])
        self.tracker.start()

        buffers = self.buffers
        pending = set(range(num_chunks))          # chunks not yet received
        in_flight = {}                            # chunk -> thread
        have_lock = threading.Lock()

        def request_chunk(chunk):
            """Try every known peer until a good copy of `chunk` arrives."""
            while not self.stopped.is_set():
                peers = self._get_peers()
                if not peers:
                    time.sleep(0.5)
                    continue
                for ip, port in peers:
                    if self.stopped.is_set():
                        return
                    try:
                        data = self._request_from_peer(ip, port, file_id, chunk)
                    except (OSError, ValueError):
                        continue
                    if data is None:
                        continue
                    # verify hash before accepting
                    if not verify_chunk(meta, chunk, data):
                        continue
                    with have_lock:
                        if chunk in buffers:
                            return
                        buffers[chunk] = data
                        self.have.add(chunk)
                        pending.discard(chunk)
                        self.chunk_sources[chunk] = (ip, port)
                    self.tracker.add_chunk(chunk, (ip, port))
                    return
                time.sleep(0.3)

        # keep launching request threads until everything is downloaded
        while pending and not self.stopped.is_set():
            for chunk in list(pending):
                if chunk in in_flight and in_flight[chunk].is_alive():
                    continue
                # rarest-first: prefer chunks fewer peers have
                t = threading.Thread(target=request_chunk, args=(chunk,), daemon=True)
                t.start()
                in_flight[chunk] = t
            time.sleep(0.2)

        if self.stopped.is_set():
            return

        self.file_path = reassemble_file(meta, buffers, out_dir)

    # ---------------------------------------------------------- p2p helpers
    def _get_peers(self):
        try:
            return self.tracker.get_peers()
        except (OSError, ValueError):
            return []

    def _request_from_peer(self, ip, port, file_id, chunk):
        import socket
        with socket.create_connection((ip, port), timeout=TIMEOUT) as sock:
            send_message(sock, {"type": "REQUEST", "file_id": file_id, "chunk": chunk})
            reply, data = read_message(sock.makefile("rb"))
        if reply is None or reply.get("type") != "PIECE":
            return None
        if reply.get("chunk") != chunk:
            return None
        return data

    # called by the TCP server for every incoming connection
    def _handle_connection(self, conn, ip):
        message, data = read_message(conn.makefile("rb"))
        if message is None:
            return
        kind = message.get("type")
        file_id = message.get("file_id")
        if self.meta is None or file_id != get_file_id(self.meta):
            send_message(conn, {"type": "ERROR", "reason": "unknown file"})
            return

        if kind == "BITFIELD":
            send_message(conn, {"type": "BITFIELD", "file_id": file_id, "chunks": sorted(self.have)})

        elif kind == "REQUEST":
            chunk = int(message["chunk"])
            if chunk not in self.have:
                send_message(conn, {"type": "ERROR", "reason": "I do not have that chunk"})
                return
            self._wait_for_rate_limit(self.meta["chunk_size"])
            piece = self._read_chunk(chunk)
            send_message(conn, {"type": "PIECE", "file_id": file_id, "chunk": chunk}, piece)

        elif kind == "HAVE":
            # peer told us it has a chunk; nothing to do here
            send_message(conn, {"type": "OK"})

        else:
            send_message(conn, {"type": "ERROR", "reason": "unknown message type"})

    def _read_chunk(self, chunk):
        if self.file_data is None:
            return self.buffers[chunk]
        size = self.meta["chunk_size"]
        start = chunk * size
        end = min(start + size, self.meta["size"])
        return self.file_data[start:end]

    def _wait_for_rate_limit(self, nbytes):
        """Sleep so that uploads stay under upload_limit Mbps."""
        if not self.upload_limit:
            return
        limit_bytes_per_sec = self.upload_limit * 1_000_000 / 8
        now = time.monotonic()
        self._bytes_sent += nbytes
        elapsed = now - self._window_start
        expected = self._bytes_sent / limit_bytes_per_sec
        if expected > elapsed:
            time.sleep(expected - elapsed)
        if now - self._window_start > 5:
            self._bytes_sent = 0
            self._window_start = now

    # ---------------------------------------------------------------- stop
    def stop(self):
        self.stopped.set()
        if self.tracker is not None:
            try:
                self.tracker.stop()
            except Exception:
                pass
            self.tracker = None
        if self.server is not None:
            try:
                self.server.close()
            except Exception:
                pass
            self.server = None
