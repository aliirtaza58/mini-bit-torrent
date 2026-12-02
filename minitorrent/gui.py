# Name: Ali Irtaza Abbas Siddiqui
# Roll Number: 24P-0607
# Section: BCS-5B

# Run with: python -m minitorrent.gui

# What the GUI needs from the other files:
#   metadata.create_metadata(file_path, tracker)   returns the path of the metadata file
#   metadata.load_metadata(meta_path)              returns a dict with name, size, chunk_size,
#                                                  num_chunks, hashes and tracker
#   peer.Peer(port, upload_limit)                  limit in Mbps, 0 means no limit
#       share(meta, file_path)                     starts serving and returns
#       download(meta, out_dir)                    returns when the file is complete
#       chunk_sources                              dict of chunk number -> (ip, port)
#       stop()

import math
import os
import queue
import socket
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import filedialog, messagebox, simpledialog

from minitorrent import metadata, peer
from minitorrent.protocol import TRACKER_PORT, get_file_id
from minitorrent.tracker import Tracker, get_lan_ip
from minitorrent.tracker_client import find_tracker, send_request

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PEER_PORTS = range(6001, 6011)    # the ports our firewall rule opens
SAMPLE_SIZE = 16 * 1024 * 1024    # bytes in the sample file

UPDATE_TIME = 1000     # milliseconds between reading the swarm
FRAME_TIME = 40        # milliseconds between animation frames
FLY_TIME = 1.0         # seconds a piece takes to fly across the map
MAX_FLYING = 5         # most new pieces to animate for each peer in one second
SMOOTH_SECONDS = 3     # speeds are the average of this many seconds
CHART_SECONDS = 30
MAX_CELLS = 64         # most boxes in one row of file pieces
MAX_MISSED = 3         # answers the tracker can miss before we say the network is gone
NO_PIECES_TIME = 8     # seconds without a piece before we say what may be wrong
FILE_ROW = 30          # height of one row in the list of files

BACKGROUND = "#eef1f6"
CARD = "#ffffff"
DARK = "#16233a"
TEXT = "#1c2430"
GREY_TEXT = "#5b6676"
LINE = "#d5dbe5"
BLUE = "#2a78d6"
# one colour for each computer, computers after the eighth are grey
COLOURS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
EXTRA_COLOUR = "#8a93a1"

FONT = "Segoe UI"
STEPS = ["1  Tracker", "2  Share a file", "3  Peers join", "4  Seeder leaves"]


