"""Command-line interface.

Owner: Ali Hussain
- Commands: share a file, download a file.
- Show download progress.
- Rarest-first chunk selection.

Name: Ali Hussain
Roll Number: 24P-0618

"""

import argparse
import os
import random
import shutil
import socket
import sys
import threading
import time
from collections import deque

from minitorrent import metadata, peer
from minitorrent.protocol import TIMEOUT, TRACKER_PORT, get_file_id, read_message, send_message
from minitorrent.tracker import Tracker, get_lan_ip
from minitorrent.tracker_client import find_tracker, send_request

FIRST_PEER_PORT = 7000     # we look for a free port from here when --port is not given
LAST_PEER_PORT = 7100
PROBE_TIMEOUT = min(TIMEOUT, 3)    # seconds to wait for one peer when asking what it has
STALL_TIMEOUT = 120        # give up a download that gets no new chunk for this long
SPEED_WINDOW = 5           # seconds used to work out the download speed


# ------------------------------------------------------------ rarest first
# A chunk that few peers have is more likely to be lost if one of them leaves,
# so we ask for the rarest chunks first. This also spreads the rare chunks to
# more peers, so everybody can then get them from more places.

def fetch_bitfield(ip, port, file_id, timeout=PROBE_TIMEOUT):
    """Ask one peer which chunks it has. Returns a set, or None if it did not answer."""
    try:
        with socket.create_connection((ip, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            send_message(sock, {"type": "BITFIELD", "file_id": file_id})
            reply, data = read_message(sock.makefile("rb"))
    except (OSError, ValueError):
        return None    # peer is gone, slow or sent rubbish: just skip it

    if reply is None or reply.get("type") != "BITFIELD":
        return None
    chunks = reply.get("chunks")
    if not isinstance(chunks, list):
        return None
    return {chunk for chunk in chunks if isinstance(chunk, int) and not isinstance(chunk, bool)}


def get_availability(peers, file_id, num_chunks):
    """Ask all peers at the same time what they have.

    Returns (counts, bitfields):
      counts[i]      how many peers have chunk i
      bitfields      dict (ip, port) -> set of chunks, only for peers that answered
    """
    bitfields = {}
    lock = threading.Lock()

    def ask(address):
        have = fetch_bitfield(address[0], address[1], file_id)
        if have is not None:
            with lock:
                bitfields[address] = have

    threads = [threading.Thread(target=ask, args=(tuple(address),), daemon=True) for address in peers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(PROBE_TIMEOUT + 1)    # never wait for a silent peer

    counts = [0] * num_chunks
    with lock:
        answers = dict(bitfields)
    for have in answers.values():
        for chunk in have:
            if 0 <= chunk < num_chunks:
                counts[chunk] += 1
    return counts, answers


def rarest_first(missing, counts, rng=random):
    """Sort the chunks we still need, rarest first.

    missing   the chunk numbers we do not have yet
    counts    counts[i] = how many peers have chunk i (from get_availability)

    Chunks with the same count come in random order, so two downloaders do not
    all ask for the same chunk at the same time. Chunks that nobody has right
    now are left out, because they cannot be requested yet.
    """
    available = [chunk for chunk in missing if counts[chunk] > 0]
    rng.shuffle(available)
    available.sort(key=lambda chunk: counts[chunk])    # sort is stable, so ties stay random
    return available


def pick_rarest(missing, counts, peer_has=None, rng=random):
    """The one chunk to request next, or None.

    If peer_has is given (a set), only chunks that this peer has are considered.
    """
    for chunk in rarest_first(missing, counts, rng):
        if peer_has is None or chunk in peer_has:
            return chunk
    return None


# -------------------------------------------------------- small helpers
def parse_port(text):
    try:
        port = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a port number")
    if port < 1 or port > 65535:
        raise argparse.ArgumentTypeError("a port must be between 1 and 65535")
    return port


def parse_address(text):
    """Check that a tracker address looks like IP:PORT and return it as text."""
    host, colon, port = text.rpartition(":")
    if not colon or not host or ":" in host or any(c.isspace() for c in host):    # same rule as metadata.py
        raise argparse.ArgumentTypeError(f"{text!r} is not an address, use IP:PORT, for example 192.168.1.5:6000")
    return f"{host}:{parse_port(port)}"


def parse_limit(text):
    try:
        limit = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number")
    if limit < 0:
        raise argparse.ArgumentTypeError("the upload limit cannot be negative")
    return limit


def find_free_port(start=FIRST_PEER_PORT, end=LAST_PEER_PORT):
    """First port we can listen on, so several peers can run on one PC."""
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("0.0.0.0", port))    # all interfaces, like the real server
                return port
            except OSError:
                continue
    raise OSError(f"no free port between {start} and {end}, choose one with --port")


def human_bytes(number):
    number = float(number)
    for unit in ("B", "KB", "MB", "GB"):
        if number < 1024 or unit == "GB":
            return f"{number:.0f} {unit}" if unit == "B" else f"{number:.1f} {unit}"
        number /= 1024


def human_time(seconds):
    seconds = int(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
    return f"{seconds // 60}:{seconds % 60:02d}"


def count_words(number, word):
    return f"{number} {word}" + ("" if number == 1 else "s")


def wait_forever(step=None, every=1.0):
    """Keep the program alive until Ctrl+C. step() is called every `every` seconds."""
    # sleeping in short pieces, so Ctrl+C also works on Windows
    while True:
        if step is not None:
            step()
        time.sleep(every)


def make_peer(port, limit):
    """Make a peer on the given port, or on a free one."""
    if port is None:
        port = find_free_port()
    return peer.Peer(port, limit), port


def get_tracker(args):
    """The tracker address: --tracker, or found by broadcast. Never hardcoded."""
    if args.tracker:
        return args.tracker
    print("No --tracker given, looking for a tracker on this network...")
    found = find_tracker(get_lan_ip())
    if found is None:
        raise ValueError("no tracker found. Start one with 'python -m minitorrent.cli tracker' "
                         "and give its address with --tracker IP:PORT")
    address, name = found
    print(f"Found tracker {address} on {name}")
    return address


def load_meta(args):
    """Load the metadata file. --tracker replaces the address saved inside it."""
    if not os.path.isfile(args.meta):
        raise FileNotFoundError(f"metadata file not found: {args.meta}")
    try:
        meta = metadata.load_metadata(args.meta)    # metadata.py checks that the file is valid
    except ValueError as error:
        raise ValueError(f"{args.meta} is not a good metadata file: {error}")
    if getattr(args, "tracker", None):
        meta["tracker"] = args.tracker    # the file id comes from the chunk hashes, so it stays the same
    return meta


def chunk_length(meta, chunk):
    # the last chunk can be shorter
    start = chunk * meta["chunk_size"]
    return max(0, min(meta["chunk_size"], meta["size"] - start))


# ------------------------------------------------------- progress display
class Progress:
    """One line that shows how far the download is."""

    def __init__(self, meta, stream=None):
        self.meta = meta
        self.stream = stream or sys.stdout
        self.is_tty = self.stream.isatty()
        self.started = time.monotonic()
        self.samples = deque()    # (time, bytes) of the last few seconds
        self.last_print = 0
        self.last_width = 0

    def read(self, chunk_sources):
        """Take the numbers from peer.chunk_sources. Returns (chunks, bytes, per source)."""
        try:
            sources = dict(chunk_sources)    # copy, the downloader threads keep adding to it
        except RuntimeError:
            sources = {}
        done_bytes = 0
        per_source = {}
        for chunk, source in sources.items():
            done_bytes += chunk_length(self.meta, chunk)
            source = tuple(source)
            per_source[source] = per_source.get(source, 0) + 1
        return len(sources), done_bytes, per_source

    def speed(self, now, done_bytes):
        self.samples.append((now, done_bytes))
        while len(self.samples) > 2 and now - self.samples[0][0] > SPEED_WINDOW:
            self.samples.popleft()
        first_time, first_bytes = self.samples[0]
        if now - first_time < 0.5:
            return 0.0
        return (done_bytes - first_bytes) / (now - first_time)

    def make_line(self, chunks, done_bytes, per_source, speed):
        meta = self.meta
        fraction = chunks / meta["num_chunks"] if meta["num_chunks"] else 1
        width = shutil.get_terminal_size((80, 20)).columns
        bar_size = max(10, min(30, width - 70))
        filled = int(bar_size * fraction)
        bar = "#" * filled + "-" * (bar_size - filled)

        if speed > 0 and done_bytes < meta["size"]:
            eta = human_time((meta["size"] - done_bytes) / speed)
        else:
            eta = "--:--"
        return (f"[{bar}] {fraction * 100:5.1f}%  {chunks}/{meta['num_chunks']} chunks  "
                f"{human_bytes(done_bytes)}/{human_bytes(meta['size'])}  "
                f"{human_bytes(speed)}/s  ETA {eta}  from {count_words(len(per_source), 'peer')}")

    def show(self, chunk_sources, final=False):
        now = time.monotonic()
        chunks, done_bytes, per_source = self.read(chunk_sources)
        speed = self.speed(now, done_bytes)
        if final:
            speed = done_bytes / max(now - self.started, 0.001)    # the average is nicer than 0 at the end
        line = self.make_line(chunks, done_bytes, per_source, speed)

        if self.is_tty:
            # \r goes back to the start of the line, spaces wipe a longer old line
            padding = " " * max(0, self.last_width - len(line))
            self.stream.write("\r" + line + padding + ("\n" if final else ""))
            self.last_width = len(line)
        elif final or now - self.last_print >= 2:
            # when the output goes to a file, print a normal line now and then
            self.stream.write(line + "\n")
            self.last_print = now
        self.stream.flush()
        return chunks, per_source

    def summary(self, per_source):
        elapsed = max(time.monotonic() - self.started, 0.001)
        print(f"Downloaded {human_bytes(self.meta['size'])} in {human_time(elapsed)} "
              f"({human_bytes(self.meta['size'] / elapsed)}/s on average)")
        if per_source:
            print("Chunks received from:")
            for (ip, port), number in sorted(per_source.items(), key=lambda item: -item[1]):
                print(f"  {ip}:{port}  {count_words(number, 'chunk')}")


# ----------------------------------------------------------------- commands
def command_tracker(args):
    tracker = Tracker(args.port)
    tracker.start()    # prints the address that other laptops must use
    print("Press Ctrl+C to stop.")
    try:
        wait_forever()
    except KeyboardInterrupt:
        pass
    finally:
        tracker.stop()
        print("Tracker stopped")
    return 0


def count_other_peers(node):
    client = getattr(node, "tracker", None)
    if client is None:
        return None
    try:
        return len(client.get_peers())
    except (OSError, ValueError):
        return None    # tracker did not answer, try again next time


def command_share(args):
    if not os.path.isfile(args.file):
        raise FileNotFoundError(f"file not found: {args.file}")

    tracker = get_tracker(args)
    meta_path = metadata.create_metadata(args.file, tracker)
    meta = metadata.load_metadata(meta_path)

    node, port = make_peer(args.port, args.limit)
    try:
        node.share(meta, args.file)    # starts serving and returns
        print(f"Sharing {meta['name']} ({human_bytes(meta['size'])}, {count_words(meta['num_chunks'], 'chunk')})")
        print(f"Tracker: {tracker}   Listening on port {port}")
        print(f"Give the metadata file to the others: {meta_path}")
        print(f"They download with: python -m minitorrent.cli download {os.path.basename(meta_path)}")
        print("Press Ctrl+C to stop sharing.")

        seen = [None]

        def show_swarm():
            # tell the user when peers come and go, only when the number changes
            count = count_other_peers(node)
            if count is not None and count != seen[0]:
                seen[0] = count
                print(f"{count_words(count, 'other peer')} in the swarm")

        try:
            wait_forever(show_swarm, every=2)
        except KeyboardInterrupt:
            print("\nStopping...")
    finally:
        node.stop()
    return 0


def command_download(args):
    meta = load_meta(args)
    out_path = os.path.join(args.out, meta["name"])
    print(f"Downloading {meta['name']} ({human_bytes(meta['size'])}, {count_words(meta['num_chunks'], 'chunk')})")
    print(f"Tracker: {meta['tracker']}")

    node, port = make_peer(args.port, args.limit)
    print(f"Listening on port {port}")

    outcome = {}
    finished = threading.Event()

    def run():
        try:
            node.download(meta, args.out)    # blocks until the file is complete
        except Exception as error:    # shown to the user below
            outcome["error"] = error
        finally:
            finished.set()

    progress = Progress(meta)
    code = 0
    try:
        threading.Thread(target=run, daemon=True).start()

        last_count = 0
        last_change = time.monotonic()
        while not finished.wait(0.25):
            count, per_source = progress.show(node.chunk_sources)
            if count != last_count:
                last_count, last_change = count, time.monotonic()
            elif args.stall_timeout and time.monotonic() - last_change > args.stall_timeout:
                # a laptop that vanished must not make us wait for ever
                outcome["error"] = TimeoutError(
                    f"no new chunk for {args.stall_timeout} seconds, are any peers or seeders online?")
                break

        if "error" in outcome:
            print()
            print(f"Download failed: {outcome['error']}")
            code = 1
        else:
            count, per_source = progress.show(node.chunk_sources, final=True)
            if count < meta["num_chunks"] or not os.path.isfile(out_path):
                print("Download stopped before the file was complete.")
                code = 1
            else:
                progress.summary(per_source)
                print(f"Saved to {out_path}")
                if args.seed:
                    print("Seeding. Press Ctrl+C to stop.")
                    wait_forever()
    except KeyboardInterrupt:
        print("\nStopping...")
        code = 130
    finally:
        node.stop()
    return code


def command_status(args):
    meta = load_meta(args)
    file_id = get_file_id(meta)
    num_chunks = meta["num_chunks"]

    # we only look, so we do not register. The tracker wants a port number, but
    # it takes our IP from the connection.
    reply = send_request(meta["tracker"], {"type": "GET_PEERS", "file_id": file_id, "port": find_free_port()})
    peers = [tuple(address) for address in reply["peers"]]
    print(f"{meta['name']}: {count_words(num_chunks, 'chunk')}, tracker {meta['tracker']}")
    print(f"The tracker knows {count_words(len(peers), 'peer')}")
    if not peers:
        return 0

    counts, answers = get_availability(peers, file_id, num_chunks)
    for address in peers:
        if address in answers:
            have = len(answers[address])
            role = "  (seeder)" if have == num_chunks else ""
            print(f"  {address[0]}:{address[1]}  {have}/{num_chunks} chunks{role}")
        else:
            print(f"  {address[0]}:{address[1]}  did not answer")

    nobody = [chunk for chunk in range(num_chunks) if counts[chunk] == 0]
    if nobody:
        more = " ..." if len(nobody) > 20 else ""
        print(f"{count_words(len(nobody), 'chunk')} nobody has right now: {', '.join(map(str, nobody[:20]))}{more}")
    else:
        print("Every chunk is available.")

    order = rarest_first(range(num_chunks), counts)
    print(f"Rarest first order (first {min(args.top, len(order))}):")
    for chunk in order[:args.top]:
        print(f"  chunk {chunk}: {count_words(counts[chunk], 'peer')}")
    return 0


# --------------------------------------------------------- argument parsing
def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m minitorrent.cli",
        description="Mini BitTorrent command line: share a file, download a file.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    tracker = commands.add_parser("tracker", help="start a tracker on this laptop")
    tracker.add_argument("--port", type=parse_port, default=TRACKER_PORT, help=f"tracker port (default {TRACKER_PORT})")
    tracker.set_defaults(run=command_tracker)

    share = commands.add_parser("share", help="share a file you have")
    share.add_argument("file", help="the file to share")
    share.add_argument("--tracker", type=parse_address, metavar="IP:PORT",
                       help="tracker address (if left out we look for one on this network)")
    share.add_argument("--port", type=parse_port, help=f"port to listen on (default: first free port from {FIRST_PEER_PORT})")
    share.add_argument("--limit", type=parse_limit, default=0, metavar="MBPS", help="upload limit in Mbps (default: no limit)")
    share.set_defaults(run=command_share)

    download = commands.add_parser("download", help="download a file with its metadata file")
    download.add_argument("meta", help="the .meta file")
    download.add_argument("--out", default="downloads", help="folder to save the file in (default: downloads)")
    download.add_argument("--tracker", type=parse_address, metavar="IP:PORT",
                          help="use this tracker instead of the one saved in the metadata file")
    download.add_argument("--port", type=parse_port, help=f"port to listen on (default: first free port from {FIRST_PEER_PORT})")
    download.add_argument("--limit", type=parse_limit, default=0, metavar="MBPS", help="upload limit in Mbps (default: no limit)")
    download.add_argument("--seed", action="store_true", help="keep sharing the file after the download is done")
    download.add_argument("--stall-timeout", type=int, default=STALL_TIMEOUT, metavar="SECONDS",
                          help=f"give up when no new chunk arrives for this long, 0 = never (default {STALL_TIMEOUT})")
    download.set_defaults(run=command_download)

    status = commands.add_parser("status", help="show who has which chunk and the rarest-first order")
    status.add_argument("meta", help="the .meta file")
    status.add_argument("--tracker", type=parse_address, metavar="IP:PORT",
                        help="use this tracker instead of the one saved in the metadata file")
    status.add_argument("--top", type=int, default=10, help="how many chunks to list (default 10)")
    status.set_defaults(run=command_status)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except KeyboardInterrupt:
        print("\nStopped")
        return 130
    except (OSError, ValueError, KeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
