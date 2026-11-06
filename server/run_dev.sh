#!/bin/bash
# Local dev server. Config in data/dev.env (test secret only -- never reuse for production).
cd "$(dirname "$0")"
set -a; source data/dev.env; set +a
exec bin/server
