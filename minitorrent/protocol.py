# Name: Ali Irtaza Abbas Siddiqui
# Roll Number: 24P-0607
# Section: BCS-5B

# Every message is one line of JSON that ends with a newline.
# If "size" is more than 0, that many raw bytes follow the line.
#
# Finding the tracker, one UDP packet to every laptop on the Wi-Fi:
#   FIND_TRACKER                              reply: TRACKER with name, port
#
# Window to tracker, once a second:
#   HELLO      name, file_id to show          reply: NETWORK with you (your ip), laptops,
#                                             files and the swarm of that file
#   BYE                                       reply: OK
#
# Peer to tracker:
#   REGISTER   file_id, port, num_chunks,     reply: OK with need_meta, true if the
#              chunk_size, have [0, 1, ...]   tracker does not have the metadata yet
#   META       file_id, meta                  reply: OK
#   GET_META   file_id                        reply: META with meta
#   GET_PEERS  file_id, port                  reply: PEERS with peers [[ip, port], ...]
#   REPORT     file_id, port, chunks          reply: OK
#              [[chunk, ip, port], ...]       new chunks and who sent them
#   LEAVE      file_id, port                  reply: OK
#   The tracker replies ERROR with reason if a message is wrong.
#
# Peer to peer:
#   BITFIELD   file_id, chunks [0, 1, 5, ...]  chunks this peer has
#   HAVE       file_id, chunk                  peer just got this chunk
#   REQUEST    file_id, chunk                  ask for a chunk
#   PIECE      file_id, chunk                  chunk bytes follow the line

import hashlib
import json
import socket
import threading

TRACKER_PORT = 6000
TIMEOUT = 10                   # seconds to wait on a silent connection
MAX_LINE = 1024 * 1024         # longest JSON line we accept
MAX_DATA = 16 * 1024 * 1024    # biggest chunk we accept


def get_file_id(meta):
    # same chunks give the same id on every laptop
    return hashlib.sha1("".join(meta["hashes"]).encode()).hexdigest()


def decode(line):
    try:
        message = json.loads(line)
    except RecursionError:
        raise ValueError("message is nested too deep")
    if not isinstance(message, dict):
        raise ValueError("message is not a dictionary")
    return message


# if two threads send on the same socket, use a lock around this
def send_message(sock, message, data=b""):
    line = json.dumps(dict(message, size=len(data))) + "\n"
    if len(line) > MAX_LINE:
        raise ValueError("message is too long, the file may be too big")
    sock.sendall(line.encode() + data)


# stream is sock.makefile("rb"), returns None when the connection is closed
def read_message(stream):
    line = stream.readline(MAX_LINE)
    if not line:
        return None, b""
    if not line.endswith(b"\n"):
        raise ValueError("message line is cut or too long")

    message = decode(line)
    size = message.get("size", 0)
    if not isinstance(size, int) or size < 0 or size > MAX_DATA:
        raise ValueError("bad data size")

    # read waits until all the bytes arrive, recv may return only some
    data = stream.read(size)
    if len(data) < size:
        raise ValueError("connection closed in the middle of the data")
    return message, data


def run_handler(handler, conn, ip):
    with conn:
        try:
            handler(conn, ip)
        except (OSError, ValueError) as error:
            print(f"Connection from {ip} ended: {error}")


def accept_loop(server, handler):
    while True:
        try:
            conn, addr = server.accept()
        except OSError:
            if server.fileno() == -1:    # server was closed
                break
            continue
        conn.settimeout(TIMEOUT)
        threading.Thread(target=run_handler, args=(handler, conn, addr[0]), daemon=True).start()


# runs handler(conn, ip) in a new thread for every connection
# call close() on the returned socket to stop the server
def start_server(port, handler):
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        server.bind(("0.0.0.0", port))
    except OSError:
        server.close()
        raise
    server.listen()
    server.settimeout(1)    # wake up every second to see if it was closed
    threading.Thread(target=accept_loop, args=(server, handler), daemon=True).start()
    return server
