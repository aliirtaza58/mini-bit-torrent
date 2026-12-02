# Name: Ali Irtaza Abbas Siddiqui
# Roll Number: 24P-0607
# Section: BCS-5B

# How a peer uses this:
#   client = TrackerClient(meta, my_port, have)   have is the list of chunks we start with
#   client.start()                                registers and starts the reports
#   peers = client.get_peers()                    list of (ip, port)
#   client.add_chunk(chunk, (ip, port))           after each good chunk, with who sent it
#   client.stop()
#
# find_tracker(my_ip) looks for a tracker on the same Wi-Fi

import json
import socket
import threading

from minitorrent.protocol import TRACKER_PORT, decode, get_file_id, read_message, send_message

REPORT_TIME = 1    # seconds between reports
TIMEOUT = 5        # seconds to wait for the tracker


# returns (address, name of that laptop), or None if no tracker answers
def find_tracker(my_ip):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind((my_ip, 0))    # use the Wi-Fi card, not a virtual one
            sock.settimeout(1)
            sock.sendto(json.dumps({"type": "FIND_TRACKER"}).encode(), ("255.255.255.255", TRACKER_PORT))
            data, (ip, port) = sock.recvfrom(1024)
            answer = decode(data)
            return f"{ip}:{int(answer['port'])}", str(answer["name"])
        except (OSError, ValueError, KeyError, TypeError):
            return None


def send_request(tracker, message):
    ip, port = tracker.split(":")
    with socket.create_connection((ip, int(port)), timeout=TIMEOUT) as sock:
        send_message(sock, message)
        reply, data = read_message(sock.makefile("rb"))

    if reply is None:
        raise ConnectionError("tracker closed the connection")
    if reply.get("type") == "ERROR":
        raise ValueError(f"tracker said: {reply.get('reason')}")
    return reply


class TrackerClient:
    def __init__(self, meta, port, have):
        self.meta = meta
        self.file_id = get_file_id(meta)
        self.port = port
        self.have = set(have)
        self.new_chunks = []    # chunks the tracker does not know about yet
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.report_thread = threading.Thread(target=self.report_loop, daemon=True)

    def request(self, kind, **fields):
        message = {"type": kind, "file_id": self.file_id, "port": self.port}
        message.update(fields)
        return send_request(self.meta["tracker"], message)

    def register(self):
        with self.lock:
            have = sorted(self.have)
        reply = self.request("REGISTER", num_chunks=self.meta["num_chunks"], chunk_size=self.meta["chunk_size"], have=have)
        # the tracker gives the metadata to the other laptops
        if reply.get("need_meta"):
            self.request("META", meta=self.meta)

    def start(self):
        self.register()
        self.report_thread.start()

    def get_peers(self):
        reply = self.request("GET_PEERS")
        return [(ip, port) for ip, port in reply["peers"]]

    def add_chunk(self, chunk, source):
        with self.lock:
            self.have.add(chunk)
            self.new_chunks.append([chunk, source[0], source[1]])

    def report(self):
        with self.lock:
            rows = list(self.new_chunks)
        self.request("REPORT", chunks=rows)
        with self.lock:
            del self.new_chunks[:len(rows)]

    # seeders report too, this tells the tracker they are still here
    def report_loop(self):
        while not self.stopped.wait(REPORT_TIME):
            # a failed report must not stop the download
            try:
                try:
                    self.report()
                except ValueError:
                    # the tracker restarted or thought we were gone
                    self.register()
                    self.report()
            except (OSError, ValueError) as error:
                print(f"Report failed: {error}")

    def stop(self):
        self.stopped.set()
        # wait, or a late report would add us back after we leave
        if self.report_thread.is_alive():
            self.report_thread.join()
        try:
            self.request("LEAVE")
        except (OSError, ValueError) as error:
            print(f"Could not tell tracker we left: {error}")
