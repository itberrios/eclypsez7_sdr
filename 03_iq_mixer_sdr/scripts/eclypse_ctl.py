#!/usr/bin/env python3
"""CLI control utility for Eclypse Z7 FreeRTOS SDR (UDP :5002).

    Usage: 
        start data stream --> "python3 eclypse_ctl.py start --freq 95.9e6 --decim 64"
        stop data stream ---> "python3 eclypse_ctl.py stop"

"""

import argparse
import socket
import struct

CMD_SET_FREQ = 1
CMD_SET_CIC_DECIM = 2
CMD_START_STREAM = 3
CMD_STOP_STREAM = 4
VALID_DECIM = (16, 32, 64, 128, 256, 512, 1024)


def send_cmd(sock, ip, port, cmd, val):
    sock.sendto(struct.pack("<II", cmd, int(val) & 0xFFFFFFFF), (ip, port))


def main():
    p = argparse.ArgumentParser(description="Control Eclypse Z7 SDR over UDP :5002")
    p.add_argument("action", choices=["start", "stop", "tune"], help="Action to send")
    p.add_argument("--ip", default="192.168.1.100", help="Eclypse Z7 IP address")
    p.add_argument("--ctrl-port", type=int, default=5002, help="Control UDP port")
    p.add_argument("--data-port", type=int, default=5001, help="Host UDP port for IQ data")
    p.add_argument("--freq", type=float, default=None, help="Center frequency in Hz (e.g. 95.9e6)")
    p.add_argument("--decim", type=int, choices=VALID_DECIM, default=None, help="CIC decimation R")
    args = p.parse_args()

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        if args.freq is not None:
            send_cmd(sock, args.ip, args.ctrl_port, CMD_SET_FREQ, round(args.freq))
            print(f"[CTRL] Sent FREQ = {round(args.freq)} Hz")

        if args.decim is not None:
            send_cmd(sock, args.ip, args.ctrl_port, CMD_SET_CIC_DECIM, args.decim)
            print(f"[CTRL] Sent CIC_DECIM = {args.decim}")

        if args.action == "start":
            send_cmd(sock, args.ip, args.ctrl_port, CMD_START_STREAM, args.data_port)
            print(f"[CTRL] Sent START -> host UDP :{args.data_port}")
        elif args.action == "stop":
            send_cmd(sock, args.ip, args.ctrl_port, CMD_STOP_STREAM, 0)
            print("[CTRL] Sent STOP")


if __name__ == "__main__":
    main()