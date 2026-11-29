"""Fashluxee watermark preset. Extra args are forwarded to watermark.py."""

import sys

import watermark

if __name__ == "__main__":
    raise SystemExit(watermark.main(["--brand", "fashluxee", *sys.argv[1:]]))
