# Name: Ali Irtaza Abbas Siddiqui
# Roll Number: 24P-0607
# Section: BCS-5B

# Run with: python -m minitorrent.tracker --port 6000

import argparse
import socket
import threading
import time

from minitorrent.protocol import TRACKER_PORT, read_message, send_message, start_server

PEER_TIMEOUT = 10    # forget a peer after this many silent seconds
MAX_PEERS = 50       # most peers sent in one reply


def get_lan_ip():
    # connect on a UDP socket sends nothing, it only picks the network card
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
        except OSError:
            return socket.gethostbyname(socket.gethostname())


def read_port(value):
    port = int(value)
    if port < 1 or port > 65535:
        raise ValueError("bad port")
    return port


class Tracker:
    def __init__(self, port=TRACKER_PORT):
        self.port = port
        self.lan_ip = get_lan_ip()
        self.files = {}    # file_id -> {(ip, port): details of that peer}
        self.lock = threading.Lock()

    def start(self):
        self.server = start_server(self.port, self.handle_connection)
        print(f"Tracker running on {self.lan_ip}:{self.port}")

    def stop(self):
        self.server.close()

    def handle_connection(self, conn, ip):
        message, data = read_message(conn.makefile("rb"))
        if message is not None:
            send_message(conn, self.handle_message(message, ip))

    def handle_message(self, message, ip):
        # other laptops cannot use 127.0.0.1, so store our LAN address
        if ip.startswith("127."):
            ip = self.lan_ip

        try:
            kind = message["type"]
            file_id = str(message["file_id"])
            peer = (ip, read_port(message["port"]))

            if kind == "REGISTER":
                self.register(file_id, peer, message)
                return {"type": "OK"}

            if kind == "GET_PEERS":
                return {"type": "PEERS", "peers": self.get_peers(file_id, peer)}

            if kind == "REPORT":
                self.add_report(file_id, peer, message["chunks"])
                return {"type": "OK"}

            if kind == "LEAVE":
                with self.lock:
                    self.files.get(file_id, {}).pop(peer, None)
                print(f"{peer[0]}:{peer[1]} left file {file_id[:8]}")
                return {"type": "OK"}

            return {"type": "ERROR", "reason": "unknown message type"}
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            return {"type": "ERROR", "reason": f"bad message: {error}"}

    def register(self, file_id, peer, message):
        num_chunks = int(message["num_chunks"])
        # for each chunk we keep who sent it, chunks it already had count as its own
        chunks = {int(chunk): peer for chunk in message["have"]}
        details = {
            "num_chunks": num_chunks,
            "chunk_size": int(message["chunk_size"]),
            "chunks": chunks,
            "seeder": len(chunks) == num_chunks,
            "seen": time.monotonic(),
        }
        with self.lock:
            self.files.setdefault(file_id, {})[peer] = details
        print(f"Registered {peer[0]}:{peer[1]} for file {file_id[:8]}")

    def add_report(self, file_id, peer, rows):
        new_chunks = {int(chunk): (str(ip), read_port(port)) for chunk, ip, port in rows}
        with self.lock:
            details = self.files.get(file_id, {}).get(peer)
            if details is None:
                raise ValueError("register first")
            details["chunks"].update(new_chunks)
            details["seen"] = time.monotonic()

    # call only while holding the lock
    def remove_silent_peers(self):
        now = time.monotonic()
        for file_id in list(self.files):
            swarm = self.files[file_id]
            for peer in list(swarm):
                if now - swarm[peer]["seen"] > PEER_TIMEOUT:
                    del swarm[peer]
                    print(f"{peer[0]}:{peer[1]} timed out")
            if not swarm:
                del self.files[file_id]

    def get_peers(self, file_id, asking_peer):
        with self.lock:
            self.remove_silent_peers()
            peers = [peer for peer in self.files.get(file_id, {}) if peer != asking_peer]
        return peers[:MAX_PEERS]

    # used by the GUI to draw the swarm map, None means all files
    def get_swarm(self, only_file=None):
        swarm = {}
        with self.lock:
            self.remove_silent_peers()
            for file_id, peers in self.files.items():
                if only_file is not None and file_id != only_file:
                    continue
                for peer, details in peers.items():
                    swarm[peer] = dict(details, chunks=dict(details["chunks"]))
        return swarm


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=TRACKER_PORT)
    args = parser.parse_args()

    tracker = Tracker(args.port)
    tracker.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        tracker.stop()
        print("Tracker stopped")