# mix a colour with white, so dark text on it is easy to read
def make_light(colour):
    parts = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{(part + 255) // 2:02x}" for part in parts)


def is_complete(details):
    return details["num_chunks"] > 0 and len(details["chunks"]) >= details["num_chunks"]


def shorten(text, length):
    return text if len(text) <= length else text[:length - 3] + "..."


def count_words(number, word):
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


class App:
    def __init__(self, root, practice=False):
        self.root = root
        self.practice = practice
        self.lan_ip = get_lan_ip()
        self.tasks = queue.Queue()    # screen changes asked for by other threads
        self.upload_limit = tk.IntVar(value=10)
        self.tracker = None
        self.hello_lock = threading.Lock()
        self.closed = threading.Event()
        self.reset()

        root.title("Mini BitTorrent")
        root.geometry("1240x720")
        root.minsize(1180, 680)
        root.configure(bg=BACKGROUND)
        root.report_callback_exception = self.show_error
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.build_header()
        self.build_guide()
        self.build_side_panel()
        self.map = tk.Canvas(root, bg=CARD, highlightthickness=0)
        self.map.pack(side="left", fill="both", expand=True, padx=(14, 0), pady=(0, 14))
        self.update_screen()
        self.animate()
        self.network_thread = threading.Thread(target=self.network_loop, daemon=True)
        self.network_thread.start()

    def reset(self):
        self.mode = "start"           # start, demo, end, steps or clearing
        self.demo = None
        self.caption = ("", "")       # title and text while the demo plays
        self.actions = None
        self.found = None             # (address, name) of a tracker on this Wi-Fi
        self.other_tracker = None     # address of a tracker on another laptop
        self.network = None           # last answer from the tracker
        self.missed = 0               # answers it missed in a row
        self.peers = []               # computers started in this window
        self.known = set()            # (file_id, ip, port) we have seen
        self.picked = False           # we chose the file on the map ourselves
        self.file_id = None           # the file on the map
        self.clear_map()

    def clear_map(self):
        self.seeder_left = False
        self.swarm = {}               # (ip, port) -> details, read once a second
        self.places = {}              # (ip, port) -> where it is drawn
        self.flying = []              # things moving on the map
        self.styles = {}              # (ip, port) -> name, colour and if it is a seeder
        self.sent = {}                # (ip, port) -> number of pieces it sent
        self.speeds = {}              # (source, target) -> Mbps
        self.best = (0, 0)            # fastest total Mbps, and the seeder's part of it
        self.recent = deque(maxlen=SMOOTH_SECONDS)     # seconds, and bytes for each (source, target)
        self.read_time = None
        self.history = deque(maxlen=CHART_SECONDS)     # Mbps for each source

    def show_error(self, kind, error, trace):
        self.stop_demo()
        messagebox.showerror("Mini BitTorrent", str(error))

    def build_header(self):
        header = tk.Frame(self.root, bg=DARK)
        header.pack(fill="x")
        tk.Label(header, text="Mini BitTorrent", font=(FONT, 17, "bold"), bg=DARK, fg="white").pack(side="left", padx=(18, 30), pady=10)
        self.step_labels = []
        for text in STEPS:
            label = tk.Label(header, text=text, font=(FONT, 11, "bold"), padx=14, pady=5)
            label.pack(side="left", padx=(0, 8))
            self.step_labels.append(label)

        more = tk.Menubutton(header, text="More", font=(FONT, 11), bg=DARK, fg="white", activebackground=DARK,
                             activeforeground="white", cursor="hand2", padx=10)
        more.pack(side="right", padx=(0, 12))
        tk.Button(header, text="Start over", font=(FONT, 11), bg=DARK, fg="white", activebackground=DARK,
                  activeforeground="white", relief="flat", cursor="hand2", command=self.start_over).pack(side="right")
        self.another_button = tk.Button(header, text="Share another file", font=(FONT, 11), bg=DARK, fg="white", activebackground=DARK,
                                        activeforeground="white", relief="flat", cursor="hand2", command=self.choose_file)

        menu = tk.Menu(more, tearoff=False, font=(FONT, 10))
        more.configure(menu=menu)
        speeds = tk.Menu(menu, tearoff=False, font=(FONT, 10))
        for limit in [5, 10, 20, 50]:
            speeds.add_radiobutton(label=f"{limit} Mbps", variable=self.upload_limit, value=limit)
        speeds.add_radiobutton(label="No limit", variable=self.upload_limit, value=0)
        menu.add_cascade(label="Upload speed of new computers", menu=speeds)
        menu.add_command(label="Add a peer on this laptop", command=self.add_peer)
        menu.add_command(label="Remove the last peer", command=self.remove_peer)
        menu.add_separator()
        menu.add_command(label="Join a network by its address", command=self.ask_tracker)

    # the guide always says what is happening and what to press next
    def build_guide(self):
        guide = tk.Frame(self.root, bg=CARD)
        guide.pack(fill="x", padx=14, pady=14)
        self.main_button = tk.Button(guide, font=(FONT, 13, "bold"), bg=BLUE, fg="white", activebackground=BLUE,
                                     activeforeground="white", relief="flat", padx=22, pady=10, cursor="hand2")
        self.other_button = tk.Button(guide, font=(FONT, 12), bg=BACKGROUND, fg=TEXT, relief="flat", padx=16, pady=11, cursor="hand2")
        words = tk.Frame(guide, bg=CARD)
        words.pack(side="left", fill="x", expand=True, padx=18, pady=12)
        self.title_label = tk.Label(words, font=(FONT, 17, "bold"), bg=CARD, fg=TEXT, anchor="w")
        self.title_label.pack(fill="x")
        self.text_label = tk.Label(words, font=(FONT, 12), bg=CARD, fg=GREY_TEXT, anchor="w")
        self.text_label.pack(fill="x")

    def build_side_panel(self):
        side = tk.Frame(self.root, bg=BACKGROUND, width=380)
        side.pack(side="right", fill="y", padx=14, pady=(0, 14))
        side.pack_propagate(False)

        box = tk.Frame(side, bg=CARD)
        box.pack(fill="x")
        tk.Label(box, text="Files on this network", font=(FONT, 14, "bold"), bg=CARD, fg=TEXT).pack(anchor="w", padx=14, pady=(8, 0))
        self.files = tk.Canvas(box, height=3 * FILE_ROW, bg=CARD, highlightthickness=0, yscrollincrement=FILE_ROW)
        self.files.pack(fill="x", padx=14, pady=(2, 8))
        self.files.bind("<Button-1>", self.click_file)
        self.files.bind("<MouseWheel>", self.scroll_files)

        box = tk.Frame(side, bg=CARD)
        box.pack(fill="x", pady=(14, 0))
        tk.Label(box, text="More peers, more speed", font=(FONT, 14, "bold"), bg=CARD, fg=TEXT).pack(anchor="w", padx=14, pady=(8, 0))
        self.chart = tk.Canvas(box, height=150, bg=CARD, highlightthickness=0)
        self.chart.pack(fill="x", padx=14, pady=(2, 4))

        box = tk.Frame(side, bg=CARD)
        box.pack(fill="both", expand=True, pady=(14, 0))
        title = tk.Frame(box, bg=CARD)
        title.pack(fill="x", padx=14, pady=(8, 0))
        tk.Label(title, text="Who has which piece", font=(FONT, 14, "bold"), bg=CARD, fg=TEXT).pack(side="left")
        tk.Label(title, text="colour = sender", font=(FONT, 10), bg=CARD, fg=GREY_TEXT).pack(side="right")
        self.pieces = tk.Canvas(box, height=100, bg=CARD, highlightthickness=0)
        self.pieces.pack(fill="both", expand=True, padx=14, pady=(4, 8))

    # Tkinter is not thread safe, so other threads put screen changes in a queue
    def later(self, function, *args):
        self.tasks.put((function, args))

    def run_in_background(self, function, *args):
        threading.Thread(target=function, args=args, daemon=True).start()

    # the demo presses the buttons by itself, yield gives the seconds to wait
    def demo_script(self):
        self.say("The tracker starts", "It is like a phone book. It knows who has the file, but never holds the file.")
        self.start_tracker()
        yield 4

        self.say("One computer shares a file", "It is called the seeder. Its file is cut into small numbered pieces.")
        self.share_sample()
        while not self.swarm:
            yield 0.2
        yield 5

        self.say("A peer joins", "It asks the tracker who has the file, then gets the pieces straight from the seeder.")
        first = self.add_peer()
        while first["pieces"] == 0 or len(first["peer"].chunk_sources) < first["pieces"] * 0.4:
            yield 0.2

        self.say("More peers join", "They also get pieces from the first peer. Watch the total speed grow on the right.")
        self.add_peer()
        yield 5
        self.add_peer()
        yield 4
        self.add_peer()
        yield 3
        self.say("Everyone helps everyone", "Each computer uploads the pieces it already has while it downloads the rest.")
        while not self.all_finished():
            yield 0.2

        self.say("Every peer has the whole file", f"The seeder sent only {self.get_seeder_percent()}% of the pieces. "
                 "The peers sent the rest to each other.")
        yield 6

        self.say("The seeder leaves", "The file is not lost, because the other peers have all the pieces.")
        self.remove_seeder()
        yield 5

        self.say("A new peer joins without the seeder", "It gets pieces from all the other peers at the same time.")
        last = self.add_peer()
        while not self.all_finished():
            yield 0.2
        yield 1

        self.mode = "end"
        self.say("That is peer-to-peer sharing", f"{self.get_name(first)} took {first['seconds']:.1f} seconds. "
                 f"{self.get_name(last)} joined when more peers were sharing and took {last['seconds']:.1f} seconds.")

    def say(self, title, text):
        self.caption = (title, text)

    def play_demo(self):
        self.mode = "demo"
        self.demo = self.demo_script()
        self.run_demo(self.demo)

    def run_demo(self, demo):
        # an old demo must not carry on after we start over
        if demo is not self.demo:
            return
        wait = next(demo, None)
        if wait is not None:
            self.root.after(int(wait * 1000), self.run_demo, demo)

    def stop_demo(self):
        self.demo = None
        if self.mode == "demo":
            self.mode = "steps"

    def play_again(self):
        self.start_over(self.play_demo)

    def start_network(self):
        self.start_tracker()
        self.mode = "steps"

    def restart_network(self):
        self.start_over(self.start_network)

    def start_tracker(self):
        tracker = Tracker()
        tracker.start()
        self.tracker = tracker

    def join_network(self, address):
        self.other_tracker = address
        self.stop_demo()
        self.mode = "steps"

    def ask_tracker(self):
        if self.mode != "start":
            raise ValueError("Press Start over first, then join the other network")
        question = "Address under the word Tracker on the other laptop, for example 192.168.43.12"
        address = simpledialog.askstring("Mini BitTorrent", question, parent=self.root)
        if address:
            ip, colon, port = address.strip().partition(":")
            if not ip or (colon and not port.isdigit()):
                raise ValueError("The address must look like 192.168.43.12")
            self.join_network(f"{ip}:{port or TRACKER_PORT}")

    def get_tracker_address(self):
        if self.tracker is not None:
            return f"{self.tracker.lan_ip}:{self.tracker.port}"
        return self.other_tracker

    def make_hello(self):
        return {"type": "HELLO", "name": socket.gethostname(), "file_id": self.file_id}

    # looks for a tracker, or talks to the tracker on another laptop, once a second
    def network_loop(self):
        while not self.closed.wait(UPDATE_TIME / 1000):
            if self.mode == "start":
                self.later(self.search_finished, find_tracker(get_lan_ip()))
                continue
            with self.hello_lock:
                address = self.other_tracker
                if address is None or self.mode == "clearing":
                    continue
                try:
                    reply = send_request(address, self.make_hello())
                except (OSError, ValueError) as error:
                    print(f"No answer from the tracker: {error}")
                    reply = None
            self.later(self.hello_finished, address, reply)

    def search_finished(self, found):
        if self.mode == "start":
            self.found = found

    def hello_finished(self, address, reply):
        if address != self.other_tracker or self.mode == "clearing":
            return
        if reply is not None:
            self.missed = 0
            self.read_network(reply)
            return
        self.missed += 1
        if self.missed == MAX_MISSED:
            self.network = None
            self.swarm = {}
            self.speeds = {}

    def read_network(self, reply):
        self.network = reply
        self.lan_ip = reply["you"]
        self.follow_files()
        # the answer is still about the old file if we just changed it
        if reply["file_id"] == self.file_id:
            self.read_swarm(self.get_swarm())

    # show the file that somebody is downloading now, unless we picked one
    def follow_files(self):
        peers = set()
        busy = []       # files that somebody is downloading
        changed = []    # files with a new peer
        for file in self.network["files"]:
            file_id = file["file_id"]
            for ip, port, done in file["peers"]:
                peers.add((file_id, ip, port))
                if not done:
                    busy.append(file_id)
                if (file_id, ip, port) not in self.known:
                    changed.append(file_id)
        self.known = peers
        if changed:
            self.picked = False

        shown = self.get_shown_file()
        if shown is not None and (self.picked or self.file_id in busy):
            return
        if busy:
            self.show_file(busy[-1])
        elif changed:
            self.show_file(changed[-1])
        elif shown is None and self.network["files"]:
            self.show_file(self.network["files"][-1]["file_id"])
        elif shown is None:
            self.show_file(None)

    def get_shown_file(self):
        if self.network is not None:
            for file in self.network["files"]:
                if file["file_id"] == self.file_id:
                    return file
        return None

    # earlier files are still shared, but the map shows one file at a time
    def show_file(self, file_id):
        if file_id == self.file_id:
            return
        old_styles = self.styles
        self.file_id = file_id
        self.clear_map()
        for (ip, port), style in old_styles.items():
            if (ip, 0) not in self.styles:
                name = self.pick_name((ip, 0), False, style["name"])
                self.styles[(ip, 0)] = {"name": name, "colour": style["colour"], "seeder": False}

    def get_other_laptops(self):
        if self.network is None:
            return []
        return [ip for ip, name in self.network["laptops"] if ip != self.lan_ip]

    def make_peer(self, seeder):
        used = [entry["port"] for entry in self.peers]
        free = [port for port in PEER_PORTS if port not in used]
        if not free:
            raise ValueError("This laptop can only share or get 10 files at the same time")
        # a port that was never used first, so a new peer does not look like an old one
        free.sort(key=lambda port: (self.lan_ip, port) in self.styles)
        address = (self.lan_ip, free[0])
        self.styles.pop(address, None)
        self.sent.pop(address, None)

        entry = {"peer": peer.Peer(free[0], self.upload_limit.get()), "port": free[0], "seeder": seeder,
                 "file_id": None, "pieces": 0, "start": time.perf_counter(), "seconds": None, "stopped": False}
        self.peers.append(entry)
        return entry

    def get_name(self, entry):
        address = (self.lan_ip, entry["port"])
        if address in self.styles:
            return self.styles[address]["name"]
        return "Seeder" if entry["seeder"] else "Peer"

    def choose_file(self):
        path = filedialog.askopenfilename(title="Choose a file to share")
        if path:
            self.run_in_background(self.run_share, self.make_peer(True), path, self.get_tracker_address())

    def share_sample(self):
        self.run_in_background(self.run_share, self.make_peer(True), None, self.get_tracker_address())

    def run_share(self, entry, path, tracker):
        try:
            if path is None:
                os.makedirs(os.path.join(PROJECT_DIR, "downloads"), exist_ok=True)
                path = os.path.join(PROJECT_DIR, "downloads", "sample_file.bin")
                with open(path, "wb") as file:
                    file.write(os.urandom(SAMPLE_SIZE))
            meta = metadata.load_metadata(metadata.create_metadata(path, tracker))
            file_id = get_file_id(meta)
            if file_id in [other["file_id"] for other in self.peers]:
                raise ValueError("this laptop already has this file on the network")
            entry["pieces"] = meta["num_chunks"]
            entry["peer"].share(meta, path)
            self.later(self.finish_share, entry, file_id)
        except Exception as error:
            self.later(self.peer_failed, entry, error)
        self.stop_if_removed(entry)

    def finish_share(self, entry, file_id):
        if not entry["stopped"]:
            entry["file_id"] = file_id
            self.show_file(file_id)
            self.picked = True

    # gets the file on the map
    def add_peer(self):
        if self.get_shown_file() is None:
            raise ValueError("There is no file to get yet")
        return self.get_file(self.file_id)

    def get_file(self, file_id):
        entry = self.make_peer(False)
        entry["file_id"] = file_id
        self.show_file(file_id)
        self.picked = True
        self.run_in_background(self.run_download, entry, self.get_tracker_address())
        return entry

    def run_download(self, entry, tracker):
        try:
            meta = send_request(tracker, {"type": "GET_META", "file_id": entry["file_id"]})["meta"]
            if get_file_id(meta) != entry["file_id"]:
                raise ValueError("the tracker sent the metadata of another file")
            # only the name, so a file can not be saved in another folder
            meta["name"] = os.path.basename(meta["name"])
            # the tracker may have a new address since the metadata was made
            meta["tracker"] = tracker
            entry["pieces"] = meta["num_chunks"]

            # each peer saves its own copy
            out_dir = os.path.join(PROJECT_DIR, "downloads", f"peer_{entry['port']}")
            os.makedirs(out_dir, exist_ok=True)
            start = time.perf_counter()
            entry["peer"].download(meta, out_dir)
            entry["seconds"] = time.perf_counter() - start
        except Exception as error:
            self.later(self.peer_failed, entry, error)
        self.stop_if_removed(entry)

    # it may have been removed while it was still starting
    def stop_if_removed(self, entry):
        if entry["stopped"]:
            self.run_stop([entry])

    def peer_failed(self, entry, error):
        # a peer we removed ourselves is not a failure
        if not entry["stopped"]:
            name = self.get_name(entry)
            self.stop_entry(entry)
            self.show_error(None, f"{name} failed: {error}", None)

    def stop_entry(self, entry):
        entry["stopped"] = True
        self.peers.remove(entry)
        self.run_in_background(self.run_stop, [entry])

    def run_stop(self, entries):
        for entry in entries:
            try:
                entry["peer"].stop()
            except Exception as error:
                print(f"Could not stop the peer on port {entry['port']}: {error}")

    # computers in this window that have or get the file on the map
    def get_downloaders(self):
        return [entry for entry in self.peers if not entry["seeder"] and entry["file_id"] == self.file_id]

    def get_seeders(self):
        return [entry for entry in self.peers if entry["seeder"] and entry["file_id"] == self.file_id]

    # peers in this window and on other laptops
    def count_peers(self):
        here = {(self.lan_ip, entry["port"]) for entry in self.get_downloaders()}
        on_map = {address for address, details in self.swarm.items() if details["num_chunks"] > 0 and not details["seeder"]}
        return len(here | on_map)

    def remove_peer(self):
        downloaders = self.get_downloaders()
        if not downloaders:
            raise ValueError("There is no peer to remove yet")
        self.stop_entry(downloaders[-1])

    def remove_seeder(self):
        for entry in self.get_seeders():
            self.stop_entry(entry)
        self.seeder_left = True

    def all_finished(self):
        for entry in self.get_downloaders():
            if entry["seconds"] is None:
                return False
        for details in self.swarm.values():
            if details["num_chunks"] > 0 and not is_complete(details):
                return False
        return True

    def start_over(self, then=None):
        if self.mode == "clearing":
            return
        self.demo = None
        self.mode = "clearing"
        for entry in self.peers:
            entry["stopped"] = True
        self.run_in_background(self.run_start_over, self.peers, self.other_tracker, then)

    def run_start_over(self, entries, other_tracker, then):
        self.run_stop(entries)
        if other_tracker is not None:
            with self.hello_lock:
                try:
                    send_request(other_tracker, {"type": "BYE"})
                except (OSError, ValueError) as error:
                    print(f"Could not tell the network we left: {error}")
        self.later(self.finish_start_over, then)

    def finish_start_over(self, then):
        if self.tracker is not None:
            self.tracker.stop()
            self.tracker = None
        self.reset()
        if then is not None:
            then()

    # leave properly, so the other laptops see it at once
    def close(self):
        self.root.withdraw()
        self.closed.set()
        self.start_over(lambda: self.root.after(1, self.root.destroy))
        self.root.after(3000, self.root.destroy)

    # a computer keeps its name and colour until we start over
    # port 0 is a laptop that is on the network but does not have the file on the map
    def get_style(self, address, seeder=False):
        if address in self.styles:
            return self.styles[address]

        # the same laptop may be on the map already, then keep its colour
        ip, port = address
        old = None
        if port != 0:
            old = self.styles.pop((ip, 0), None)
        else:
            for other in self.styles:
                if other[0] == ip:
                    old = self.styles[other]

        if old is not None:
            colour = old["colour"]
            old_name = old["name"]
        else:
            used = [style["colour"] for style in self.styles.values()]
            free = [colour for colour in COLOURS if colour not in used]
            colour = free[0] if free else EXTRA_COLOUR
            old_name = ""
        name = self.pick_name(address, seeder, old_name)
        self.styles[address] = {"name": name, "colour": colour, "seeder": seeder}
        return self.styles[address]

    def pick_name(self, address, seeder, old_name):
        if address == (self.lan_ip, 0):
            return "You"
        if not seeder and old_name.startswith("Peer"):
            return old_name

        used = [style["name"] for style in self.styles.values()]
        if seeder and "Seeder" not in used:
            return "Seeder"
        word = "Seeder" if seeder else "Peer"
        number = 2 if seeder else 1
        while f"{word} {number}" in used:
            number += 1
        return f"{word} {number}"

    def get_seeder_percent(self):
        total = sum(self.sent.values())
        by_seeder = sum(count for address, count in self.sent.items() if self.get_style(address)["seeder"])
        return round(100 * by_seeder / total) if total else 0

    # (ip, port) -> details, from the last answer of the tracker
    def get_swarm(self):
        active = {}
        for row in self.network["swarm"]:
            chunks = {chunk: (ip, port) for ip, port, numbers in row["chunks"] for chunk in numbers}
            active[tuple(row["peer"])] = dict(row, chunks=chunks)
        if self.mode != "steps":
            return active

        # also show the laptops that do not have this file
        swarm = {}
        for ip, name in self.network["laptops"]:
            same_laptop = [address for address in active if address[0] == ip]
            for address in same_laptop:
                swarm[address] = active[address]
            if not same_laptop:
                swarm[(ip, 0)] = {"num_chunks": 0, "chunk_size": 0, "chunks": {}, "seeder": False}
        swarm.update(active)
        return swarm

    def update_screen(self):
        if self.mode != "clearing" and self.tracker is not None:
            self.read_network(self.tracker.handle_message(self.make_hello(), self.tracker.lan_ip))
        self.draw_files()
        self.draw_chart()
        self.draw_pieces()
        self.root.after(UPDATE_TIME, self.update_screen)

    # compare with the last look at the swarm to find new computers and new pieces
    def read_swarm(self, swarm):
        now = time.perf_counter()
        seconds = 1 if self.read_time is None else now - self.read_time
        self.read_time = now
        moved = {}
        for address, details in swarm.items():
            style = self.get_style(address, details["seeder"])
            if address[1] == 0:
                if not any(old[0] == address[0] for old in self.swarm):
                    self.fly(address, "tracker", "Hello", style["colour"], 0)
            elif address not in self.swarm:
                if style["seeder"]:
                    self.fly(address, "tracker", "I have the file", style["colour"], 0)
                else:
                    self.fly(address, "tracker", "Who has the file?", style["colour"], 0)
                    self.fly("tracker", address, "List of peers", DARK, FLY_TIME)

            new_pieces = []
            old_chunks = self.swarm.get(address, {"chunks": {}})["chunks"]
            for chunk, source in details["chunks"].items():
                if chunk not in old_chunks and source != address:
                    moved[(source, address)] = moved.get((source, address), 0) + details["chunk_size"]
                    self.get_style(source)
                    self.sent[source] = self.sent.get(source, 0) + 1
                    new_pieces.append((source, chunk))

            # spread the pieces over the next second, skip some if there are too many
            new_pieces = new_pieces[::max(math.ceil(len(new_pieces) / MAX_FLYING), 1)]
            for i, (source, chunk) in enumerate(new_pieces):
                self.fly(source, address, chunk, self.get_style(source)["colour"], i / len(new_pieces))

        self.swarm = swarm
        self.recent.append((seconds, moved))
        total_seconds = sum(seconds for seconds, moved in self.recent)
        self.speeds = {}
        for seconds, moved in self.recent:
            for pair, count in moved.items():
                self.speeds[pair] = self.speeds.get(pair, 0) + count * 8 / 1000000 / total_seconds

        by_source = {}
        for (source, target), mbps in self.speeds.items():
            by_source[source] = by_source.get(source, 0) + mbps
        self.history.append(by_source)
        total = sum(by_source.values())
        by_seeder = sum(mbps for source, mbps in by_source.items() if self.get_style(source)["seeder"])
        if by_seeder > 0 and total > self.best[0]:
            self.best = (total, by_seeder)

    def fly(self, source, target, text, colour, delay):
        self.flying.append({"source": source, "target": target, "text": text, "colour": colour,
                            "start": time.perf_counter() + delay})

    def animate(self):
        while not self.tasks.empty():
            function, args = self.tasks.get()
            function(*args)
        self.update_guide()
        self.draw_map()
        self.draw_flying()
        self.root.after(FRAME_TIME, self.animate)

    # returns title, text, main button and other button, a button is (words, function)
    def get_guide(self):
        if self.mode == "clearing":
            return "Clearing", "One moment.", None, None
        if self.mode == "start":
            demo = ("Play the demo", self.play_demo)
            if self.found is not None:
                address, name = self.found
                return (f"{shorten(name, 20)} is on the same Wi-Fi", "Join to see the other laptops and the files they share.",
                        ("Join this network", lambda: self.join_network(address)), demo)
            return ("One file, many computers", "Start the tracker on one laptop. The other laptops on this Wi-Fi will find it.",
                    ("Start the tracker", self.start_network), demo)
        if self.mode == "demo":
            return *self.caption, None, None
        if self.mode == "end":
            return *self.caption, ("Play again", self.play_again), ("Start the tracker", self.restart_network)

        if self.network is None:
            if self.missed >= MAX_MISSED:
                return ("Cannot reach the network", "Trying again. Is the laptop with the tracker still open and on this Wi-Fi?",
                        ("Start over", self.start_over), None)
            return "Joining the network", "One moment.", None, None
        if any(entry["seeder"] and entry["file_id"] is None for entry in self.peers):
            return "Cutting the file into pieces", "A big file can take a few seconds.", None, None

        others = len(self.get_other_laptops())
        file = self.get_shown_file()
        if file is None:
            text = "Every laptop on this network can share a file. The others can then get it."
            if others == 0:
                text = "Other laptops can join now. They open the program on this Wi-Fi."
            return "Share a file", text, ("Share a file", self.choose_file), ("Use a sample file", self.share_sample)
        return self.get_file_guide(file, others)

    def get_file_guide(self, file, others):
        name = shorten(file["name"], 28)
        downloaders = self.get_downloaders()
        seeders = self.get_seeders()
        # with one laptop we can add more peers here, real laptops join by themselves
        add_peer = ("Add a peer", self.add_peer) if others == 0 else None
        if not downloaders and not seeders:
            owners = len([done for ip, port, done in file["peers"] if done])
            text = f"{count_words(owners, 'computer')} on the network can send you the whole file."
            if owners == 0:
                text = "You can get it from the computers that have pieces of it."
            return name, text, ("Get this file", self.add_peer), None

        getting = [entry for entry in downloaders if entry["seconds"] is None]
        for entry in getting:
            if not entry["peer"].chunk_sources and time.perf_counter() - entry["start"] > NO_PIECES_TIME:
                return "No pieces are arriving", "The firewall on the laptop that has the file may block this laptop.", add_peer, None

        peers = self.count_peers()
        finished = self.all_finished()
        if self.seeder_left:
            if not finished:
                return "It works without the seeder", "The peers send each other the pieces they have.", add_peer, None
            return "The seeder is gone", "Add a new peer. It can get the whole file from the other peers.", add_peer, None
        if peers == 0:
            if others > 0:
                return "Ready to send", "The other laptops can now press Get this file.", None, None
            return "Add a peer", "A peer is a computer that wants the file. Other laptops can also join now.", add_peer, None
        if not finished:
            if getting and others > 0:
                return f"Getting {name}", "The pieces come straight from the laptops that have them.", None, None
            if others > 0:
                return f"Sending {name}", "The other laptops also send each other the pieces they have.", None, None
            return "Add more peers", "Peers send pieces to each other too. Watch the total speed grow on the right.", add_peer, None

        title = "Every peer has the whole file"
        remove = ("Remove the seeder", self.remove_seeder) if seeders else None
        if peers >= 3 and seeders:
            return title, "Now remove the seeder and see if the file can still be shared.", remove, add_peer
        return title, "Everyone who has it is now a seeder too, and can send it to others.", add_peer, remove

    def update_guide(self):
        title, text, main, other = self.get_guide()
        self.title_label.configure(text=title)
        self.text_label.configure(text=text)
        # only change the buttons when needed, so a click is never lost
        if self.actions != (main, other):
            self.actions = (main, other)
            for button, action in [(self.main_button, main), (self.other_button, other)]:
                button.pack_forget()
                if action is not None:
                    button.configure(text=action[0], command=action[1])
                    button.pack(side="right", padx=(0, 14))

        if self.mode == "steps" and self.get_shown_file() is not None:
            self.another_button.pack(side="right")
        else:
            self.another_button.pack_forget()

        # blue is the step we are on, white steps are done
        step = self.get_step()
        for i, label in enumerate(self.step_labels):
            if i == step:
                label.configure(bg=BLUE, fg="white")
            elif i < step:
                label.configure(bg="white", fg=DARK)
            else:
                label.configure(bg="#2b3a55", fg="#b8c2d3")

    def get_step(self):
        if self.mode in ["start", "clearing"]:
            return -1
        if self.mode == "end":
            return len(STEPS)
        if self.seeder_left:
            return 3
        if self.get_downloaders() or (self.mode == "steps" and self.get_shown_file() is not None):
            return 2
        if self.get_seeders() or (self.mode == "steps" and self.network is not None):
            return 1
        return 0

    def draw_map(self):
        canvas = self.map
        canvas.delete("all")
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        middle_x = width / 2
        middle_y = height / 2 - 18

        # show grey computers until the first real one joins
        addresses = list(self.swarm) or list(range(5))
        targets = {"tracker": (middle_x, middle_y)}
        for i, address in enumerate(addresses):
            angle = 2 * math.pi * i / len(addresses) - math.pi / 2
            x = middle_x + (width / 2 - 125) * math.cos(angle)
            y = middle_y + (height / 2 - 75) * math.sin(angle)
            targets[address] = (x, y)

        # computers slide to their new place when somebody joins or leaves
        places = {}
        for address, (x, y) in targets.items():
            old_x, old_y = self.places.get(address, (x, y))
            places[address] = (old_x + (x - old_x) * 0.15, old_y + (y - old_y) * 0.15)
        self.places = places
        places["tracker"] = targets["tracker"]

        for address in addresses:
            canvas.create_line(places["tracker"], places[address], fill=LINE, dash=(4, 4))
        for (source, target), mbps in self.speeds.items():
            if source in places and target in places:
                line_width = min(2 + 2.5 * math.log2(1 + mbps), 16)
                canvas.create_line(places[source], places[target], width=line_width, fill="#b5cdec", capstyle="round")

        x, y = places["tracker"]
        colour = DARK if self.network is not None else EXTRA_COLOUR
        canvas.create_rectangle(x - 68, y - 30, x + 68, y + 30, fill=colour, outline=CARD, width=4)
        canvas.create_text(x, y - 9, text="Tracker", font=(FONT, 14, "bold"), fill="white")
        address = self.get_tracker_address()
        words = address.split(":")[0] if address and self.mode == "steps" else "knows who has it"
        canvas.create_text(x, y + 12, text=words, font=(FONT, 9), fill="white")

        if not self.swarm:
            for address in addresses:
                self.draw_computer(*places[address], EXTRA_COLOUR, 0, "")
        for address, details in self.swarm.items():
            self.draw_member(address, details)
        if self.practice:
            canvas.create_text(12, height - 14, anchor="w", font=(FONT, 10), fill=GREY_TEXT,
                               text="Practice mode: the peers are pretend, no real file is sent")

    # the screen fills up like a glass as the computer gets more of the file
    def draw_computer(self, x, y, colour, part, text):
        canvas = self.map
        canvas.create_rectangle(x - 46, y - 32, x + 46, y + 26, fill=CARD, outline=CARD, width=6)
        if part > 0:
            canvas.create_rectangle(x - 42, y + 22 - 50 * part, x + 42, y + 22, fill=make_light(colour), outline="")
        canvas.create_rectangle(x - 42, y - 28, x + 42, y + 22, outline=colour, width=4)
        canvas.create_polygon(x - 46, y + 24, x + 46, y + 24, x + 56, y + 34, x - 56, y + 34, fill=colour)
        canvas.create_text(x, y - 3, text=text, font=(FONT, 14, "bold"), fill=TEXT)

    def draw_member(self, address, details):
        x, y = self.places[address]
        style = self.get_style(address)
        part = 0
        percent = ""
        if details["num_chunks"] > 0:
            part = len(details["chunks"]) / details["num_chunks"]
            percent = f"{int(part * 100)}%"
        self.draw_computer(x, y, style["colour"], part, percent)

        if is_complete(details):
            self.map.create_rectangle(x - 32, y - 48, x + 32, y - 30, fill=style["colour"], outline=CARD, width=2)
            self.map.create_text(x, y - 39, text="SEEDER", font=(FONT, 8, "bold"), fill="white")

        sending = sum(mbps for (source, target), mbps in self.speeds.items() if source == address)
        status = "has the whole file" if is_complete(details) else "getting pieces"
        if sending >= 1:
            status = f"sending {sending:.0f} Mbps"
        elif details["num_chunks"] == 0:
            status = "on the network"
        # computers on other laptops also show their address
        name = style["name"]
        if address[0] != self.lan_ip:
            name = f"{name}  {address[0]}"
        elif address[1] != 0 and self.get_other_laptops():
            name = f"{name} (you)"
        self.draw_label(x, y + 49, name, (FONT, 12, "bold"), TEXT)
        self.draw_label(x, y + 73, status, (FONT, 10), GREY_TEXT)

    # white behind the words, so lines do not cross them
    def draw_label(self, x, y, text, font, colour):
        label = self.map.create_text(x, y, text=text, font=font, fill=colour)
        box = self.map.create_rectangle(self.map.bbox(label), fill=CARD, outline="")
        self.map.tag_lower(box, label)

    def draw_flying(self):
        now = time.perf_counter()
        self.flying = [item for item in self.flying if now < item["start"] + FLY_TIME]
        for item in self.flying:
            if now < item["start"] or item["source"] not in self.places or item["target"] not in self.places:
                continue
            x1, y1 = self.places[item["source"]]
            x2, y2 = self.places[item["target"]]
            length = math.dist((x1, y1), (x2, y2)) or 1
            # start and end beside the computers, so the percent stays readable
            edge = min(60 / length, 0.4)
            part = edge + (1 - 2 * edge) * (now - item["start"]) / FLY_TIME
            # keep to one side of the line, so both directions can be seen
            x = x1 + (x2 - x1) * part - (y2 - y1) / length * 12
            y = y1 + (y2 - y1) * part + (x2 - x1) / length * 12

            text = self.map.create_text(x, y, text=item["text"], font=(FONT, 10, "bold"), fill=TEXT)
            left, top, right, bottom = self.map.bbox(text)
            box = self.map.create_rectangle(left - 5, top - 2, right + 5, bottom + 2, fill=CARD, outline=item["colour"], width=3)
            self.map.tag_lower(box, text)

    # what we can do with a file: the words on its button, and if we can get it
    def get_file_state(self, file):
        for entry in self.peers:
            if entry["file_id"] == file["file_id"]:
                if entry["seeder"] or entry["seconds"] is not None:
                    return "Have it", False
                return f"{100 * len(entry['peer'].chunk_sources) // max(entry['pieces'], 1)}%", False
        return "Get", True

    def draw_files(self):
        canvas = self.files
        canvas.delete("all")
        files = self.network["files"] if self.network is not None else []
        if not files:
            canvas.create_text(0, 14, text="No files yet", font=(FONT, 11), fill=GREY_TEXT, anchor="w")
        right = canvas.winfo_width() - 2
        canvas.configure(scrollregion=(0, 0, right, max(len(files), 3) * FILE_ROW))
        for row, file in enumerate(files):
            top = row * FILE_ROW
            y = top + FILE_ROW / 2
            if file["file_id"] == self.file_id:
                canvas.create_rectangle(0, top + 1, right, top + FILE_ROW - 1, fill=BACKGROUND, outline="")
            owners = len([done for ip, port, done in file["peers"] if done])
            canvas.create_text(6, y, text=shorten(file["name"], 16), font=(FONT, 10, "bold"), fill=TEXT, anchor="w")
            canvas.create_text(right - 72, y, text=f"{file['size'] / 1000000:.1f} MB, {count_words(owners, 'seeder')}",
                               font=(FONT, 9), fill=GREY_TEXT, anchor="e")
            if self.mode == "steps":
                words, can_get = self.get_file_state(file)
                canvas.create_rectangle(right - 64, top + 4, right - 4, top + FILE_ROW - 4, fill=BLUE if can_get else LINE, outline="")
                canvas.create_text(right - 34, y, text=words, font=(FONT, 10, "bold"), fill="white" if can_get else TEXT)

    def click_file(self, event):
        files = self.network["files"] if self.network is not None else []
        row = int(self.files.canvasy(event.y)) // FILE_ROW
        if self.mode != "steps" or row >= len(files):
            return
        if event.x > self.files.winfo_width() - 68 and self.get_file_state(files[row])[1]:
            self.get_file(files[row]["file_id"])
        else:
            self.show_file(files[row]["file_id"])
            self.picked = True
        self.draw_files()

    def scroll_files(self, event):
        self.files.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def draw_chart(self):
        canvas = self.chart
        canvas.delete("all")
        right = canvas.winfo_width() - 2

        # compare the seeder with everyone at the fastest moment
        total, by_seeder = self.best
        seeder_colour = COLOURS[0]
        for style in self.styles.values():
            if style["seeder"]:
                seeder_colour = style["colour"]
        for y, text, mbps, colour in [(9, "The seeder alone sends", by_seeder, seeder_colour),
                                      (41, "All computers together send", total, DARK)]:
            canvas.create_text(0, y, text=text, font=(FONT, 10), fill=TEXT, anchor="w")
            canvas.create_text(right, y, text=f"{mbps:.0f} Mbps", font=(FONT, 11, "bold"), fill=TEXT, anchor="e")
            canvas.create_rectangle(0, y + 11, right, y + 19, fill=BACKGROUND, outline="")
            if mbps > 0:
                canvas.create_rectangle(0, y + 11, right * mbps / total, y + 19, fill=colour, outline="")

        left = 28
        top = 74
        bottom = 130
        highest = max([sum(speeds.values()) for speeds in self.history], default=0)
        highest = max(math.ceil(highest / 10) * 10, 10)
        for mbps in [0, highest / 2, highest]:
            y = bottom - (bottom - top) * mbps / highest
            canvas.create_line(left, y, right, y, fill=LINE)
            canvas.create_text(left - 6, y, text=f"{mbps:.0f}", font=(FONT, 9), fill=GREY_TEXT, anchor="e")

        bar = (right - left) / CHART_SECONDS
        senders = [address for address in self.styles if any(address in speeds for speeds in self.history)]
        for i, speeds in enumerate(self.history):
            x = right - bar * (len(self.history) - i)
            y = bottom
            for address in senders:
                height = (bottom - top) * speeds.get(address, 0) / highest
                if height > 0:
                    canvas.create_rectangle(x, y - height, x + bar, y, fill=self.styles[address]["colour"], outline=CARD)
                    y = y - height
        canvas.create_text(right, bottom + 11, text="now", font=(FONT, 9), fill=GREY_TEXT, anchor="e")
        canvas.create_text(left, bottom + 11, text=f"Mbps by sender, last {CHART_SECONDS} seconds",
                           font=(FONT, 9), fill=GREY_TEXT, anchor="w")

    def draw_pieces(self):
        canvas = self.pieces
        canvas.delete("all")
        rows = [(address, details) for address, details in self.swarm.items() if details["num_chunks"] > 0]
        if not rows:
            canvas.create_text(0, 14, text="Nobody has a file yet", font=(FONT, 11), fill=GREY_TEXT, anchor="w")

        left = 62
        right = canvas.winfo_width() - 2
        row_height = min(canvas.winfo_height() / max(len(rows), 1), 26)
        for row, (address, details) in enumerate(rows):
            y = row * row_height + 2
            canvas.create_text(0, y + row_height / 2 - 2, text=self.get_style(address)["name"], font=(FONT, 10), fill=TEXT, anchor="w")
            # big files have too many pieces, so each box shows one piece out of a few
            cells = min(details["num_chunks"], MAX_CELLS)
            for i in range(cells):
                source = details["chunks"].get(i * details["num_chunks"] // cells)
                colour = BACKGROUND if source is None else self.get_style(source)["colour"]
                x1 = left + (right - left) * i / cells
                x2 = left + (right - left) * (i + 1) / cells
                canvas.create_rectangle(x1, y, x2, y + row_height - 5, fill=colour, outline=CARD)


def main():
    # practice with pretend peers until peer.py and metadata.py are written
    practice = not hasattr(peer, "Peer") or not hasattr(metadata, "create_metadata")
    if practice:
        from tests import stand_in
        stand_in.use_stand_ins()

    root = tk.Tk()
    App(root, practice)
    root.mainloop()


if __name__ == "__main__":
    main()
