#!/usr/bin/env python3
"""Compatibility entry point; the game now runs in the Supabase-backed web app."""
from pathlib import Path
import runpy

if __name__ == '__main__':
    runpy.run_path(str(Path(__file__).resolve().with_name('server.py')), run_name='__main__')
