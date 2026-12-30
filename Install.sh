#!/bin/sh
set -eu
SOURCE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec sh "$SOURCE/scripts/native/install.sh" "$@"
