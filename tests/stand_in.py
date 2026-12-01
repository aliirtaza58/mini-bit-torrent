# Name: Ali Irtaza Abbas Siddiqui
# Roll Number: 24P-0607
# Section: BCS-5B

# Pretend peers and metadata, the GUI uses them until the real ones are ready.
# The tracker messages are real, but no file pieces are sent or saved.
# Do not use these timings as results.

import hashlib
import json
import os
import random
import threading
import time

from minitorrent import metadata, peer
from minitorrent.tracker_client import TrackerClient


def create_metadata(file_path, tracker, chunk_size=256 * 1024):
    hashes = []
    with open(file_path, "rb") as file:
        while chunk := file.read(chunk_size):
            hashes.append(hashlib.sha1(chunk).hexdigest())

    meta = {"name": os.path.basename(file_path), "size": os.path.getsize(file_path), "chunk_size": chunk_size,
            "num_chunks": len(hashes), "hashes": hashes, "tracker": tracker}
    with open(file_path + ".meta", "w") as file:
        json.dump(meta, file)
    return file_path + ".meta"


def load_metadata(meta_path):
    with open(meta_path) as file:
        return json.load(file)


class PretendPeer:
    running = {}    # port -> peer, all in this window

    def __init__(self, port, upload_limit=0):
        self.port = port
        self.upload_limit = upload_limit
        self.chunk_sources = {}
        self.chunks = set()
        self.missing = []
        self.sources = []
        self.lock = threading.Lock()
        self.upload_slot = threading.Lock()    # sends one piece at a time
        self.stopped = threading.Event()
        self.client = None

    def join_swarm(self, meta, have):
        self.chunks = set(have)
        self.client = TrackerClient(meta, self.port, have)
        self.client.start()
        PretendPeer.running[self.port] = self

    def share(self, meta, file_path):
        self.join_swarm(meta, range(meta["num_chunks"]))

    def download(self, meta, out_dir):
        self.missing = list(range(meta["num_chunks"]))
        self.join_swarm(meta, [])
        threads = [threading.Thread(target=self.get_pieces, args=(meta,), daemon=True) for i in range(3)]
        for thread in threads:
            thread.start()
        while any(thread.is_alive() for thread in threads):
            self.sources = self.client.get_peers()
            self.stopped.wait(0.3)
        if self.stopped.is_set():
            raise ConnectionError("peer was stopped")

    def get_pieces(self, meta):
        while self.missing and not self.stopped.is_set():
            if not self.get_one_piece(meta):
                time.sleep(0.02)

    def get_one_piece(self, meta):
        for source in random.sample(self.sources, len(self.sources)):
            other = PretendPeer.running.get(source[1])
            if other is None or not other.upload_slot.acquire(blocking=False):
                continue
            try:
                with self.lock:
                    options = [chunk for chunk in self.missing if chunk in other.chunks]
                    if not options:
                        continue
                    chunk = random.choice(options)
                    self.missing.remove(chunk)
                # wait as long as a real upload at this speed would take
                if other.upload_limit > 0:
                    time.sleep(meta["chunk_size"] * 8 / (other.upload_limit * 1000000))
            finally:
                other.upload_slot.release()
            self.chunks.add(chunk)
            self.chunk_sources[chunk] = source
            self.client.add_chunk(chunk, source)
            return True
        return False

    def stop(self):
        self.stopped.set()
        PretendPeer.running.pop(self.port, None)
        if self.client is not None:
            self.client.stop()


def use_stand_ins():
    metadata.create_metadata = create_metadata
    metadata.load_metadata = load_metadata
    peer.Peer = PretendPeer
