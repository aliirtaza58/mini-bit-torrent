# Mini BitTorrent

A simple peer-to-peer file sharing system for the Computer Networks group project (Group 7).

A central tracker helps peers find each other. Peers split a file into fixed-size chunks, check every chunk with SHA-1, and download different chunks from several peers at the same time. Written in Python 3 with TCP sockets and threads. It can be used from the command line or from a simple GUI. No outside packages are needed.

## Team and responsibilities

| Member | Roll No. | Owns | Responsibility |
|---|---|---|---|
| Ali Irtaza | 24P-0607 | `minitorrent/tracker.py`, `minitorrent/tracker_client.py`, `minitorrent/protocol.py`, `minitorrent/gui.py` | Tracker server, peer registration, peer list protocol, shared message format, GUI with live swarm map, help with peer threading. **Complete** |
| Behzad Tariq | 24P-0616 | `minitorrent/peer.py` | Peer connections, chunk request and upload protocol, threading |
| Imdad Ali | 24P-0605 | `minitorrent/metadata.py` | Metadata file, chunking, hash checks, file reassembly |
| Ali Hussain | 24P-0618 | `minitorrent/cli.py` | Command-line interface, progress display, rarest-first selection |
| Waleed Ahmed | 24P-0637 | `tests/`, `report/` | Test setup, performance measurements, final report, demo |

## Decisions

- **GUI as well as CLI.** We add a simple GUI so the project can be shown clearly to the class. The CLI stays for testing and scripts.
- **GUI uses Tkinter.** It comes with Python, so we still need no outside packages.
- **GUI and CLI share the same code.** Both only call functions in `peer.py`, `metadata.py`, `tracker.py`, `tracker_client.py` and `protocol.py`. No networking or file logic goes inside `gui.py` or `cli.py`. This means the tracker and peers must be startable from a function call in a background thread, not only from the command line.
- **One window shows the full project.** The GUI is a simple window that runs the whole system from start to finish: start the tracker, start several peers, share a file, and download it. It shows the progress of each peer, how the peers connect, and which chunk came from which peer. This window is what we use for the class demo.
- **Shared message format.** Ali Irtaza owns `protocol.py` and helps Behzad with peer threading, since the tracker is the lightest part and the peer is the heaviest. The format is agreed as a team.

## Screenshots

These are from tests of the demo version. All laptops were simulated on one PC, so some addresses start with `127.0.0`.

### Laptops find the network by themselves

A laptop that opens the program finds the tracker on the same Wi-Fi and can join with one button.

![Laptops find the network by themselves](docs/screenshots/find_network.png)

### Every laptop is on the map

A laptop appears on the map as soon as it joins, also before there is a file.

![Every laptop is on the map](docs/screenshots/laptops_joined.png)

### Pieces come from several laptops

The seeder sends pieces to both peers. Peer 1 already sends its own pieces to Peer 2.

![Pieces come from several laptops](docs/screenshots/sending_file.png)

### A peer with the whole file becomes a seeder

All three laptops have the whole file and can send it to others. The colours at the bottom right show who sent each piece.

![A peer with the whole file becomes a seeder](docs/screenshots/everyone_is_seeder.png)

### Any laptop can share a file

Another laptop shared a second file. It is in the list on every laptop, with a **Get** button.

![Any laptop can share a file](docs/screenshots/shared_files.png)

### More peers, more speed

The seeder alone sends 10 Mbps. All five computers together send 40 Mbps.

![More peers, more speed](docs/screenshots/more_peers_more_speed.png)

### The file stays without the first seeder

The first seeder has left. Peer 5 gets the file from the four other peers at the same time.

![The file stays without the first seeder](docs/screenshots/without_first_seeder.png)

## Extra feature: live swarm map (Ali Irtaza)

The GUI draws the tracker in the middle and every computer as a laptop around it. The line at the top always says what is happening, and the blue button is the next thing to press.

- **Play the demo** runs everything by itself in about a minute. This is the easiest way to show the project to the class.
- **Start the tracker** starts a real network. Other laptops on the same Wi-Fi find it by themselves and get a **Join this network** button.
- Every laptop that joins appears on the map of all the others, also before there is a file.
- **Files on this network** lists every shared file. Any laptop can share a file, and any laptop can press **Get**. Nobody has to send a metadata file by hand.
- A laptop that has the whole file gets a **SEEDER** sign and keeps sending it to others.
- The map shows one file at a time. It stays on a file until that download is finished, then it moves to the next download. We can also click a file in the list to see it.
- A new peer asks the tracker who has the file and gets a list of peers.
- Numbered pieces fly from the laptop that sent them to the laptop that got them. The line gets thicker as the transfer gets faster.
- Each laptop screen fills up as it gets more of the file. A peer that leaves disappears from the map.
- **More peers, more speed** compares the speed of the seeder with the speed of all computers together, so the class can see why P2P gets faster with more peers.
- **Who has which piece** shows the pieces of each computer. The colour shows who sent each piece.

