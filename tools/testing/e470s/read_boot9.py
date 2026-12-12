#!/usr/bin/env python3
"""Decode BOOT9 while ignoring older records with the same kernel ABI."""
from read_boot7 import main


if __name__ == '__main__':
    main(9)
