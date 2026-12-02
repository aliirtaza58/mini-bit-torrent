# Name: Ali Irtaza Abbas Siddiqui
# Roll Number: 24P-0607
# Section: BCS-5B

# Run with: python -m unittest tests.test_tracker

import socket
import time
import unittest
from unittest import mock

from minitorrent import tracker as tracker_module
from minitorrent.protocol import get_file_id, read_message, send_message, start_server
from minitorrent.tracker import Tracker
from minitorrent.tracker_client import TrackerClient, find_tracker, send_request

PORT = 6010
ADDRESS = f"127.0.0.1:{PORT}"
META = {"name": "file.bin", "size": 2500, "hashes": ["a", "b", "c"], "num_chunks": 3, "chunk_size": 1000, "tracker": ADDRESS}
OTHER_META = dict(META, hashes=["x", "y", "z"])


class TestTracker(unittest.TestCase):
    def setUp(self):
        self.tracker = Tracker(PORT)
        self.tracker.start()
        self.first = (self.tracker.lan_ip, 7001)
        self.second = (self.tracker.lan_ip, 7002)

    def tearDown(self):
        self.tracker.stop()

    def test_register_and_leave(self):
        first = TrackerClient(META, 7001, [])
        second = TrackerClient(META, 7002, [0, 1, 2])
        other = TrackerClient(OTHER_META, 7003, [])
        for client in [first, second, other]:
            client.start()

        # only the other peer of the same file, with the LAN address
        self.assertEqual(first.get_peers(), [self.second])
        swarm = self.tracker.get_swarm()
        self.assertFalse(swarm[self.first]["seeder"])
        self.assertTrue(swarm[self.second]["seeder"])

        second.stop()
        self.assertEqual(first.get_peers(), [])
        first.stop()
        other.stop()

    def test_report_says_who_sent_each_chunk(self):
        client = TrackerClient(META, 7001, [0])
        client.start()
        client.add_chunk(2, self.second)
        end = time.time() + 10
        while len(self.tracker.get_swarm()[self.first]["chunks"]) < 2 and time.time() < end:
            time.sleep(0.1)
        chunks = self.tracker.get_swarm()[self.first]["chunks"]
        client.stop()
        self.assertEqual(chunks, {0: self.first, 2: self.second})

    def test_peer_comes_back_after_tracker_restarts(self):
        client = TrackerClient(META, 7001, [0])
        client.start()
        self.tracker.stop()
        client.add_chunk(1, self.second)
        time.sleep(1.2)
        self.tracker = Tracker(PORT)
        self.tracker.start()
        # a report to the closed port can take a few seconds to fail
        end = time.time() + 10
        while not self.tracker.get_swarm() and time.time() < end:
            time.sleep(0.1)
        time.sleep(0.5)
        chunks = self.tracker.get_swarm()[self.first]["chunks"]
        client.stop()
        self.assertEqual(chunks, {0: self.first, 1: self.second})

    def test_find_tracker_and_get_metadata(self):
        with mock.patch("minitorrent.tracker_client.TRACKER_PORT", PORT):
            address, name = find_tracker(self.tracker.lan_ip)
        self.assertEqual(address, f"{self.tracker.lan_ip}:{PORT}")

        client = TrackerClient(META, 7001, [0, 1, 2])
        client.start()
        file_id = get_file_id(META)
        network = send_request(ADDRESS, {"type": "HELLO", "name": "laptop", "file_id": file_id})
        self.assertEqual(network["laptops"], [[self.tracker.lan_ip, "laptop"]])
        self.assertEqual(network["files"], [{"file_id": file_id, "name": "file.bin", "size": 2500, "peers": [[*self.first, True]]}])
        self.assertEqual(network["swarm"][0]["chunks"], [[*self.first, [0, 1, 2]]])
        self.assertEqual(send_request(ADDRESS, {"type": "GET_META", "file_id": file_id})["meta"], META)

        # the file is gone when nobody has it
        client.stop()
        self.assertEqual(send_request(ADDRESS, {"type": "HELLO", "name": "laptop", "file_id": file_id})["files"], [])
        with self.assertRaises(ValueError):
            send_request(ADDRESS, {"type": "GET_META", "file_id": file_id})

    def test_silent_peer_is_removed(self):
        send_request(ADDRESS, {"type": "REGISTER", "file_id": "file", "port": 7001,
                               "num_chunks": 3, "chunk_size": 1000, "have": []})
        self.assertEqual(len(self.tracker.get_swarm()), 1)
        with mock.patch.object(tracker_module, "PEER_TIMEOUT", 0.1):
            time.sleep(0.3)
            self.assertEqual(self.tracker.get_swarm(), {})

    def test_bad_messages_do_not_stop_tracker(self):
        register = {"type": "REGISTER", "file_id": "file", "port": 1, "num_chunks": 3, "chunk_size": 1000, "have": []}
        bad_messages = [
            {"type": "REGISTER"},
            dict(register, port=99999),
            dict(register, num_chunks=float("inf")),
            dict(register, have=5),
            {"type": "NONSENSE", "file_id": "file", "port": 1},
            {"type": "REPORT", "file_id": "file", "port": 1, "chunks": []},    # not registered
            {"type": "REPORT", "file_id": "file", "port": 1, "chunks": [1]},
            {"type": "HELLO"},
            {"type": "GET_META", "file_id": "file"},
            {"type": "META", "file_id": "file", "meta": META},    # metadata of another file
            {"type": "META", "file_id": "file", "meta": 5},
        ]
        for message in bad_messages:
            self.assertEqual(self.tracker.handle_message(message, "10.0.0.1")["type"], "ERROR")

        for line in [b"hello\n", b"[1, 2]\n", b"\xff\xfe\n", b"[" * 5000 + b"\n", b"{"]:
            with socket.create_connection(("127.0.0.1", PORT)) as sock:
                sock.sendall(line)

        client = TrackerClient(META, 7001, [])
        client.start()
        self.assertEqual(client.get_peers(), [])
        client.stop()


class TestProtocol(unittest.TestCase):
    def test_big_chunk_and_next_message(self):
        chunk = bytes(range(256)) * 4096    # 1 MB, has newline bytes inside

        def echo(conn, ip):
            stream = conn.makefile("rb")
            while True:
                message, data = read_message(stream)
                if message is None:
                    break
                send_message(conn, message, data)

        server = start_server(6009, echo)
        with socket.create_connection(("127.0.0.1", 6009)) as sock:
            stream = sock.makefile("rb")
            send_message(sock, {"type": "PIECE", "chunk": 3}, chunk)
            message, data = read_message(stream)
            self.assertEqual(message["chunk"], 3)
            self.assertEqual(data, chunk)

            send_message(sock, {"type": "HAVE", "chunk": 4})
            message, data = read_message(stream)
            self.assertEqual(message["chunk"], 4)
            self.assertEqual(data, b"")
        server.close()


if __name__ == "__main__":
    unittest.main()