### How the swarm map gets its data

1. About once a second, each peer sends the tracker a `REPORT` message with its new chunks and who sent each one. Seeders send it too, so the tracker knows they are still there.
2. The tracker keeps this in memory. It still never handles file data. A peer that is silent for 10 seconds is removed.
3. Every window sends the tracker a `HELLO` message once a second. The reply has the laptops, the files and the swarm of the file on the map, so every laptop shows the same network.

### How laptops find each other

1. A window without a network sends one `FIND_TRACKER` packet by UDP broadcast every one or two seconds. The tracker answers, and the window offers to join it.
2. When a peer registers a new file, `TrackerClient` also gives the tracker the metadata.
3. Another laptop asks the tracker for this metadata with `GET_META` and checks that it belongs to the file. Then it gets the pieces from the peers.

There must be one tracker for each network. Two trackers do not know about each other.

`TrackerClient` in `tracker_client.py` sends the reports. After `start()`, `peer.py` only calls `add_chunk(chunk, (ip, port))` when a good chunk arrives, and `stop()` at the end. If a report fails, the download carries on.

## Function names to use

The GUI and CLI call these, so keep the names the same.

| File | Function | What it does |
|---|---|---|
| `metadata.py` | `create_metadata(file_path, tracker)` | Writes the metadata file and returns its path |
| `metadata.py` | `load_metadata(meta_path)` | Returns a dict with `name`, `size`, `chunk_size`, `num_chunks`, `hashes` and `tracker` |
| `peer.py` | `Peer(port, upload_limit=0)` | Makes a peer. The limit is in Mbps, 0 means no limit |
| `peer.py` | `peer.share(meta, file_path)` | Starts serving the file, then returns |
| `peer.py` | `peer.download(meta, out_dir)` | Returns when the file is complete, raises an error if it fails |
| `peer.py` | `peer.chunk_sources` | Dict of chunk number to the `(ip, port)` it came from |
| `peer.py` | `peer.stop()` | Stops the peer |
| `protocol.py` | `send_message`, `read_message`, `start_server`, `get_file_id` | Shared helpers. The message list is at the top of the file |
| `tracker_client.py` | `TrackerClient(meta, port, have)` | `start()` registers and starts the reports, `get_peers()` gives the list of peers and `stop()` leaves. `have` is the list of chunks the peer starts with |

A tracker address is always `IP:PORT`.

## Project layout

```
minitorrent/
  protocol.py   shared message format for tracker and peer messages
  tracker.py    tracker server
  tracker_client.py  how peers talk to the tracker
  peer.py       peer server and downloader
  metadata.py   metadata file, chunking, hashing, reassembly
  cli.py        command-line entry point
  gui.py        Tkinter GUI entry point
tests/          tests and performance scripts
report/         final report and performance results
docs/           project proposal and screenshots
```

## How it works

1. A seeder makes a metadata file for a file, registers with the tracker and gives it the metadata.
2. A downloader gets the metadata from the tracker (GUI) or from the metadata file (CLI), and asks the tracker for a list of peers.
3. The downloader connects to several peers and they swap lists of the chunks they have.
4. Missing chunks are requested from different peers in parallel, rarest first.
5. Each chunk is checked against its SHA-1 hash. Bad chunks are thrown away and requested again.
6. A checked chunk is announced and served to other peers.
7. When all chunks arrive, the file is put back together and saved.

## Design rules

The project runs on several laptops on the same network, not only on one PC.

- **Listen on all interfaces.** Use `bind(("0.0.0.0", port))`, never `127.0.0.1`, or other laptops cannot connect.
- **The tracker records the IP it sees.** A peer sends only its listening port. The tracker takes the IP from the socket. Peers never report their own IP.
- **No hardcoded addresses.** Laptops find the tracker by UDP broadcast, or the user types its address. Each peer has its own port, so several peers can run on one PC.
- **Expect peers to vanish.** Use socket timeouts so a closed laptop does not freeze a download.

## Timeline

| Week | Milestone |
|---|---|
| 1 to 2 | Message protocol design, tracker, metadata format |
| 3 to 4 | File chunking, hashing, single-peer transfer |
| 5 to 6 | Multi-peer parallel downloading |
| 7 | CLI and GUI, live swarm map, error handling, extra features |
| 8 | Testing, performance measurement, report, demo |
