"""Mobile-size watermark preset. Extra args are forwarded to watermark.py."""

import sys

import watermark

if __name__ == "__main__":
    raise SystemExit(watermark.main(["--brand", "mobile", *sys.argv[1:]]))
