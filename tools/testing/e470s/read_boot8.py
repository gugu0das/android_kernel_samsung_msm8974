#!/usr/bin/env python3
"""Decode BOOT8 while ignoring BOOT7 records with the same kernel ABI."""
from read_boot7 import main


if __name__ == '__main__':
    main(8)
