#!/usr/bin/env python3
"""Proxy CONNECT minimo (somente tunel TCP, sem interceptar TLS).

Uso: mac-proxy.py [bind_ip] [porta]  (padrao: 100.118.93.87 8897)
Escuta SOMENTE no IP informado (tailnet) para o servico em producao
(Easypanel) buscar portais com o IP residencial deste Mac, sem que o
fingerprint TLS do cliente seja alterado (o tunel e cego ao trafego).
Saida IPv4 apenas (getaddrinfo AF_INET).
"""
import select
import socket
import sys
import threading

BIND = sys.argv[1] if len(sys.argv) > 1 else "100.118.93.87"
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8897


def splice(a, b):
    try:
        while True:
            r, _, _ = select.select([a, b], [], [], 120)
            if not r:
                break
            for s in r:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass


def connect_v4(host, port):
    infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    err = None
    for fam, typ, proto, _, addr in infos:
        s = socket.socket(fam, typ, proto)
        s.settimeout(20)
        try:
            s.connect(addr)
            return s
        except OSError as e:
            err = e
            s.close()
    raise err or OSError("sem endereco IPv4")


def handle(client):
    try:
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 65536:
            chunk = client.recv(4096)
            if not chunk:
                return
            buf += chunk
        head, _, resto = buf.partition(b"\r\n\r\n")
        linha = head.split(b"\r\n")[0].decode("latin1")
        partes = linha.split()
        if len(partes) < 2:
            return
        metodo, destino = partes[0].upper(), partes[1]
        if metodo == "CONNECT":
            host, _, p = destino.rpartition(":")
            upstream = connect_v4(host.strip("[]"), int(p or 443))
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            if resto:
                upstream.sendall(resto)
            splice(client, upstream)
        elif destino.startswith("http://"):
            from urllib.parse import urlsplit
            u = urlsplit(destino)
            upstream = connect_v4(u.hostname, u.port or 80)
            caminho = u.path or "/"
            if u.query:
                caminho += "?" + u.query
            nova = f"{metodo} {caminho} {partes[2] if len(partes) > 2 else 'HTTP/1.1'}"
            upstream.sendall(("\r\n".join([nova] + head.decode("latin1").split("\r\n")[1:]) + "\r\n\r\n").encode("latin1") + resto)
            splice(client, upstream)
    except Exception:
        pass
    finally:
        try:
            client.close()
        except OSError:
            pass


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((BIND, PORT))
    srv.listen(64)
    print(f"busca-imoveis proxy em {BIND}:{PORT}", flush=True)
    while True:
        cli, _ = srv.accept()
        threading.Thread(target=handle, args=(cli,), daemon=True).start()


if __name__ == "__main__":
    main()
