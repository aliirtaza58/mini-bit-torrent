# Name: Ali Irtaza Abbas Siddiqui
# Roll Number: 24P-0607
# Section: BCS-5B

# Run with: python -m unittest tests.test_gui

import gc
import os
import tempfile
import time
import tkinter as tk
import unittest
from unittest import mock

from minitorrent import gui
from tests import stand_in


class TestWindow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "file.bin")
        with open(self.path, "wb") as file:
            file.write(os.urandom(5000000))    # 20 pieces

        self.errors = []
        for patch in [mock.patch.object(gui, "PROJECT_DIR", folder.name),
                      mock.patch.object(gui.filedialog, "askopenfilename", return_value=self.path),
                      mock.patch.object(gui.messagebox, "showerror", lambda title, text: self.errors.append(text)),
                      mock.patch.object(gui.metadata, "create_metadata", stand_in.create_metadata, create=True),
                      mock.patch.object(gui.metadata, "load_metadata", stand_in.load_metadata, create=True),
                      mock.patch.object(gui.peer, "Peer", stand_in.PretendPeer, create=True)]:
            patch.start()
            self.addCleanup(patch.stop)

        # do not find a tracker that really is on this Wi-Fi
        self.found = None
        patch = mock.patch.object(gui, "find_tracker", lambda ip: self.found)
        patch.start()
        self.addCleanup(patch.stop)

        self.root = tk.Tk()
        self.app = gui.App(self.root)
        self.addCleanup(self.close_window)
        self.addCleanup(self.start_over)

    # Tkinter crashes if another thread cleans up an old window, so do it here
    def close_window(self):
        self.app.closed.set()
        self.app.network_thread.join()
        self.root.destroy()
        self.root = None
        self.app = None
        gc.collect()

    def wait_for(self, check, seconds=30):
        end = time.time() + seconds
        while not check():
            self.assertLess(time.time(), end, "took too long")
            self.root.update()
            time.sleep(0.02)

    def start_over(self):
        self.app.start_over()
        self.wait_for(lambda: self.app.mode == "start")

    # press a button only if it is really on the screen
    def press(self, text):
        def find():
            return [button for button in [self.app.main_button, self.app.other_button]
                    if button.winfo_ismapped() and button["text"] == text]

        self.wait_for(find)
        find()[0].invoke()

    def test_step_by_step(self):
        app = self.app
        self.press("Start the tracker")
        self.press("Share a file")
        for i in range(3):
            self.press("Add a peer")
        self.wait_for(lambda: len(app.swarm) == 4)
        self.wait_for(lambda: any(type(item["text"]) == int for item in app.flying))
        self.press("Remove the seeder")
        self.assertEqual(sum(app.sent.values()), 60)

        # a new peer can still download after the seeder has left
        self.wait_for(lambda: len(app.swarm) == 3)
        self.press("Add a peer")
        self.wait_for(lambda: len(app.swarm) == 4 and app.all_finished())

        self.assertEqual(self.errors, [])

    def send(self, ip, **message):
        reply = self.app.tracker.handle_message(message, ip)
        self.assertNotEqual(reply["type"], "ERROR", reply)
        return reply

    # other laptops say hello, get our file and become seeders
    def test_other_laptops_on_our_network(self):
        app = self.app
        self.press("Start the tracker")
        self.wait_for(lambda: app.network)
        laptops = ["10.0.0.2", "10.0.0.3", "10.0.0.4"]
        for ip in laptops:
            self.send(ip, type="HELLO", name="laptop", file_id=None)
        self.wait_for(lambda: list(app.swarm) == [(app.lan_ip, 0), ("10.0.0.2", 0), ("10.0.0.3", 0), ("10.0.0.4", 0)])
        self.assertEqual([style["name"] for style in app.styles.values()], ["You", "Peer 1", "Peer 2", "Peer 3"])

        self.press("Share a file")
        self.wait_for(lambda: app.title_label["text"] == "Ready to send")
        file = self.send("10.0.0.2", type="HELLO", name="laptop", file_id=app.file_id)["files"][0]
        self.assertEqual(file["name"], "file.bin")
        meta = self.send("10.0.0.2", type="GET_META", file_id=file["file_id"])["meta"]
        for ip in laptops:
            self.send(ip, type="REGISTER", file_id=file["file_id"], port=6001, num_chunks=20, chunk_size=meta["chunk_size"], have=[])
            self.send(ip, type="REPORT", file_id=file["file_id"], port=6001, chunks=[[chunk, app.lan_ip, 6001] for chunk in range(20)])
        self.wait_for(lambda: app.count_peers() == 3 and app.all_finished())
        self.assertEqual(app.styles[("10.0.0.2", 6001)]["name"], "Peer 1")

        # they still have the file after we stop sharing
        self.press("Remove the seeder")
        self.wait_for(lambda: (app.lan_ip, 0) in app.swarm)
        self.assertEqual(len(app.swarm), 4)
        self.send("10.0.0.4", type="BYE")
        self.send("10.0.0.4", type="LEAVE", file_id=file["file_id"], port=6001)
        self.wait_for(lambda: len(app.swarm) == 3)
        self.assertEqual(self.errors, [])

    # this window has no tracker, it finds one and joins
    def test_join_another_laptop(self):
        app = self.app
        tracker = gui.Tracker()
        tracker.start()
        self.addCleanup(tracker.stop)
        self.found = (f"{tracker.lan_ip}:{tracker.port}", "Other laptop")
        self.press("Join this network")
        self.wait_for(lambda: tracker.laptops and app.network)

        # somebody already has the first file
        other = stand_in.PretendPeer(6010)
        self.addCleanup(other.stop)
        meta = stand_in.load_metadata(stand_in.create_metadata(self.path, self.found[0]))
        other.share(meta, self.path)
        self.press("Get this file")
        self.wait_for(lambda: app.get_downloaders() and app.all_finished() and len(app.swarm) == 2)
        self.assertTrue(app.network["files"][0]["peers"][1][2])

        # share a second file, then click back to the first one
        second = self.path + "2"
        with open(second, "wb") as file:
            file.write(os.urandom(3000000))    # 12 pieces
        with mock.patch.object(gui.filedialog, "askopenfilename", return_value=second):
            app.another_button.invoke()
        self.wait_for(lambda: [details["num_chunks"] for details in app.swarm.values()] == [12])
        self.assertEqual([file["name"] for file in app.network["files"]], ["file.bin", "file.bin2"])
        app.click_file(mock.Mock(x=10, y=5))
        self.wait_for(lambda: [details["num_chunks"] for details in app.swarm.values()] == [20, 20])

        # the tracker leaves
        tracker.stop()
        self.wait_for(lambda: app.title_label["text"] == "Cannot reach the network")
        self.assertEqual(self.errors, [])

    def test_close_leaves_the_network(self):
        tracker = gui.Tracker()
        tracker.start()
        self.addCleanup(tracker.stop)
        self.app.join_network(f"{tracker.lan_ip}:{tracker.port}")
        self.wait_for(lambda: tracker.laptops)
        with mock.patch.object(self.root, "destroy") as destroy:
            self.app.close()
            self.wait_for(lambda: destroy.called)
        self.assertEqual(tracker.laptops, {})

    def test_full_demo_twice(self):
        with mock.patch.object(gui, "SAMPLE_SIZE", 4000000):
            self.press("Play the demo")
            self.wait_for(lambda: self.app.mode == "end", 90)
            self.assertEqual(len(self.app.swarm), 5)
            self.assertGreater(self.app.best[0], self.app.best[1])
            self.press("Play again")
            self.wait_for(lambda: self.app.mode == "demo" and self.app.get_downloaders())
        self.assertEqual(self.errors, [])

    def test_removed_peer_is_not_a_failure(self):
        app = self.app
        app.upload_limit.set(5)
        self.press("Start the tracker")
        self.press("Share a file")
        self.press("Add a peer")
        self.wait_for(lambda: len(app.swarm) == 2)
        app.remove_peer()
        self.wait_for(lambda: len(app.swarm) == 1)
        self.assertEqual(self.errors, [])

    def test_failed_peer_stops_the_demo(self):
        with mock.patch.object(stand_in.PretendPeer, "share", side_effect=OSError("port is in use")):
            self.press("Play the demo")
            self.wait_for(lambda: self.errors)
        self.assertEqual(self.errors, ["Seeder failed: port is in use"])
        self.press("Use a sample file")
        self.wait_for(lambda: self.app.swarm)


if __name__ == "__main__":
    unittest.main()
