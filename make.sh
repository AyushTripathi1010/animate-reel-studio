#!/bin/bash
cd "$(dirname "$0")"
exec svara-env/bin/python studio.py "$@"
